# backlog-4272-release

`RELEASE-LIST.txt` names the files `scripts/prod-sql/keepr-prod-apply.js` may send, in order. The sender sends one entry per
`next`: the first entry with no `ok` result. Kinds are `apply` and `read` only. Every entry is sent when its turn comes, so a
file that must not be sent is not listed.

Entries 001-076 are the BACKLOG-4272 release. This file covers entries 077-084, 085-095 and 096-179.

## Entries 077-084: migrations 20261217100000 and 20261217110000

| entry | kind | file |
|---|---|---|
| 077 | read | `state-read-4284.sql`: state read before the first apply |
| 078 | read | `../backlog-4263-prod/postcheck-final-4268.sql`: starting-state check |
| 079 | apply | `../backlog-4284/apply-20261217100000.sql` |
| 080 | read | `../backlog-4263-prod/postcheck-20261217100000.sql`: post-check of 079 |
| 081 | apply | `../backlog-4284/apply-20261217110000.sql` |
| 082 | read | `../backlog-4263-prod/postcheck-20261217110000.sql`: post-check of 081 |
| 083 | read | `../backlog-4263-prod/postcheck-final-4284w.sql`: final |
| 084 | read | `state-read-4284.sql`: state read after the last apply |

- `state-read-4284.sql` reports values and pins none; it is the same file at 077 and 084. The tool CHECK on `mcp_call_log`
  is read with `pg_get_constraintdef` and reported as text and md5. The pin on it is the pre-check inside migration
  20261217100000, which refuses with nothing changed when the text differs.
- A post-check or final whose MUST HOLD assertions fail raises an error, so the sender records `refused` and deletes the arm.
  A non-empty `report_only` comes back as `ok`; the sender does not read it, the operator does.
- **A red POST-CHECK (080, 082): stop.** No rollback until the coordinator has read the answer.
- **A red FINAL (078, 083): hold and read.** No rollback; report it.
- No rollback-and-re-apply rehearsal on production.

### Rollback files (not list entries)

Rollbacks are not listed, because the sender would send them in turn. Sending one needs its own list change, review and arm.
Order, newest first:

1. `../backlog-4284/rollback-20261217110000.sql` (md5 `3a1b1eebacc934f77990af7f6c1cc618`)
2. `../backlog-4284/rollback-20261217100000.sql` (md5 `0c9b1b393b3e96895502beff48d43f55`)

### Never listed

- `harness-4284-g2-cold.sql` is never listed. `scripts/__tests__/prodApply-4272.test.ts` fails if it is.
- Migration 20261217120000 was held out of 077-084. It is listed from entry 087 (below).

## Entries 085-095: sitting A (migration 20261217120000, then 20261220100000 and 20261220110000)

Order (coordinator ruling): the portal release is live in production, then BACKLOG-4284 20261217120000, then BACKLOG-4271
20261220100000, 110000, 120000 and 130000. Sitting A was armed from a list that ended at 095, so after an ok 095 the sender deleted the arm by itself.
Sitting B (096-179) was appended only after sitting A's results had been read; `next` starts at 096, the first entry
without an ok result.

| entry | kind | file |
|---|---|---|
| 085 | read | `state-read-4271.sql`: state read before the first apply |
| 086 | read | `../backlog-4263-prod/postcheck-final-4284w.sql`: starting-state final (as 083) |
| 087 | apply | `../backlog-4284/apply-20261217120000.sql` (approval page version 2 -> 3) |
| 088 | read | `../backlog-4263-prod/postcheck-20261217120000.sql`: post-check of 087 |
| 089 | read | `../backlog-4263-prod/postcheck-final-4284c.sql`: final, state through 20261217120000 |
| 090 | apply | `../backlog-4271-s3a/apply-20261220100000.sql` (message consent) |
| 091 | read | `../backlog-4263-prod/postcheck-20261220100000.sql`: post-check of 090 |
| 092 | read | `../backlog-4263-prod/postcheck-final-s3b1.sql`: final, state through 20261220100000 |
| 093 | apply | `../backlog-4271-sw/apply-20261220110000.sql` (upload single write) |
| 094 | read | `../backlog-4263-prod/postcheck-20261220110000.sql`: post-check of 093 |
| 095 | read | `state-read-4271.sql`: state read after the last apply of sitting A |

### Preconditions for sitting A

- **A1.** The production portal deployment contains approval page 3 (`NOTICE_TEXT[3]`) and the widened parsers for the
  approval view, the connection access list and the connect-notice claim. The coordinator reads the deployed commit.
  087 must not be sent before approval page 3 is live: every new AI-app connection would stop at the approval page.
  090 must not be sent before the widened parsers are live.
- **A2.** Armed from the merged SHA, with the list md5 that the merged SHA actually has.
- **A3.** 085 shows the production state the finals were generated against (the expected values are in the tracker),
  in particular the ledger ending at 20261217110000. Any difference: stop.
- **A4.** The list ends at 095 (this list). Confirm after 095 that `next` answers `refused: no arm`.
- **A5.** 090 and 093 are sent inside the window the coordinator names (outside the scheduled jobs that touch these
  tables).

### The state read

`state-read-4271.sql` reports values and pins none; it is the same file at 085 and 095 (and later in sitting B).
It reads the 4271 columns through `pg_attribute` and the link sort key through `to_jsonb(row)`, so it cannot raise
where they do not exist yet.

Link sort-key fields, by position:

| position | `sort_key_null` | `sort_key_off_message_key` |
|---|---|---|
| 085 (no `sort_at` column) | null | null |
| 095 and the first read of sitting B (column added by 093, not yet filled) | the links written before 093 | 0 |
| sitting B, after 20261220120000 | 0 | 0 |

`sort_key_off_message_key` counts only links that HAVE a key and whose key differs from their message's key; a link
without a key is counted once, in `sort_key_null`.

### Stop rules

- **A red POST-CHECK (088, 091, 094): stop.** No rollback until the coordinator has read the answer.
- **A red FINAL (086, 089, 092): hold and read.** No rollback; report it. The sender cannot pass a red read, so every
  later entry is unreachable until a list change. A red 086 ends the sitting with nothing applied. 089 and 092 have
  never run on any database.
- A non-empty `report_only` comes back as `ok`. The operator reads every answer before the next `next`.
- No rollback entries in this list. A rollback replaces the entries from the red one onward, in its own list PR, with
  its own review and arm. Order: `../backlog-4271-sw/rollback-20261220110000.sql`, then
  `../backlog-4271-s3a/rollback-20261220100000.sql`, then `../backlog-4284/rollback-20261217120000.sql`. Each 4284
  rollback refuses while a later version is in the ledger, so they run newest first. From 090 on,
  `rollback-20261217120000.sql` refuses, and with it the whole 4284 chain. It also refuses once a connection holds
  approval page version 3.
- No rollback-and-re-apply rehearsal on production.

### Lost answer on an apply (result unknown, client timeout)

1. Do not run `next`; the arm is already deleted. Never re-send before step 3.
2. Wait until no database backend is still running the entry: send `marker-read-4271.sql` (read-only, outside the
   sender) until the entry's `running` count is 0. Markers: 087 `pre4284c`, 090 `pre4271v4a`, 093 `pre4271sw`, each on
   line 1 of its file. The test checks every apply from 085 on: marker on line 1, under 900 bytes with the sender's
   prefix, in no other listed apply file, and matched by a pattern of `marker-read-4271.sql`.
3. Only then read the ledger for that version, and report to the coordinator.
4. On the coordinator's go: new arm, `state`, then `resolve <seq> applied` if the ledger row is present or
   `resolve <seq> not-applied` if it is absent (the whole body rolled back), with `--read` on that state answer; then
   `next`.

Every migration apply here refuses a second send once it has committed, with nothing changed: 087 and 093 on their own
ledger row, 090 on its objects and its replaced bodies. A re-send after a missed commit is therefore fail-closed.

### Never listed (085-095)

- The harness, timing, probe and two-session files (`harness-*`, `two-session/*`), the rollbacks and
  `readback-after-rollback-*`. The test fails on any of them.
- `marker-read-4271.sql`: sent outside the sender. The test fails if it is listed.
- 20261220120000 and 20261220130000 belong to sitting B; the test fails on any version above 20261220110000.
- BACKLOG-4276 (20261220150000-20261220190000) and BACKLOG-4275 (20261221100000, 20261221110000) come after sitting B.
  The test fails if an entry names one of those versions.

<!-- gen_4271b begin: generated by supabase/tests/backlog-4272-release/gen_4271b.py; do not hand-edit -->
## Entries 096-425: sitting B at 500 links a chunk (20261220120000 as chunk requests and a final request, then 20261220130000, an ANALYZE and a reader-plan read)

On a new arm, at a quiet moment inside the window the coordinator names. `SW` = `../backlog-4271-sw`. Rulings cd235973
and a5cd8ac1 (BACKLOG-4271). Entries 001-096 are byte-identical to the earlier lists (the 2,500 list and the 1,250
fallback list, 98d4e56bd); 001-097 are already ok.

| entry | kind | file |
|---|---|---|
| 096 | read | `state-read-4271.sql`: state read opening sitting B (already ok; skipped) |
| 097 | apply | `SW/chunk-1250.sql` md5 `cd94e595b51088a8c6830fe75527423d`: the 1,250 request already ok (097.2); skipped by `next` |
| 098 | read | `size-read-4271.sql`: size read (stop line 1,500,000,000 bytes) |
| 099-148 | apply | `SW/chunk-500-pre.sql` x50 |
| 149 | read | `size-read-4271.sql`: size read (stop line 1,500,000,000 bytes) |
| 150-199 | apply | `SW/chunk-500-pre.sql` x50 |
| 200 | read | `size-read-4271.sql`: size read (stop line 1,500,000,000 bytes) |
| 201-250 | apply | `SW/chunk-500-pre.sql` x50 |
| 251 | read | `size-read-4271.sql`: size read (stop line 1,500,000,000 bytes) |
| 252-301 | apply | `SW/chunk-500-pre.sql` x50 |
| 302 | read | `size-read-4271.sql`: size read (stop line 1,500,000,000 bytes) |
| 303-352 | apply | `SW/chunk-500-pre.sql` x50 |
| 353 | read | `size-read-4271.sql`: size read (stop line 1,500,000,000 bytes) |
| 354-403 | apply | `SW/chunk-500-pre.sql` x50 |
| 404 | read | `size-read-4271.sql`: size read (stop line 1,500,000,000 bytes) |
| 405-414 | apply | `SW/chunk-500-pre.sql` x10 |
| 415 | apply | `SW/final-20261220120000.sql` (the final request): pre-check, post-check (no NULL, no mismatch), ledger row |
| 416 | read | `../backlog-4263-prod/postcheck-20261220120000.sql`: post-check of 20261220120000 |
| 417 | read | `state-read-4271.sql`: read-back of the fill |
| 418 | read | `../backlog-4263-prod/postcheck-final-4271sw.sql`: final, state through 20261220120000 |
| 419 | read | `vacuum-read-4271.sql`: dead and live rows, vacuum and analyze times (information only) |
| 420 | apply | `SW/apply-20261220130000.sql` (the 130000 apply: NOT NULL, index and reader) |
| 421 | read | `../backlog-4263-prod/postcheck-20261220130000.sql`: post-check of the 130000 apply |
| 422 | apply | `analyze-after-20261220130000.sql`: `ANALYZE public.cloud_message_links;` |
| 423 | read | `SW/reader-plan-read-4271.sql`: raises unless the reader uses `cloud_message_links_deal_sort_idx` |
| 424 | read | `../backlog-4263-prod/postcheck-final-x3.sql`: final, state through 20261220130000 |
| 425 | read | `state-read-4271.sql`: state read after the last apply |

Size reads: 098, 149, 200, 251, 302, 353, 404. Chunk entries: 310 (305 needed for 152,277 NULL keys at
500, plus 5). `SW/apply-20261220120000.sql` (the whole fill in one statement) is not listed.

### What the sender does at 097 and 098

- **097** is `SW/chunk-1250.sql` at its md5 `cd94e595b51088a8c6830fe75527423d`: the sender's log holds an ok attempt (097.2) whose
  intent has this path and md5, so `next` counts 097 done and never sends it. Any other file listed at 097 would be
  sent once (harmless: every chunk request is NULL-only), so the list keeps the one that is done.
- **098** is the first size read. The log holds 098.1, a refused 1,250 chunk from an arm that no longer exists. Results are
  keyed by entry number, not by file: under the new arm that refusal is older than the arm, so `next` sends 098 as
  attempt 098.2 (the size read). No `resolve` is needed.

### Why 500 links, and the count before t0

Production (sitting B, statistics only, ruling cd235973): the chunk UPDATE was not read-cold (11 reads against 131,162
hits), about 6 WAL records a row (non-HOT), 4,295 full-page images in 5,000 rows; the full NULL count cost about 0.7 s a
chunk inside the 3,000 ms window. The three UPDATE statements took about 685, 1,390 and 2,464 ms (pg_stat_statements:
mean 1,513, sum 4,539); the 1,390 is the committed 1,250 chunk (097.2: 2,101.9 ms less its 690.7 ms count), the pairing of
the other two with the 2,500 and the second 1,250 request is not known. Scaled by rows, a 500 chunk's UPDATE is at most
about 1.0 s (2,464 / 1,250 x 500) for the early chunks. Late chunks cost more (estimate, UNTRACED): the UPDATE picks its
500 NULL rows by a scan from the first heap page, so each chunk first reads the pages earlier chunks already filled; on the
copies the buffer hits rose about 20 a 500 chunk. At production's count rate (0.1158 ms a page) the last chunks may pay up
to about 0.7 s more inside the window, until a vacuum clears the filled pages. Expect `update_ms` to climb through the
sitting; the 3,000 ms bound still stops a chunk that runs over. Every request
now counts the NULL keys BEFORE t0 and before its UPDATE, when it holds no row lock; `null_after` = `null_before` -
`updated`; the 3,000 ms bound still times from just before the UPDATE to the end of the request.

keepr-test timings do not transfer to production: the test copies ran the UPDATE about 25-35 times faster per row (the
committed 1,250 chunk: about 1.11 ms a row from pg_stat_statements, against 0.033-0.042 ms on the copy) and the count
14-21 times faster per heap page (0.1158 ms against 0.0056-0.0081). Only ratios between chunk sizes and between
statement shapes carry over.

### Growth per chunk and reuse of space

Measured on the test database's 90,000-link copies (BACKLOG-4271 chunk kit, call k3: ten 500-link chunks, fillfactor
100, the current statement; cc-k3.sql, answers of 2026-12-24): per 500-link chunk the heap grew 20 pages (163,840 B), the
indexes about 6 pages (pkey 2.2, uq 1.5, deal 1.9, owner 0.5, removed 0), about 26 pages (about 214 kB) in all, with about
383 kB of WAL, 25-30 pages dirtied, 0% HOT and 6.0-6.1 WAL records a row. At 305 chunks that is about 65 MB before any
space is reused, plus the 130000 index. The copy's rows are about production's width (26.0 links a page against 25.5).
Reuse: in the rolled-back order (call d1) the space a rolled-back 2,500 chunk wrote was NOT reused by the chunks after it
in the same transaction: each 1,250 chunk still grew the heap 50 pages, as in k2. That space is reusable only after a
vacuum records it as free. The mechanism of reuse after autovacuum is UNTRACED: no call measured it; it is PostgreSQL's
documented behavior (vacuum marks dead tuples' space free for new rows; files do not shrink), not observed here.

What to expect on production (estimates; reuse UNTRACED):
- Autovacuum should trigger at about 30,516 dead tuples (50 + 0.2 x 152,328). From 7,564 before the first 500 chunk that
  is around chunk 46, before the size read at 149. Whether it runs then, and how much space it returns, is UNTRACED.
- If it never runs, the read at 200 sees about 57,564 dead tuples and the read at 251 about 82,564: it raises on the
  dead-tuple term there.
- Database size at the end of the fill, 130000 index included (its part, about 9-12 MB, is an estimate): about 492-495 MB
  with no reuse, about 450-455 MB with reuse after each autovacuum. Both are far under the bytes term.

What the size read's two terms guard:
- **Database bytes over 1,500,000,000: the disk.** The Free plan has a fixed 2 GB disk; at 95% disk usage Supabase puts
  the database into read-only mode, and a full disk stops PostgreSQL (Supabase docs, "Understanding Database and Disk
  Size"). The write-ahead log (WAL) uses the same disk, grows during heavy writes, and can pass the default
  `max_wal_size` of 1 GB. This term reads database bytes only: it does not see WAL, so it is not proof of free disk.
- **Dead tuples over 61,500: bloat.** Autovacuum is not keeping up with the fill.
- **Neither term protects the organization's 500 MB database-size quota.** That is a billing quota summed over the
  organization's projects and averaged over the billing period; it does not trigger read-only mode. Production plus the
  test project already exceed it before this sitting. That is the owner's plan decision, not a stop rule here.

### The chunk requests

Every chunk request is the same file: NULL-only, so a re-send, or a send after the last NULL is gone, changes nothing.
Each one refuses unless 20261220110000 is applied, counts the NULL keys and notes the time, runs the UPDATE as its own
statement, and then raises, rolling the whole request back, when more than 3,000 ms have passed since just before the
UPDATE or when it updated fewer than 500 links while NULL keys remain (`null_before` - `updated` > 0). Otherwise it answers
one row: `chunk` = `updated`, `null_before`, `null_after`, `update_ms`, `in_db_ms`, `limit`. A chunk after the last NULL
is gone answers `updated` 0 and `null_after` 0: expected, not a stop.

**Arm only if** `chunk-read-4271-500.sql` (sent outside the sender immediately before the arm) shows: quiet (as below);
`null_without_message` = 0; `null_message_key` = 0; `chunks_needed_500` <= 308 (310 entries less 2); and
`chunk-read-4271-size.sql` shows `over_stop_line` and `over_dead_line` both false. Otherwise do not arm; the coordinator
decides.

Send no chunk request at minutes :20-:30 of any hour, nor between 03:30 and 04:40 UTC. A run of about 328
requests crosses those windows: the operator pauses (runs no `next`) and resumes after the window. Nothing in the list
changes for a pause: the arm stays (it expires at its own time, 12 h at most: re-arm on the same list if it does),
and `next` continues with the first entry without an ok result.

After every chunk `next`, before the next one, the operator reads both the answer (`update_ms`, `in_db_ms`, `updated`,
`null_before`, `null_after`) and the result (`elapsed_ms`). After every size read that answers: `db_bytes`, `n_dead_tup`,
`last_autovacuum`.

### Stop rules for the chunk requests

- **A size read that raises: stop and report.** It raises (`P0001 SIZE READ 4271 STOP: ...`, every value in the error
  text) when the database holds more than 1,500,000,000 bytes (the disk guard) or `cloud_message_links` has more than
  61,500 dead tuples (the bloat guard: twice the default autovacuum trigger of about 30,755). The sender records it as
  refused and deletes the arm itself. A missing statistics row or a NULL `n_dead_tup` counts as 0 for the dead-tuple
  term and is reported (`stats_row`, `n_dead_tup_null`); nothing else raises. Which term raised decides what comes next:
  - **Dead tuples only:** it can clear by itself once autovacuum runs. Resume only on the coordinator's word, after a fresh
    `chunk-read-4271-size.sql` (outside the sender; the same values, never raises) shows `last_autovacuum` later than in
    the raise and `over_stop_line` and `over_dead_line` both false.
  - **Database bytes (alone or with dead tuples):** it cannot clear by waiting. Vacuum makes space reusable but does not
    normally shrink the files. Do not wait for autovacuum: it needs the coordinator's ruling.
- **Resuming after a raise at entry N:** a new arm on the same list, then `next`. The sender sends entry N again as
  attempt N.2: its refusal is older than the new arm, so it does not block (keepr-prod-apply.js: a non-ok last result
  blocks only when its time is at or after the arm's creation; test T10). That second size read raises again if either
  condition still holds. There is no separate pause rule.
- A chunk that raises (over 3,000 ms since just before its UPDATE, or short with NULLs left) is refused and rolled
  back; the sender deletes the arm. Stop. Send `chunk-read-4271-500.sql` and report. Resume only on the coordinator's word.
- A chunk whose `elapsed_ms` is over 6,000 with an ok result: stop, delete the arm by hand, send
  `chunk-read-4271-500.sql`, report. Same resume rule.
- Any other refusal: stop and report; the arm is already deleted.
- A stop leaves the fill part-done: the keys set so far stay, no ledger row is written. Nothing reads them before
  20261220130000; the rollback files below still apply.

### No known result on a chunk request

1. Do not run `next`; the arm is already deleted.
2. Send `chunk-read-4271-500.sql` until `chunk_running` = 0 (the marker `chunk4271bpre500` is on line 1 of the file).
3. Compare its `sort_key_null` with the reference: the previous chunk entry's `null_after` (a size read between them
   changes nothing), or, for the first chunk of an arm, the `sort_key_null` of the chunk read taken before that arm.
   Lower by exactly min(500, reference) means the chunk committed: `resolve <seq> applied`. Equal means it rolled back:
   `resolve <seq> not-applied`. Anything else (a concurrent writer): report and wait. At 0 NULLs both read equal:
   `not-applied`.
4. On the coordinator's go: new arm, `state`, then the `resolve` from step 3 with `--read` on that state answer, then
   `next`. After `not-applied` the sender sends the entry again.

A size read with no known result is a read: `resolve <seq> not-applied` after a state read, then `next` sends it again.
A refusal with 55P03 or 40P01 (lock or deadlock) is a separate case: the sender keeps the arm for one re-send of that
entry after a state read and `resolve <seq> --read <state answer>`.

The final request follows the sitting A rule: send `marker-read-4271.sql` until its `running` count is 0, then read
the ledger for 20261220120000; the final request refuses a second send once committed, on its own ledger row.

### Preconditions for sitting B

- **B1.** Chunk size 500 with the count before t0 (ruling a5cd8ac1). The 130000 apply's lock window was measured on a
  90,000-link copy (328.6 ms and 271.4 ms), not at production size; the figure at production size is an estimate.
- **B2.** Sitting A finished with an ok 095; 096 and 097 are ok.
- **B3.** The quiet gate passes immediately before the first chunk sent (099) and again immediately before the 130000
  apply (420).
- The vacuum read before the 130000 apply is information only: it is not a gate.
- The draft rollback list for 20261220130000 is `../backlog-4271-chunk/DRAFT-ROLLBACK-LIST-130000.txt` (written by this
  generator; never listed, never armed): entries through the 130000 apply unchanged, then a state read,
  `SW/rollback-20261220130000.sql` (md5 `401e46b8a2a676de887299a4e47f56dd`, 11,452 bytes) and a state read.

### The quiet gate before the first chunk and before the 130000 apply

The gate is `quiet-read-4271.sql` (or the same columns in `chunk-read-4271-500.sql`), a read-only query sent outside the
sender immediately before the `next` that sends 099, and again immediately before the `next` that sends the 130000
apply. Not before every chunk. Every time, fresh.

Quiet means all of: the last write to `cloud_message_links` and to `cloud_messages` is more than 10 minutes old; no active
API session (`api_active` = 0); no session idle in a transaction (`idle_tx` = 0); no waiting lock (`waiting` = 0). Not
quiet: do not send. Wait and read again, or delete the arm.

### The ANALYZE file

`analyze-after-20261220130000.sql` is kind `apply`: it writes planner statistics. It writes no ledger row and changes no
definition. The last state read reports `last_analyze`.

### The reader-plan read

In its own request after the 130000 apply committed and after the ANALYZE. Red (the plan does not use
`cloud_message_links_deal_sort_idx`, or the index is not valid): hold and read; no rollback; report.

### Stop rules after the chunk requests

- **A red POST-CHECK (the 120000 or the 130000 post-check): stop.** No rollback until the coordinator has read the
  answer. For the 130000 post-check, the draft rollback list for 20261220130000 is the path, on the coordinator's read.
- **A red FINAL (final-4271sw, final-x3) or a red reader-plan read: hold and read.** No rollback; report it.
- **A red final request** (a NULL or a mismatch left, or the pre-check): nothing applied; stop; report.
- Rollback order for sitting B (each in its own list PR): `SW/rollback-20261220130000.sql`, then
  `SW/rollback-20261220110000.sql` (also removes 20261220120000), then the sitting A order above. Keys filled by the
  chunks stay until `rollback-20261220110000.sql` drops the column; nothing else needs undoing.

### No known result on the 130000 apply or the ANALYZE

The rule of sitting A applies: send `marker-read-4271.sql` until the entry's `running` count is 0 (markers
`pre4271x3`, `analyze4271x3`, each on line 1). The 130000 apply refuses a second send once committed, on its own ledger
row. The ANALYZE writes no ledger row and is repeatable: `resolve <seq> applied` if `last_analyze` of
`cloud_message_links` is later than its intent time, otherwise `resolve <seq> not-applied` and `next`.

### Never listed (sitting B)

- `quiet-read-4271.sql`, `chunk-read-4271.sql`, `chunk-read-4271-500.sql`, `chunk-read-4271-size.sql` and
  `marker-read-4271.sql`: sent outside the sender. The test fails if any is listed.
- `SW/apply-20261220120000.sql`, `SW/chunk-2500.sql` (no longer listed), `SW/rehearsal/*`, the harness, timing, probe and
  two-session files, the rollbacks and `readback-after-rollback-*`.

### Test-database rehearsal (written, not sent; each send needs the coordinator's go)

The same bytes are sent to the test database: each `SW/rehearsal/send-*.sql` file is the request body with the prefix
already applied. Order: 0, 3, 1, 2a with 2b, 4, 3b, 5. 5 only after 3b has passed.

| file | proves | does not prove | expected answer | expected time |
|---|---|---|---|---|
| `send-0-pre-read.sql` | the test database state the others rely on | anything about a send | one row: `sort_at_not_null` true, `sort_key_null` 0, `writer_at_20261220110000` true, `ledger_20261220120000` true, `track_activity_query_size` | under 1 s |
| `send-3-one-transaction.sql` | one request is one transaction (SET LOCAL holds; `now()` is the request start) | anything about the chunk | `lt` = `3s`, `gap_ms` >= 200 | about 0.2 s |
| `send-1-chunk-2500-noop.sql` | the chunk request on PostgreSQL 17: pre-check on a real catalog, the returned row, `update_ms` and `in_db_ms` against wall time | timing at production size, the updated counter with real NULL keys, the short-chunk term | `chunk` = `updated` 0, `null_after` 0, `limit` 2500 | under 1 s |
| `send-2a-marked-sleep.sql` + `send-2b-marker-read.sql` (2b while 2a runs) | where a line-1 marker sits in `pg_stat_activity.query` for a request sent this way | the value on production (compare `track_activity_query_size`) | 2b: `marker_pos` about 43, `query_len` = the body length, `track_activity_query_size` | 2a 20 s; 2b under 1 s |
| `send-4-stop0.sql` | the stop path and its message (limit 0 ms) | timing; the short-chunk term | P0001 `CHUNK 20261220120000 STOPPED, rolled back: ...` | under 1 s |
| `send-3b-one-transaction.sql` | one request is one transaction: the `SET LOCAL` still holds on the last statement and `now()` is the request start, 0.2 s before `clock_timestamp()` | anything about the chunk | `lt` = `3s` AND `gap_ms` >= 200 | about 0.2 s |
| `send-5-final-envelope.sql` | the final request's checks run and its ledger INSERT is accepted | the red path (no NULL keys to plant) | P0001 `REHEARSAL-ANSWER {...}`, `ledger_row` true | under 1 s |

`send-3b` can fail. If each statement ran in its own transaction, the `SET LOCAL` would have ended with the first
statement, so `lt` would not be `3s` (the session default), and `now()` would be that last statement's own start, so
`gap_ms` would be near 0 (the sleep is in an earlier statement). Either term failing stops the sequence before `send-5`.
`send-3` was sent first and answered `lt` `3s`, `gap_ms` 0; its gap term, `statement_timestamp() - now()`, is 0 by
construction inside one query message, so it could not fail and is superseded by `send-3b` (its `lt` term still counts).

`send-1` writes nothing because the test database's `sort_at` is NOT NULL (20261220130000 is applied there), so no
NULL key can exist; `send-0` shows it before `send-1` is sent. `send-4` and `send-5` refuse unless the database is
the test database.


`chunk-500-pre.sql` itself has not been sent to any database: the rehearsal above sent the 2,500 request, and the chunk
kit (`../backlog-4271-chunk`, call x1) measured the count-before-t0 shape on a copy, not this file's bytes.

<!-- gen_4271b end -->

<!-- gen_4276 begin: generated by supabase/tests/backlog-4272-release/gen_4276.py; do not hand-edit -->
## Entries 426-448: sitting C (BACKLOG-4276, 20261220150000..20261220190000)

Order (coordinator ruling): the portal release is live in production (its commit contains 7458776a7), then BACKLOG-4284
20261217120000, then BACKLOG-4271 20261220100000..20261220130000 (sittings A and B), then BACKLOG-4276 20261220150000,
160000, 170000, 180000 and 190000 in ONE sitting, on a new arm. BACKLOG-4275 (20261221*) and BACKLOG-4292 (20261222*)
come later, in their own lists; the later change to the submissions report comes after 20261220190000 and is not here.

| entry | kind | file | role |
|---|---|---|---|
| 426 | read | `supabase/tests/backlog-4272-release/state-read-4276.sql` | state read |
| 427 | read | `supabase/tests/backlog-4263-prod/postcheck-final-x3.sql` | starting-state final (state through 20261220130000, as the last final of sitting B) |
| 428 | read | `supabase/tests/backlog-4272-release/preread-4276.sql` | pre-read: raises unless every pin and absence the five pre-checks need holds (nothing is sent before it is ok) |
| 429 | apply | `supabase/tests/backlog-4276/apply-20261220150000.sql` | apply 20261220150000 (line 1 marker `pre4276t1`) |
| 430 | read | `supabase/tests/backlog-4263-prod/postcheck-20261220150000.sql` | post-check of 20261220150000 |
| 431 | read | `supabase/tests/backlog-4263-prod/postcheck-final-4276t1.sql` | final, state through 20261220150000 |
| 432 | read | `supabase/tests/backlog-4272-release/guard-read-4276.sql` | guard: raises when an organization holds more than 50 transaction_submissions |
| 433 | apply | `supabase/tests/backlog-4276/apply-20261220160000.sql` | apply 20261220160000 (line 1 marker `pre4276t2`) |
| 434 | read | `supabase/tests/backlog-4263-prod/postcheck-20261220160000.sql` | post-check of 20261220160000 |
| 435 | read | `supabase/tests/backlog-4263-prod/postcheck-final-4276t2.sql` | final, state through 20261220160000 |
| 436 | read | `supabase/tests/backlog-4272-release/guard-read-4276.sql` | guard: raises when an organization holds more than 50 transaction_submissions |
| 437 | apply | `supabase/tests/backlog-4276/apply-20261220170000.sql` | apply 20261220170000 (line 1 marker `pre4276t3`) |
| 438 | read | `supabase/tests/backlog-4263-prod/postcheck-20261220170000.sql` | post-check of 20261220170000 |
| 439 | read | `supabase/tests/backlog-4263-prod/postcheck-final-4276t3.sql` | final, state through 20261220170000 |
| 440 | read | `supabase/tests/backlog-4272-release/guard-read-4276.sql` | guard: raises when an organization holds more than 50 transaction_submissions |
| 441 | apply | `supabase/tests/backlog-4276/apply-20261220180000.sql` | apply 20261220180000 (line 1 marker `pre4276t4`) |
| 442 | read | `supabase/tests/backlog-4263-prod/postcheck-20261220180000.sql` | post-check of 20261220180000 |
| 443 | read | `supabase/tests/backlog-4263-prod/postcheck-final-4276t4.sql` | final, state through 20261220180000 |
| 444 | read | `supabase/tests/backlog-4272-release/guard-read-4276.sql` | guard: raises when an organization holds more than 50 transaction_submissions |
| 445 | apply | `supabase/tests/backlog-4276/apply-20261220190000.sql` | apply 20261220190000 (line 1 marker `pre4276t5`) |
| 446 | read | `supabase/tests/backlog-4263-prod/postcheck-20261220190000.sql` | post-check of 20261220190000 |
| 447 | read | `supabase/tests/backlog-4263-prod/postcheck-final-4276t5.sql` | final, state through 20261220190000 |
| 448 | read | `supabase/tests/backlog-4272-release/state-read-4276.sql` | state read after the last apply |

### One sitting

- All five applies are sent in this one sitting, in this order, each followed by its post-check and its final. Do not
  end the sitting between two 4276 applies. A stop rule below is the only reason to stop.
- Each post-check and final runs right after its own apply, never later: after 20261220190000 the 20261220160000
  post-check and the finals t2-t4 report a difference on `_mcp_team_visible`.
- 20261220160000 refuses while any ledger version from 20261220160000 up exists, so nothing of 4275 or 4292 may be
  applied before this sitting.

### Preconditions for sitting C

- **C1.** The production portal deployment's commit contains 7458776a7 (approval page 4, the claim parser with the team
  key). The coordinator reads the deployed commit. 20261220170000 must not be sent before it is live.
- **C2.** Sitting B finished with an ok last entry and its values as expected; the ledger ends at 20261220130000.
- **C3.** Armed from the merged SHA, with the list md5 that the merged SHA actually has.
- **C4.** The opening state read shows `max_submissions_per_organization` at most 50 (the pre-read and every guard raise
  above 50: owner first).

### Stop rules

- **A red PRE-READ or GUARD: stop.** Nothing of that step was sent. Report the refused terms.
- **A red POST-CHECK: stop.** No rollback until the coordinator has read the answer.
- **A red FINAL: hold and read.** No rollback; report it. The finals report F-12b as report-only.
- A non-empty `report_only` comes back as `ok`. The operator reads every answer before the next `next`.
- No rollback-and-re-apply rehearsal on production.

### Lost answer on an apply

As sitting A, with `marker-read-4276.sql` (never listed): send it until the entry's `running` count is 0, then read the
ledger for that version and report. Markers: line 1 of each apply file, `pre4276t1` .. `pre4276t5`. Every apply refuses a
second send once committed, on its own ledger row, with nothing changed.

### Apply files

Line 1 of each ends with ` marker: pre4276tN` (the shape of `../backlog-4271-s3a/apply-20261220100000.sql`). Without
that suffix each file is byte for byte the file sent on the test database in sittings T1-T5
(`sed '1s/ marker: pre4276t[1-5]$//' <file> | md5`).

| version | file md5 | md5 without the marker (sent on the test database) | migration and its md5 |
|---|---|---|---|
| 20261220150000 | `7cbaab3b5ffdce189691f3f8675e6ee8` | `eda816d7f1a43cf6b9b3e1659348d154` | `supabase/migrations/20261220150000_backlog_4276_team_settings.sql` `25e24af07660a6593460c6eb957e54b4` |
| 20261220160000 | `46ab1ed5507aba707adb9fd581919ff5` | `ae1370112b2b87a4adebadd0f87bcdcb` | `supabase/migrations/20261220160000_backlog_4276_team_readers.sql` `841345752acf5e6449aee09c5314fc1b` |
| 20261220170000 | `926613447dec46d13a5a63bc32395bd6` | `738b4ec0ce734df37f80196af2ec6c96` | `supabase/migrations/20261220170000_backlog_4276_team_wording.sql` `308c3ca4385feba0044553a15e3e880b` |
| 20261220180000 | `e4b279dd2ac34fc71fb3e93d465210d0` | `e0b52c216bd3b5af412805fb78d9ce61` | `supabase/migrations/20261220180000_backlog_4276_team_switch_read.sql` `098517f27fbb705e31f6084a347c9975` |
| 20261220190000 | `a14d268a6cc986d58b8834300cab1e2c` | `c5373aee87bf0672ba2b4bc1eab8c3d1` | `supabase/migrations/20261220190000_backlog_4276_team_visible_linear.sql` `8538dab92bd249eb07848fe4a3ccff20` |

### Rollback files (not list entries)

Not listed: the sender would send them in turn. A rollback replaces the entries from the red one onward, in its own list
PR, with its own review and arm. Order, newest first (each refuses while a later version is in the ledger):

1. `supabase/tests/backlog-4276/rollback-20261220190000.sql` (md5 `0259712b65f1e68d42931bdb76a26986`)
2. `supabase/tests/backlog-4276/rollback-20261220180000.sql` (md5 `49664eb6034b5d7cf4bfd40aade5feba`)
3. `supabase/tests/backlog-4276/rollback-20261220170000.sql` (md5 `8cde1e344598e9bf7f1a8539bcb06886`)
4. `supabase/tests/backlog-4276/rollback-20261220160000.sql` (md5 `6004f3fa2c4d8602b6cbef4a4a9c4e21`)
5. `supabase/tests/backlog-4276/rollback-20261220150000.sql` (md5 `3b5ebfcfdc2425ee9738fe83ec6cb92b`)

20261220170000's rollback closes at the first approval after the apply; 20261220150000's apply closes the 4271
20261220100000 rollback.
<!-- gen_4276 end -->

<!-- gen_4276tc begin: generated by supabase/tests/backlog-4272-release/gen_4276tc.py; do not hand-edit -->
## Entries 449-453: BACKLOG-4276, migration 20261220200000

On a new arm. Production starts at ledger 20261220190000, 374 rows, entries 001-448 done. `RELEASE-LIST.txt` through
entry 453 has md5 `dc9ee4cdc55c33af992d9da14d5a416a`.

| entry | kind | file | md5 | role |
|---|---|---|---|---|
| 449 | read | `supabase/tests/backlog-4272-release/preread-4276tc.sql` | `9a016d4ab4b5762defcc5843df8ef784` | pre-read: raises unless the database is in the state the migration needs |
| 450 | apply | `supabase/tests/backlog-4276-tc/apply-20261220200000.sql` | `1a9077982198eae7b19410900438fe08` | the migration unchanged and its ledger row (line 1 marker `pre4276tc`) |
| 451 | read | `supabase/tests/backlog-4276-tc/postcheck-20261220200000.sql` | `a4bbe1822c44c00bb4b7bdc2494d2b91` | post-check of the migration: one row, DOES NOT RAISE; pass = `all_ok` true, `checks` 91, `failed` empty |
| 452 | read | `supabase/tests/backlog-4263-prod/postcheck-final-4276tc.sql` | `6bc4cdb0f60960467ca39383967b2781` | cumulative post-check, state through 20261220200000; raises |
| 453 | read | `supabase/tests/backlog-4272-release/postread-4276tc.sql` | `a2e057a894afae3e1dace45ce2df2068` | post-read: ledger, team access on the connections, one transaction wrote both rows; raises |

### Preconditions

- **P1.** The production portal deployment's commit contains e9823b19e. The coordinator reads the deployed commit. The
  migration must not be sent before it is live. No read in this list can see the portal.
- **P2.** Armed from the merged SHA, with the list md5 that SHA has.

### Locks

The apply takes ACCESS EXCLUSIVE on `mcp_authorization_requests`, `mcp_connections` and `ai_app_connect_notices`, in that
order, and holds them until it commits. Every AI-app call and every connect waits meanwhile. On the test database the apply
took 23 to 120 ms; there `mcp_connections` was empty at the committed apply. `lock_timeout` is 3 s, for each lock.

### What each read guards and what it only reports

- **449** guards the ledger end and row count, the 18 function bodies the migration's pre-check pins, its three columns and two
  functions absent, the scope trigger, the approval-page version. Reported only: connections (total, active, by scope, scope
  `mcp:team`), requests, notices, locks other sessions hold or wait for on the three tables, idle and oldest transactions,
  the server version, whether `transaction_timeout` exists.
- **453** guards the ledger end and row count (+1), `team_access` true on every `mcp:team` connection and on no other connection
  last written at or before the apply, and that one transaction wrote the ledger row and `_mcp_connect_offer`.
  Reported only: the same counts. A read cannot see an earlier read's answer: the operator compares `connections_total` and
  `connections_by_scope` with the answer of 449. A person connecting or disconnecting in between changes them; report a
  difference. `team_access_true_other_scope` above 0 is expected only for a connection approved after the apply
  (`team_access_true_other_scope_first_consent` is later than the send time of 450); otherwise stop and report.

### Stop conditions

| entry | stops on | then |
|---|---|---|
| 449 | SQLSTATE 22P02, text `PREREAD 4276TC REFUSED: ...`; or any other error | nothing was sent; report the terms and values |
| 450 | P0001 `MIGRATION 20261220200000 REFUSED, nothing changed: ...` or P0001 `POST-CHECK 20261220200000 FAILED: ...` | rolled back, nothing applied; report |
| 450 | 55P03 or 40P01 | rolled back, nothing applied; the arm is kept. Do not run `next`: report. One re-send only on the coordinator's go, after `state` and `resolve 450 --read <state answer>` |
| 450 | any other SQLSTATE | rolled back, nothing applied; report |
| 450 | result unknown (no answer, timeout) | the lost-answer procedure below |
| 451 | **no SQLSTATE: the sender records `ok` even when it is red.** Stop when `all_ok` is not true, `checks` is not 91 or `failed` is not empty; or on any error | do not run `next`; ask the coordinator before the rollback |
| 452 | 22P02 `POSTCHECK final-4276tc FAILED: ...` | report, do not act; no rollback |
| 453 | 22P02 `POSTREAD 4276TC REFUSED: ...`; or any other error | stop; report the terms and values |

- The operator reads every answer before the next `next`. A non-empty `report_only` at 452 comes back as `ok`; which
  lines are expected there: `../backlog-4263-prod/README.md` (F-12b).
- A red 452 blocks 453: the sender sends 452 again under every new arm. On the coordinator's ruling, `accept 452 --notice <row>`
  records the red read as accepted; the next arm then sends 453 as a normal entry.
- The sitting of 2026-12-25 ended at a red 452 (one term about a plan row, accepted). 453 was not sent; it is the first
  entry the next arm sends (the BACKLOG-4275 section below).
- `postcheck-20261220200000.sql` in `../backlog-4263-prod/` is not listed: every object row it checks is also in 452.

### Lost answer on 450

1. Never re-send the apply. Do not run `next`; the sender has deleted the arm.
2. One ledger read: `marker-read-4276tc.sql`, read-only, outside the sender, at least one minute after the send. `ledger_row`
   true: applied. `ledger_row` false and `running` 0: not applied. `running` above 0: not finished; read again later.
3. Report. On the coordinator's go: a new arm, one `state`, then `resolve 450 applied --read <state answer>` when the ledger
   row is present, and `next` sends 451.
4. When the ledger row is absent, stop there. `resolve 450 not-applied` followed by `next` sends the apply again: only on a
   separate go.

### Rollback (not a list entry)

`supabase/tests/backlog-4276-tc/rollback-20261220200000.sql`, md5 `2981c9bb7b790eb88ad406770e450846`. It is only in the draft list
`supabase/tests/backlog-4276-tc/DRAFT-ROLLBACK-LIST-200000.txt`, which is never armed as it is.

1. Only on the coordinator's go. The database first, then the portal.
2. On a branch, copy the draft list over `RELEASE-LIST.txt`, commit, and arm from that commit. This list's check and tests are
   red on that branch by design; it is not merged.
3. 451 is the read before the rollback, 452 the rollback, 453 the pre-read again: the state before the apply is back.
4. Lost answer: as above, with `running` of the rollback; `ledger_row` false means it was applied.

It refuses, changing nothing (P0001 `ROLLBACK 20261220200000 REFUSED, nothing changed: ...`), when a later migration has been applied,
when its own ledger row is missing, when one of the ten functions is not this migration's, while any connection has team access,
or while a due connect notice has it. The first person approved with team access closes it until that connection is removed.
Never write this migration's ledger row again. Read 451 compares transaction ids and refuses when it was written again.

While 20261220200000 is applied, the rollbacks of 20261220160000 to 20261220190000 refuse on it (a later version is in the ledger), and
the rollback of 20261220150000 refuses because `_mcp_enter` is no longer the body it pins.

### The held BACKLOG-4298 entries (PR 3830, not merged, not armed)

They are numbered 449-452 there. They no longer have to go before BACKLOG-4275 (ruling 706c8fe7): they go after the last applied
entry when they are taken up, in the same order: pre-read, apply, post-read, vacuum read. Entries 454-465 belong to
BACKLOG-4275 (its section below). On that branch, after merging develop:

- `../backlog-4298-del/gen.py`: `FIRST` becomes the entry after the last one listed, `BASE_MD5` the md5 of the list through that
  last entry, and its texts and selftest cases that name 449-452, 450 and 001-448 follow. Then `write-list`.
- `scripts/__tests__/prodApply-4272.test.ts`: the slice md5, the entry numbers and `REMOVAL_FIRST` move the same way.
- Its review re-reads its pins on production as it is then: 20261221115000 replaces `set_my_cloud_autosave` and adds a table
  that can hold a row of those accounts (`cloud_file_purges`).
- Its README sections name the new numbers. Its change to `gen_4276.py` is already here, byte for byte.
- None of the function bodies its pre-read pins is written by 20261220200000.
<!-- gen_4276tc end -->

<!-- gen_4275 begin: generated by supabase/tests/backlog-4272-release/gen_4275.py; do not hand-edit -->
## Entries 454-465: BACKLOG-4275, migrations 20261221100000, 20261221110000, 20261221115000

Sitting 1, on a new arm. Production starts at ledger 20261220200000, 375 rows. `RELEASE-LIST.txt` through entry 465 has
md5 `e218af07d852ec86544cc8f72d061140`.

| entry | kind | file | md5 | role |
|---|---|---|---|---|
| 454 | read | `supabase/tests/backlog-4272-release/preread-4275.sql` | `29c96a73a9ac264aecd92f9b77b15411` | pre-read: raises unless the database is in the state the three migrations need |
| 455 | apply | `supabase/tests/backlog-4275/apply-20261221100000.sql` | `ef7b172be8e225c9c84e5ece89560da7` | migration 20261221100000 unchanged and its ledger row (marker `pre4275f1`) |
| 456 | read | `supabase/tests/backlog-4263-prod/postcheck-20261221100000.sql` | `097ede6ee632a7b744c3511bf6aa0d56` | post-check of 20261221100000; raises |
| 457 | read | `supabase/tests/backlog-4263-prod/postcheck-final-4275f1.sql` | `92e7449c6ce5ceb7a7168121bbc1bf92` | cumulative post-check, state through 20261221100000; raises |
| 458 | apply | `supabase/tests/backlog-4275/apply-20261221110000.sql` | `530f17d4d54c9b8f5d5a1b50155472d1` | migration 20261221110000 unchanged and its ledger row (marker `pre4275f2`) |
| 459 | read | `supabase/tests/backlog-4263-prod/postcheck-20261221110000.sql` | `e5b325f0370458b667feaa3f8431a175` | post-check of 20261221110000; raises |
| 460 | read | `supabase/tests/backlog-4263-prod/postcheck-final-4275f2.sql` | `57ae47036ca297fdb8bd9fbbb8fdaa7e` | cumulative post-check, state through 20261221110000; raises |
| 461 | read | `supabase/tests/backlog-4272-release/midread-4275.sql` | `102ecc32643316056b7bec4aaa77c07f` | mid-read: what 20261221115000 needs, and the locks on `storage.objects` and `auth.users`; raises |
| 462 | apply | `supabase/tests/backlog-4275/apply-20261221115000.sql` | `0999f9e6acd6f234556960d64815850f` | migration 20261221115000 unchanged and its ledger row (marker `pre4275f3`) |
| 463 | read | `supabase/tests/backlog-4263-prod/postcheck-20261221115000.sql` | `25734e56ee60f68c5c6b8f12f4f19130` | post-check of 20261221115000; raises |
| 464 | read | `supabase/tests/backlog-4272-release/postread-4275.sql` | `5830264503b3e721f2c88aaaec54e96c` | post-read: ledger, one transaction per migration; raises |
| 465 | read | `supabase/tests/backlog-4263-prod/postcheck-final-4275f3.sql` | `6cd4a1863b1915a91ae19bcdbaa76a23` | cumulative post-check, state through 20261221115000; raises |

### Before entry 454

1. The coordinator writes the notice row that accepts the red entry 452. `accept 452 --notice <that row>` records it; it sends
   nothing. Without it the sender sends 452 again and deletes the arm. `accept` works only while the list names 452 at the same
   path and md5, for a read whose last attempt was refused.
2. Arm. The first `next` sends **entry 453**, for real, through the sender: it was never sent before. The go names it. It must
   answer ok: the ledger still ends at 20261220200000 with 375 rows.
3. Then 454 onward, one `next` at a time.

### Preconditions

- **P1.** Armed from a pushed commit; the before-note states its SHA and the list md5; entries 001-453 are develop's.
- **P2.** Each migration file has the md5 of the copy applied on the hosted test database: 20261221100000 `f23f96514b2b81acc6c0d947363b4730`, 20261221110000 `13ddd1f415b67a842933665d6a8d09e3`, 20261221115000 `51980008237076732ff5d391eebe99b3`. The apply files differ
  from the ones sent there by the marker at the end of line 1 only.
- **P3.** A quiet window, outside minutes 20 to 26 of the hour (the erase job runs at :23): 20261221115000 makes Storage and sign-ins wait.

No portal or desktop deploy has to go first: the two message tools keep their signatures, and released desktops ignore the new keys
of the state answer.

### Locks

| entry | locks, until the apply commits |
|---|---|
| 455 | ACCESS EXCLUSIVE on `cloud_autosave_settings`, `cloud_release_switches`, `cloud_message_files` |
| 458 | ACCESS EXCLUSIVE on `cloud_message_files` |
| 462 | ACCESS EXCLUSIVE on `storage.objects` (every Storage read and write waits); SHARE ROW EXCLUSIVE on `auth.users` (sign-ups and sign-ins wait) |

`lock_timeout` is 3 s for each lock: a lock not free in that time fails the apply and nothing is applied. On the hosted test
database the three applies took 1.43 s, 1.05 s and 1.74 s, network included. **Expected on production for 462: 1 to 3 s.**

Production runs PostgreSQL 17.6 (read from the answers of entries 449 and 453 to 465), the hosted test database 17.11: the same major version. No time
or lock figure here depends on the difference.

### What each read guards

- **454** guards the ledger end and row count; 11 function bodies the three pre-checks pin, with owner, mode and settings; every object
  of the three migrations absent; no removed file row that still holds a name, type, size or blob; the storage policy;
  `supautils.policy_grants` naming `storage.objects`; approval page and connections below version 5; row security not forced.
- **461** guards the same for 20261221115000 alone, and that no transaction older than 10 seconds holds a lock on `storage.objects` or
  `auth.users`.
- **464** guards the ledger end and row count (+3) and that one transaction wrote each ledger row and that migration's function.
- Reported only, everywhere: plans, feature definitions, plan rows, file rows, blobs and their bytes, bucket objects, settings,
  the switch `files_upload`, connections by notice version, the erase job's live indicator, locks. Compare 464 with 454:
  `feature_definitions` +1; `plan_features` + the number of `plans`; `files_upload` false; `file_purges_owed` 0. A difference
  a person can have made meanwhile is reported, not judged.

### Stop conditions

| entry | stops on | then |
|---|---|---|
| 453 | 22P02 or any other error | stop; report |
| 454 | 22P02 `PREREAD 4275 REFUSED: ...`; or any other error | nothing was applied; report the terms and values |
| 455, 458, 462 | P0001 `MIGRATION <version> REFUSED, nothing changed: ...` or `POST-CHECK <version> FAILED: ...`; or any other SQLSTATE | rolled back, that migration is not applied; report |
| 455, 458, 462 | 55P03 or 40P01 | rolled back; the arm is kept. Do not run `next`: report. One re-send only on the coordinator's go, after `state` and `resolve <entry> --read <state answer>` |
| 455, 458, 462 | result unknown | the lost-answer procedure below |
| 462 | **ok, but `elapsed_ms` is above 10000** (see below) | send nothing further, even on ok; delete the arm file; report the time. The migration is applied: no rollback without a go |
| 456, 459, 463 | 22P02 `POSTCHECK <version> FAILED: ...`; or any other error | stop; ask the coordinator before any rollback |
| 457, 460, 465 | 22P02 `POSTCHECK final-4275f<n> FAILED: ...`; or any other error | stop; report; no rollback |
| 461 | 22P02 `MIDREAD 4275 REFUSED: ...`; or any other error | 20261221115000 is not sent; report |
| 464 | 22P02 `POSTREAD 4275 REFUSED: ...`; or any other error | stop; report the terms and values |

- The operator reads every answer before the next `next`. No red is reinterpreted during the sitting.
- `elapsed_ms` of 462 is only in `~/Library/Logs/keepr-prod-apply/release-4272/462.<attempt>.result`; the sender does not print it. After an ok the arm
  stays: when the time is above the limit, delete the arm file, so that no later `next` can send.
- Check the clock (P3) again right before the `next` that sends 462, not only at the start.
- A non-empty `report_only` at 457, 460 or 465 comes back as `ok`; the one line expected there is the service_role grants of
  `submission_checklist_items` (`../backlog-4263-prod/README.md`, F-12b).
- A stop between two applies leaves a working state: the switch `files_upload` is off, so no file can be written or read.
  20261221110000 without 20261221115000 must not stay when that switch goes on.

### Lost answer on an apply

1. Never re-send it. Do not run `next`; the sender has deleted the arm.
2. `marker-read-4275.sql`, read-only, outside the sender, at least one minute after the send. `ledger_row` true: applied.
   `ledger_row` false and `running` 0: not applied. `running` above 0: not finished; read again later. While a rollback runs, the
   apply row of the same version can count it too: read the rollback row first.
3. Report. On the coordinator's go: a new arm, one `state`, then `resolve <entry> applied --read <state answer>` when the ledger row
   is present. `resolve <entry> not-applied` followed by `next` sends the apply again: only on a separate go.

### Lost answer on a rollback

The reverse of an apply: `ledger_row` **false** and `running` 0 means the rollback **was applied**; `ledger_row` true and `running` 0 means it was
not. `running` above 0: not finished; read again later. Never re-send it. Report.

### Rollback (not list entries)

Newest first, only on the coordinator's go:

- `supabase/tests/backlog-4275/rollback-20261221115000.sql` (md5 `84cd0d32df948c69c88d741852e7e126`), read first: `rollback-preread-4275f3.sql`; stop point after 20261221115000: `DRAFT-ROLLBACK-LIST-115000.txt`
- `supabase/tests/backlog-4275/rollback-20261221110000.sql` (md5 `7822d051650fd7116da1f7d3ee80a076`), read first: `rollback-preread-4275f2.sql`; stop point after 20261221110000: `DRAFT-ROLLBACK-LIST-110000.txt`
- `supabase/tests/backlog-4275/rollback-20261221100000.sql` (md5 `18a41f42c2d48ac47fd3b27778b61929`), read first: `rollback-preread-4275f1.sql`; stop point after 20261221100000: `DRAFT-ROLLBACK-LIST-100000.txt`

Each draft list keeps the entries up to that stop point, then sends each rollback after its read, then the pre-read again. It is
copied over `RELEASE-LIST.txt` on a branch, committed and armed from there; it is never armed as it is. The rollback of 20261221115000 takes
ACCESS EXCLUSIVE on `storage.objects` and on `auth.users`: every sign-in waits until it commits.

They refuse, changing nothing, when a body is not this card's or a later version of this item is in the ledger. 20261221100000's also refuses
while a web message wrapper of 20261231100000 exists (that version goes first), once a person changed the attachments setting,
once the switch is on, once a plan row or an organization override of `cloud_file_quota_mb` was edited, or when a file row holds text.
20261221115000's refuses while an attachments purge is owed.

While these three are applied, the rollback of 20261220200000 refuses (a later version is in the ledger).

### Rehearsal

`harness-4275-card-rehearsal.sql` is one rolled-back call for the hosted test database, never production. Its order, its
expected answer and what it cannot show are in its header; `gen_4275.py judge <saved answer>` reads the answer.

Result: sent once on 2026-12-25 at commit 43bd37381, file md5 `a71a907f04cd858f125a146f6c422b39`, judged `rehearsal: OK`; 1,913.7 ms in all,
locks held at most 1,746.3 ms (pm_comments row 8f9079aa, accepted in row 8f12844e). The file here is the one that was sent.

### Result

Sent on production on 2026-12-25: entry 453 and entries 454-465, all 13 ok. Entry 462 took 916 ms. The ledger ends at 20261221115000 with
378 rows (pm_comments row 35e81fb9).
<!-- gen_4275 end -->

<!-- gen_4292 begin: generated by supabase/tests/backlog-4272-release/gen_4292.py; do not hand-edit -->
## Entries 466-476: BACKLOG-4292, migrations 20261222100000, 20261222110000, 20261222120000, 20261222130000

Sitting 2, on a new arm, after entry 465 is done. Production starts at ledger 20261221115000, 378 rows. `RELEASE-LIST.txt` through entry
476 has md5 `9b7a67537c86d35f98e3c32bdc201e49`.

**Result: run on production on 2026-12-25, all 11 entries ok** (pm_comments row af8c4f38). The ledger ended at 20261222130000, 382 rows.

| entry | kind | file | md5 | role |
|---|---|---|---|---|
| 466 | read | `supabase/tests/backlog-4272-release/preread-4292.sql` | `0c9a69c3b0ab4672896f2e950158ed9e` | pre-read: raises unless the database is in the state the four migrations need |
| 467 | apply | `supabase/tests/backlog-4292/apply-20261222100000.sql` | `dbbd3fac783dae7a2fdd99db1045515c` | migration 20261222100000 unchanged, its own post-check and its ledger row (marker `pre4292d1`) |
| 468 | read | `supabase/tests/backlog-4272-release/postcheck-4292d1.sql` | `d664eba6bd5e4ef254d7bb8c53900d30` | state after 20261222100000: every decision object, both ways; raises |
| 469 | apply | `supabase/tests/backlog-4292/apply-20261222110000.sql` | `649f0ce29b1788c660b7184808020b13` | migration 20261222110000 unchanged, its own post-check and its ledger row (marker `pre4292d2`) |
| 470 | read | `supabase/tests/backlog-4272-release/postcheck-4292d2.sql` | `d5398ffaa565a1712aa3c5ecba1aef15` | state after 20261222110000: every decision object, both ways; raises |
| 471 | apply | `supabase/tests/backlog-4292/apply-20261222120000.sql` | `3946f4452ef40eb60d6d774f801eeb14` | migration 20261222120000 unchanged, its own post-check and its ledger row (marker `pre4292d3`) |
| 472 | read | `supabase/tests/backlog-4272-release/postcheck-4292d3.sql` | `5bd5d674dae62814b6027d41f5d51d2d` | state after 20261222120000: every decision object, both ways; raises |
| 473 | apply | `supabase/tests/backlog-4292/apply-20261222130000.sql` | `b0b402910357e5209cfbfff5accc1e30` | migration 20261222130000 unchanged, its own post-check and its ledger row (marker `pre4292d4`) |
| 474 | read | `supabase/tests/backlog-4272-release/postcheck-4292d4.sql` | `0799632445ba9a2b8d96057e16a21267` | state after 20261222130000: every decision object, both ways; raises |
| 475 | read | `supabase/tests/backlog-4272-release/postread-4292.sql` | `caf7b6beb8d9e5ebe62bb09ab98d4cf4` | post-read: ledger, one transaction per migration, owner list, older tracker objects untouched; raises |
| 476 | read | `supabase/tests/backlog-4263-prod/postcheck-final-4275f3.sql` | `6cd4a1863b1915a91ae19bcdbaa76a23` | the cumulative post-check of entry 465 again: this card disturbed nothing it covers; raises |

### Preconditions

- **P1.** Armed from a pushed commit; the before-note states its SHA and the list md5; entries 001-465 are unchanged.
- **P2.** Each migration file has the md5 of the copy applied on the hosted test database: 20261222100000 `cb03f00a28321c1c57c6c600e07b01b8`, 20261222110000 `0d7462786912a55fb17329964e83dada`, 20261222120000 `594bab2b628650c92268f2374ab1836e`, 20261222130000 `a569ae86f9191b3a86ea3ff5bec43db8`. The
  apply files differ from the ones sent there by the marker at the end of line 1 only.
- **P3.** The applies come before the admin portal code that calls these functions is deployed to production. Nothing in production calls them earlier.
- **P4.** The internal accounts are the ones the owner was told about: the first apply copies that list and then locks it. The pre-read refuses
  when the counts differ. Then stop and ask him; an account added later needs a new migration.
- **P5.** Agents pause tracker writes during the sitting: entry 467 makes writes to `pm_backlog_items` wait.

**Not proven on production:** the real owner path, an answer given through the admin portal session. No read of this card exercises it.

### Locks

| entry | locks, until the apply commits |
|---|---|
| 467 | SHARE ROW EXCLUSIVE on `pm_backlog_items` (two foreign keys to it): writes to it wait, reads and new comments do not |
| 469 | none on an existing table |
| 471 | ACCESS EXCLUSIVE on three of the new tables, empty at that time |
| 473 | none on an existing table |

`lock_timeout` is 3 s for each lock: a lock not free in that time fails the apply and nothing is applied. On the hosted test database the four
applies took 1.40 s, 1.09 s, 1.12 s and 0.97 s at most, network included. **Expected on production for each: 1 to 3 s.** Each apply makes the API reload its schema.

Production runs PostgreSQL 17.6 (read from the answers of entries 449 and 453 to 465), the hosted test database 17.11: the same major version. No time
or lock figure here depends on the difference.

### What each read guards

- **466** guards the ledger end and row count; that no decision object and no 20261222 version exists; the status CHECK of `pm_backlog_items`; the
  internal account counts; the role `authenticator`; no transaction older than 10 seconds with a write lock on `pm_backlog_items`.
- **468, 470, 472, 474** judge themselves against values worked out from the migrations' text (`model_4292.py`). They also guard the ledger, that one transaction
  wrote the ledger row and the migration's function, the owner list (its count, 2 rows, not who is on it) and that no older function, trigger or
  CHECK of the tracker was written since the first apply.
  - **Compared.** Functions, found by name, so a missing, changed or extra one refuses: argument types, body, owner, security mode, volatility, settings,
    EXECUTE for `anon`, `authenticated`, `service_role` and PUBLIC. The five tables: row security, privileges of the three API roles, column names,
    types, order and NOT NULL, the number of constraints by kind and whether they are validated. Policies: name, command, roles. Triggers: name,
    function, ALWAYS state. Indexes: name, valid. The two sequences: no API role.
  - **Not compared.** Column defaults, identity kind, CHECK text, foreign key target and ON DELETE, policy USING text, trigger timing and events, index
    columns, argument defaults, return type, table owner, the seed query. An extra table, view or sequence is not seen after the first apply: only
    466 looks for those by name. An ok means the statements of the apply ran: its bytes are pinned and it is one transaction.
- **475** guards the ledger, one transaction for each migration, the owner list and the older tracker objects.
- **476** is the file of entry 465 again. The decision objects are outside what it covers; it shows that this card changed nothing that it does cover.
- Reported only: row counts of the decision tables, the older tracker functions (count and md5 of the list) and triggers (name, function, md5), locks.
  Compare `older_tracker_functions` and `tracker_triggers` of 475 with 466: they must be equal, and `trg_sync_item_number_seq` must be among them.

The kit's `final-check-4292*.sql` files are not listed: they return facts for a script to judge, and the sender records any answer as ok.

### Stop conditions

| entry | stops on | then |
|---|---|---|
| 466 | 22P02 `PREREAD 4292 REFUSED: ...`; or any other error | nothing was applied; report. When the internal_roles term is named: ask the owner |
| 467, 469, 471, 473 | P0001 (`4292 pre-check ...`, `4292: the owner list is empty`, `POST-CHECK <version> FAILED: ...`) or any other SQLSTATE | rolled back, that migration is not applied; report |
| 467, 469, 471, 473 | 55P03 or 40P01 | rolled back; the arm is kept. Do not run `next`: report. One re-send only on the coordinator's go, after `state` and `resolve <entry> --read <state answer>` |
| 467, 469, 471, 473 | result unknown | the lost-answer procedure below |
| 467, 469, 471, 473 | ok, but `elapsed_ms` is above 10000 (see below) | send nothing further, even on ok; delete `~/Library/Application Support/keepr-prod-apply/arm.json`; report the time. The migration is applied: no rollback without a go |
| 468, 470, 472, 474 | 22P02 `POSTCHECK 4292D<n> REFUSED: ...`; or any other error | stop; ask the coordinator before any rollback |
| 475 | 22P02 `POSTREAD 4292 REFUSED: ...`; or any other error | stop; report the terms and values |
| 475 | **ok, but `tracker_triggers` or `older_tracker_functions` is not equal to 466's** | send nothing further, even on ok; delete `~/Library/Application Support/keepr-prod-apply/arm.json`; report both. The raising term does not see a dropped trigger |
| 476 | 22P02 `POSTCHECK final-4275f3 FAILED: ...`; or any other error | stop; report; no rollback |

- The operator reads every answer before the next `next`. No red is reinterpreted during the sitting.
- `elapsed_ms` is only in `~/Library/Logs/keepr-prod-apply/release-4272/<entry>.<attempt>.result`; the sender does not print it. After an ok the arm stays:
  when the time is above the limit, delete the arm file (`~/Library/Application Support/keepr-prod-apply/arm.json`), so that no later `next` can send.
- The one `report_only` line expected at 476, as at 465, is the service_role grants of `submission_checklist_items`
  (`../backlog-4263-prod/README.md`, F-12b). It comes back as `ok`.
- Somebody replacing an older tracker function during the sitting makes the next check refuse; that is a stop like any other.
- A stop between two applies leaves a working state: nothing in production calls the functions yet. A decision must not be created before entry 473 is done.

### Lost answer on an apply

1. Never re-send it. Do not run `next`; the sender has deleted the arm.
2. `marker-read-4292.sql`, read-only, outside the sender, at least one minute after the send. `ledger_row` true: applied. `ledger_row` false and
   `running` 0: not applied. `running` above 0: not finished; read again later.
3. Report. On the coordinator's go: a new arm, one `state`, then `resolve <entry> applied --read <state answer>` when the ledger row is present.
   `resolve <entry> not-applied` followed by `next` sends the apply again: only on a separate go.

### Lost answer on a rollback

The reverse of an apply: `ledger_row` **false** and `running` 0 means the rollback **was applied**; `ledger_row` true and `running` 0 means it was
not. `running` above 0: not finished; read again later. Never re-send it. Report.

### Rollback (not list entries)

Newest first, only on the coordinator's go:

- `supabase/tests/backlog-4292/rollback-20261222130000.sql` (md5 `d8dca218b28bd756ddd55a849ab0c0f9`), read first: `rollback-preread-4292d4.sql`; stop point after 20261222130000: `DRAFT-ROLLBACK-LIST-130000.txt`
- `supabase/tests/backlog-4292/rollback-20261222120000.sql` (md5 `389b3c0037c46d7544dc7d1599091206`), read first: `rollback-preread-4292d3.sql`; stop point after 20261222120000: `DRAFT-ROLLBACK-LIST-120000.txt`
- `supabase/tests/backlog-4292/rollback-20261222110000.sql` (md5 `ea3c997fd1b258b5399a63b47821538f`), read first: `rollback-preread-4292d2.sql`; stop point after 20261222110000: `DRAFT-ROLLBACK-LIST-110000.txt`
- `supabase/tests/backlog-4292/rollback-20261222100000.sql` (md5 `2067cd60e78aa5bf764a61b296558be3`), read first: `rollback-preread-4292d1.sql`; stop point after 20261222100000: `DRAFT-ROLLBACK-LIST-100000.txt`

Each draft list keeps the entries up to that stop point, then sends each rollback after its read, then the pre-read again. It is copied over
`RELEASE-LIST.txt` on a branch, committed and armed from there; it is never armed as it is.

**The rollback closes with the first decision.** 20261222120000's refuses once any event row exists and 20261222100000's once any decision or hold exists, and rows of
these tables cannot be deleted. From then on the way is a new migration. 20261222130000's and 20261222120000's also refuse when a body is not theirs. None of the four
looks at later versions of other items; none of those uses these objects. 20261222100000's takes ACCESS EXCLUSIVE on `pm_backlog_items`.

### Rehearsal

`harness-4292-card-rehearsal.sql` is one rolled-back call for the hosted test database, never production. Its order, its expected answer and what it
cannot show are in its header; `gen_4292.py judge <saved answer>` reads the answer.

Result: sent once on 2026-12-25 at commit f9fdca906, file md5 `08c63f5b712e60df70cf1ec8e12ee7b0`, judged `rehearsal: OK`; 1,703.4 ms in all, locks held at most
1,547.1 ms (pm_comments row 4c77a7d7). The file here is the one that was sent: the check refuses when it moves.
<!-- gen_4292 end -->

<!-- gen_4276s3 begin: generated by supabase/tests/backlog-4272-release/gen_4276s3.py; do not hand-edit -->
## Entries 477-483: BACKLOG-4276, migrations 20261229100000 and 20261229110000

Sitting 3, on a new arm. Production starts at ledger 20261222130000, 382 rows. `RELEASE-LIST.txt` through entry 483 has md5
`a3b7f214ef20267aff2905c5aeebba02`.

| entry | kind | file | md5 | role |
|---|---|---|---|---|
| 477 | read | `supabase/tests/backlog-4272-release/preread-4276s3.sql` | `66e13343a7ba81ab4346150fafaa137b` | pre-read: raises unless the database is in the state the two migrations need |
| 478 | apply | `supabase/tests/backlog-4276-q30/apply-20261229100000.sql` | `4396d3dee24b64e0c26aad5e3dfefded` | migration 20261229100000 unchanged and its ledger row (marker `pre4276q30`) |
| 479 | read | `supabase/tests/backlog-4272-release/postcheck-q30-4276s3.sql` | `055cdeecb1661ae6b15692cacb4cf5b7` | post-check of 20261229100000; raises |
| 480 | apply | `supabase/tests/backlog-4276/apply-20261229110000.sql` | `ecfd61c361211ae70bd1cb1423c7c86b` | migration 20261229110000 unchanged and its ledger row (marker `pre4276t6`) |
| 481 | read | `supabase/tests/backlog-4263-prod/postcheck-20261229110000.sql` | `fb56995329f6de55601a9981ba7a1fa8` | post-check of 20261229110000; raises |
| 482 | read | `supabase/tests/backlog-4272-release/postread-4276s3.sql` | `15d025b800713519fff3ad457487fc81` | post-read: ledger, one transaction per migration; raises |
| 483 | read | `supabase/tests/backlog-4263-prod/postcheck-final-4276t6.sql` | `a18cf43f75637f9196875ba089fa2339` | cumulative post-check, state through 20261229110000; raises |

### Preconditions

- **P1.** BACKLOG-4275 and BACKLOG-4292 are applied and every entry before 477 is done.
- **P2.** Armed from a pushed commit; the before-note states its SHA and the list md5.
- **P3.** Both apply files are byte for byte the ones applied on the hosted test database.
- **P4.** A quiet window, outside minutes 20 to 26 of the hour (the erase job runs at :23).

PostgreSQL: production answered 17.6 on 2026-12-25, the hosted test database 17.11: the same major version.

No portal or desktop deploy has to go first. The settings card for IT admins appears with the portal that has it.

### Locks

Each apply replaces one function: its catalogue row only, no table. Callers do not wait. `lock_timeout` is 3 s. **Expected on
production: about 1 s each.**

`elapsed_ms` of a send is in `~/Library/Logs/keepr-prod-apply/release-4272/<entry>.<attempt>.result`. Read it after 478 and after 480.

### What each read guards

- **477** guards the ledger end, the row count and each version of BACKLOG-4275 and BACKLOG-4292 by name; the five function
  bodies the two migrations replace or use; the grants on both functions, on the two settings tables and on
  `transaction_submissions`; and the settings that 483 pins, with that file's values:
  - mcp_settings.notice_version is 4
  - feature ai_team_tools default is false
  - cron job cloud-todo-purge: 37 4 * * * | SELECT public._cloud_todo_purge() | postgres | active | this database
  - cron job mcp-unused-client-prune: 53 3 * * * | SELECT public._mcp_prune_unused_clients() | postgres | active | this database
  - cron job cloud-blob-erase: 23 * * * * | SELECT public.cloud_blob_erase_invoke() | postgres | active | this database
  - cron job mcp-message-reads-prune: 41 3 * * * | SELECT public._mcp_prune_message_reads() | postgres | active | this database
- **479** guards what 20261229100000 checks inside its own transaction, the ledger, and that one transaction wrote both.
  The kit's own `postcheck-20261229100000.sql` returns true or false and does not raise, so it is not listed.
- **482** guards the ledger end and row count (+2) and that one transaction wrote each ledger row and that migration's function.
- **483** covers every migration through 20261229110000 except two groups: it holds nothing on the function of 20261229100000
  (479 does) and nothing on BACKLOG-4292.
- **No read of this card covers BACKLOG-4292's objects.** 477 requires their four ledger rows; their checks are the entries of
  the BACKLOG-4292 section above.
- Reported only: submissions in all and of the largest brokerage, the plan rows and switches of the team tools, the grants, locks.
  The operator compares `rows_grants`, `rows_result_md5` and `rows_arguments_md5` of 479 with those of 477: they must be equal.

### Stop conditions

| entry | stops on | then |
|---|---|---|
| 477 | 22P02 `PREREAD 4276S3 REFUSED: ...`; or any other error | nothing was applied; report the terms and values |
| 478, 480 | P0001 `MIGRATION <version> REFUSED, nothing changed: ...` or `POST-CHECK <version> FAILED: ...`; or any other SQLSTATE | rolled back, that migration is not applied; report |
| 478, 480 | 55P03 or 40P01 | rolled back; the arm is kept. Do not run `next`: report. One re-send only on the coordinator's go, after `state` and `resolve <entry> --read <state answer>` |
| 478, 480 | result unknown | the lost-answer procedure below |
| 478, 480 | **ok, but `elapsed_ms` in its result file is above 10000** | send nothing further, even on ok; delete `~/Library/Application Support/keepr-prod-apply/arm.json`; report the time. The migration is applied: no rollback without a go |
| 479 | 22P02 `POSTCHECK Q30 REFUSED: ...`; or any other error | 20261229110000 is not sent; ask the coordinator before any rollback |
| 479 | **ok, but `rows_grants`, `rows_result_md5` or `rows_arguments_md5` is not the value 477 answered** | send nothing further, even on ok; delete `~/Library/Application Support/keepr-prod-apply/arm.json`; report both answers. 20261229110000 is not sent |
| 481 | 22P02 `POSTCHECK 20261229110000 FAILED: ...`; or any other error | stop; ask the coordinator before any rollback |
| 482 | 22P02 `POSTREAD 4276S3 REFUSED: ...`; or any other error | stop; report the terms and values |
| 483 | 22P02 `POSTCHECK final-4276t6 FAILED: ...`; or any other error | stop; report; no rollback |
| 483 | **ok, but `report_only` holds more than the one line below** | report the lines; no rollback |

- The operator reads every answer before the next `next`. No red is reinterpreted during the sitting.
- On a red the sender deletes the arm itself (not on a first 55P03 or 40P01). On an ok it keeps it until the last
  entry is done: a stop on an ok answer is the operator's, by deleting `~/Library/Application Support/keepr-prod-apply/arm.json`.
- The one `report_only` line expected at 483 is the service_role grants of `submission_checklist_items`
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

- `supabase/tests/backlog-4276/rollback-20261229110000.sql` (md5 `988a3f5d4fec70c2e45336bc51df098f`), read first: `rollback-preread-4276s3-q27.sql`; stop point after 20261229110000: `supabase/tests/backlog-4276/DRAFT-ROLLBACK-LIST-20261229110000.txt`
- `supabase/tests/backlog-4276-q30/rollback-20261229100000.sql` (md5 `9ba4dd33acde1ad211427c056cfed063`), read first: `rollback-preread-4276s3-q30.sql`; stop point after 20261229100000: `supabase/tests/backlog-4276-q30/DRAFT-ROLLBACK-LIST-20261229100000.txt`

Each draft list keeps the entries up to that stop point, then sends each rollback after its read, then the pre-read again. It is
copied over `RELEASE-LIST.txt` on a branch, committed and armed from there; it is never armed as it is.

Both refuse, changing nothing, when the body is not this card's or any later version is in the ledger: once a version of the
next sitting is applied, that one goes first.

**These two go back before anything of BACKLOG-4292 or BACKLOG-4275 does.** The SQL does not protect that order downwards: a
rollback of those two items does not look at these versions. After one of BACKLOG-4275, 481 and 483 no longer describe the
database; after one of BACKLOG-4292 they do not notice.

### Rehearsal

`harness-4276s3-card-rehearsal.sql` is one rolled-back call for the hosted test database, never production. Its order, its
expected answer and what it cannot show are in its header; `gen_4276s3.py judge <saved answer>` reads the answer.

Result: sent once on 2026-12-25 at commit 2df0dfa70, file md5 `a6168fdc18a80de6053ec97f8bb22acc`, judged `rehearsal: OK`; 1,039.1 ms in
all, locks held at most 954.9 ms; 483's file ran at its own state for the first time and was ok (pm_comments row 2e02bf95,
accepted in row d2505b80). The file here is the one that was sent: the check refuses when it moves. 477's file was sent
alone just before and refused there on the four terms expected of a database that is past this card.
<!-- gen_4276s3 end -->

<!-- gen_4293s4 begin: generated by supabase/tests/backlog-4272-release/gen_4293s4.py; do not hand-edit -->
## Entries 484-503: BACKLOG-4293, 4295 and 4297, migrations 20261230100000, 20261230110000, 20261231100000, 20270101100000, 20270102100000

Sitting 4, on a new arm. Production starts at ledger 20261229110000, 384 rows, and ends at 20270102100000, 389 rows. `RELEASE-LIST.txt` through entry 503 has md5
`ceb72412671072befbca1eb8c2fc4373`.

| entry | kind | file | md5 | role |
|---|---|---|---|---|
| 484 | read | `supabase/tests/backlog-4272-release/preread-4293s4.sql` | `5bd1960bc76636fc1acf02678afbd12b` | pre-read: raises unless the database is in the state the five migrations need |
| 485 | read | `supabase/tests/backlog-4272-release/plan-before-4293s4.sql` | `8e50a3292b8d2d8763725703e61b41cc` | the two list queries under EXPLAIN ANALYZE, before: the baseline; raises when nothing could be measured |
| 486 | apply | `supabase/tests/backlog-4293/apply-20261230100000.sql` | `c7de1eb0cbcd8cda0cb35b932e1619de` | migration 20261230100000 unchanged and its ledger row (marker `pre4293g1`) |
| 487 | read | `supabase/tests/backlog-4272-release/check-g1-4293s4.sql` | `2988995f1913b2307a3ed2727e5f028b` | card check of 20261230100000, and the read before 20261230110000; raises |
| 488 | read | `supabase/tests/backlog-4263-prod/postcheck-20261230100000.sql` | `520ba94117c0e59093b435215a8472db` | cumulative post-check of 20261230100000; raises |
| 489 | apply | `supabase/tests/backlog-4293/apply-20261230110000.sql` | `efcf0f0d189c5ef865a27b9df2c5ed96` | migration 20261230110000 unchanged and its ledger row (marker `pre4293g2`) |
| 490 | read | `supabase/tests/backlog-4272-release/check-g2-4293s4.sql` | `2e3be7f51f6d4559d6017c02df55f672` | card check of 20261230110000; raises |
| 491 | read | `supabase/tests/backlog-4263-prod/postcheck-20261230110000.sql` | `328a50480ba5eb6001dac65a46fde1ac` | cumulative post-check of 20261230110000; raises |
| 492 | read | `supabase/tests/backlog-4272-release/plan-after-4293s4.sql` | `c25afdcccacfc7186c9cecc5b41633df` | the two list queries again; raises unless both sets are read once per statement |
| 493 | apply | `supabase/tests/backlog-4295/apply-20261231100000.sql` | `2c54ba6ae7dd37309e7a32bdb310cfc0` | migration 20261231100000 unchanged and its ledger row (marker `pre4295w1`) |
| 494 | read | `supabase/tests/backlog-4272-release/check-w1-4293s4.sql` | `dbd798842e90ced1ffd30c33dcaa9f9a` | card check of 20261231100000, and the read before 20270101100000; raises |
| 495 | read | `supabase/tests/backlog-4263-prod/postcheck-20261231100000.sql` | `4123dc47ec4c40d5445688467109eb61` | cumulative post-check of 20261231100000; raises |
| 496 | read | `supabase/tests/backlog-4263-prod/postcheck-final-4295w1.sql` | `b7bd455d295f977c04b737151ccf8ae1` | cumulative post-check, state through 20261231100000; raises |
| 497 | apply | `supabase/tests/backlog-4297/apply-20270101100000.sql` | `295543677512800a670d6b660c1e52eb` | migration 20270101100000 unchanged and its ledger row (marker `pre4297p1`) |
| 498 | read | `supabase/tests/backlog-4263-prod/postcheck-20270101100000.sql` | `15c1fb3c9966b3664cbb00826ed6cd98` | cumulative post-check of 20270101100000; raises |
| 499 | read | `supabase/tests/backlog-4263-prod/postcheck-final-4297p1.sql` | `b65d9afe83ffc0d86ec7964acf72fefc` | cumulative post-check, state through 20270101100000; raises |
| 500 | apply | `supabase/tests/backlog-4293-p2b/apply-20270102100000.sql` | `e7a9b3c029155c0c6cdcd04269c5112b` | migration 20270102100000 unchanged and its ledger row (marker `pre4293g3`) |
| 501 | read | `supabase/tests/backlog-4263-prod/postcheck-20270102100000.sql` | `e080e946610fb11186abf0694bcf9fbb` | cumulative post-check of 20270102100000; raises |
| 502 | read | `supabase/tests/backlog-4272-release/postread-4293s4.sql` | `d9716fdc081b3f4a35ab6fbd151fd949` | post-read: ledger, one transaction per migration, the last two kits' terms; raises |
| 503 | read | `supabase/tests/backlog-4263-prod/postcheck-final-4293p2b.sql` | `c0f8be9fed74b8769393ab2b60e8065e` | cumulative post-check, state through 20270102100000; raises |

### Preconditions

- **P1.** Every entry before 484 is done.
- **P2.** Armed from a pushed commit; the before-note states its SHA and the list md5.
- **P3.** Each apply file is the one sent on the hosted test database plus the marker at the end of line 1. Nothing else differs.
- **P4.** **NOT TO BE ARMED before the owner's answer on questions-board card q51** (tracker rows c824c396 and daa133c3 on BACKLOG-4297).
- **P5.** The pre-arm query (before-note) was read on production right before arming and shows nothing unexpected.
- **P6.** `20261230100000`, `20261230110000` and `20270102100000` are applied in one sitting.
- **P7.** No send in minutes 20 to 30 of the hour. The clock is read again before the `next` of each apply.

### Locks

| entry | locks on existing tables, until the apply commits | on the hosted test database |
|---|---|---|
| 486 | SHARE ROW EXCLUSIVE on `organizations`, `organization_members`: writes wait, reads do not | 1 s |
| 489 | ACCESS EXCLUSIVE on `transaction_submissions`, `submission_attempts`: reads and writes wait | 1 s |
| 493 | none | 1 s |
| 497 | SHARE ROW EXCLUSIVE on `organizations`, `auth.users`: writes wait, sign-in included | 2 s |
| 500 | none | 1 s |

`lock_timeout` is 3 s for each lock. **Expected on production: 1 to 3 s each.** The rollback of 20270101100000 takes more: ACCESS EXCLUSIVE on
`organizations` and `auth.users`.

### What each read guards

- **484**: the ledger; 11 earlier versions by name, 20261229100000 and 20261229110000 among them; every pre-check term of the five migrations that
  can be asked before the first apply; EXECUTE of the five functions 20261230110000 replaces, for service_role and PUBLIC too; the old
  policy texts below; the settings that 503 pins, with that file's values.
- **487, 490, 494, 502**: the terms of the kits' own post-checks, which return a row and do not raise, so the kit files are not listed.
  487 adds column defaults and table comments, and that no group exists. 490 adds the three policies 20261230110000 does not touch.
  494 holds the ten functions the web wrappers use; five of them are in no cumulative file.
- **484, 487, 494** refuse when another session has held a lock on a table of the next apply for more than 10 seconds, and also when this session cannot
  see the transaction age of every other session.
- **485, 492**: the submissions list at real size, see below.
- **No read of this card covers the objects of the BACKLOG-4292 migrations** beyond their ledger rows.
- Reported only: grants of the two submission tables, group rows, brokerages with AI app connections off, plan rows. The operator compares
  `grants_transaction_submissions` and `grants_submission_attempts` of 490 with those of 484: they must be equal.

### Policy texts

md5 of the text the server prints, `public.` removed and white space collapsed, as the cumulative files do. Before 489:

| policy | md5 |
|---|---|
| `submission_attempts_select` using | `2f0b10c703a1c844dbcc4062e01a4f17` |
| `transaction_submissions_select_public` using | `eb31142ae1935bb013b94c5a837812a8` |
| `transaction_submissions_update_public` using | `db170996678a2de1f4858415c519823e` |
| `transaction_submissions_update_public` check | `f015fa129425ea5a57af5292f4b7fd78` |
| `agents_can_create_submissions` check | `ed84dac7ffe5c86b5d697c2245c1aa9e` |
| `agents_can_delete_stale_uploads` using | `23be31dbef8682ffbb902f91d2a9dbcd` |
| `service_role_full_access_submissions` using | `ea849457c1a771a3ea5e4fe3c0210590` |

Trap: tracker row f72b10d7 gives 4ff376e6 and fbf8c788 for `transaction_submissions_update_public`. Those are of the text with its line breaks.
Compared with the text used here they differ although the policy is the same.

After 486 (the first two) and 489:

| policy | md5 |
|---|---|
| `organization_groups_select` using | `b679c045bd0aaccbe58f1f3bf66f3d31` |
| `organization_group_members_select` using | `57f4947068edaf9b1d6d7ab1075ca273` |
| `submission_attempts_select` using | `1210bb4a623113db2ca4c22d269b0b16` |
| `transaction_submissions_select_public` using | `bb8996a21717fccc45413d5fad8895dc` |
| `transaction_submissions_update_public` using | `cb01c5d3ced95b6b7e715b3d0049f3af` |
| `transaction_submissions_update_public` check | `98088610992b3dd855c2bf593b3e2484` |

**PostgreSQL versions.** The hosted test database, where these were measured and the card was rehearsed, is 17.11; production is 17.6. Same
major version. The md5s above depend on how the server prints a policy back. So do, with much shorter texts, the column defaults and index
expressions of the card checks and post-checks, and the plan wording (`hashed SubPlan`) that 492 reads.

### The submissions list at real size

485 and 492 run the two queries of the portal's list as one broker and one admin of the brokerage with the most submissions, five
times each, and give the fastest. They print no person and no brokerage. 492 refuses by itself unless both sets of the policy are read by a
hashed subplan, once per statement. It cannot see the answer of 485. **The operator compares:** for each `viewer` and `query`,
`execution_ms` of 492 may be at most that of 485 plus 25. The baseline is in the sender's log folder, in the `.result` file of 485
(`~/Library/Logs/keepr-prod-apply/release-4272/485.<attempt>.result`). More than that is a stop, although the entry is `ok`: send nothing further, delete the arm file, report.
`measured` false for one role means nobody of that role can be used: the after-line says "not measured" for it, and the sitting goes on. Both reads
refuse only when neither role can be measured. No group exists on that day, so a group reviewer is not measured: repeat both reads when
the first real group exists.

### Stop conditions

| entry | stops on | then |
|---|---|---|
| 484 | 22P02 `PREREAD 4293S4 REFUSED: ...`; or any other error | nothing was applied; report the terms and values |
| 485 | P0001 `PLAN BEFORE 4293S4 ...`; or any other error | nothing was applied; report |
| 486, 489, 493, 497, 500 | P0001 `MIGRATION <version> REFUSED, nothing changed: ...` or `POST-CHECK <version> FAILED: ...`; or any other SQLSTATE | rolled back, that migration is not applied; report |
| 486, 489, 493, 497, 500 | 55P03 or 40P01 | rolled back; the arm is kept. Do not run `next`: report. One re-send only on the coordinator's go, after `state` and `resolve <entry> --read <state answer>` |
| 486, 489, 493, 497, 500 | result unknown | the lost-answer procedure below |
| 486, 489, 493, 497, 500 | ok, but `elapsed_ms` above 10000 in `~/Library/Logs/keepr-prod-apply/release-4272/<entry>.<attempt>.result` | stop even on ok: send nothing further and delete the arm file `~/Library/Application Support/keepr-prod-apply/arm.json`; report the time. The migration is applied; no rollback without a go |
| 487, 490, 494 | 22P02 `CHECK G1`, `CHECK G2` or `CHECK W1 REFUSED: ...`; or any other error | stop: the next apply is not sent. Its own apply is in place: the rule below |
| 492 | P0001 `PLAN AFTER 4293S4 ...`; any other error; or more than the baseline plus 25 ms | stop; 489 is in place: the rule below; report both answers |
| 488, 491, 495, 498, 501 | 22P02 `POSTCHECK <version> FAILED: ...`; or any other error | stop; ask before any rollback |
| 496, 499, 503 | 22P02 `POSTCHECK final-... FAILED: ...`; or any other error | stop; report; no rollback |
| 502 | 22P02 `POSTREAD 4293S4 REFUSED: ...`; or any other error | stop; report the terms and values |

- The operator reads every answer, and the `elapsed_ms` of every apply, before the next `next`. No red is reinterpreted during the sitting.
- A non-empty `report_only` at 496, 499 and 503 comes back as `ok`. One line is expected at each of the three: the service_role grants of
  `submission_checklist_items` (`../backlog-4263-prod/README.md`, F-12b). Any other line: report it before the next `next`.
- Older copies of `postcheck-final-4295w1.sql` and `postcheck-final-4297p1.sql` (md5 c27f52a4, 48046c93, 120ba953, 80c48dd9) are not used.

### A red read after its apply has committed

Rule of tracker row 81c5bbed. Two cases are named, because the apply before them is already in place:

- **(a)** 487 or 490 refuses on a policy text, because PostgreSQL 17.6 prints it differently from 17.11. The refusal holds the whole text.
- **(b)** 492 refuses, or its figures are above the limit, after 20261230110000 has committed. The refusal holds the figures.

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
and no brokerage named; done once after 503 and **again right before the groups screens ship**.

Each: method POST, path `/rest/v1/rpc/group_review_scope_for` on the production project's API host, headers `apikey`, `Authorization` (Bearer, the
same key) and `Content-Type` (application/json).

| # | key | body | expected |
|---|---|---|---|
| 1 | service role | `{"p_viewer": "00000000-0000-0000-0000-000000000000", "p_org": "00000000-0000-0000-0000-000000000000"}` | HTTP 200, `{"ok": false, "reason": "not_a_member"}` |
| 2 | service role | `{"p_viewers": "00000000-0000-0000-0000-000000000000", "p_org": "00000000-0000-0000-0000-000000000000"}` | HTTP 404, code PGRST202: the check can see a missing function |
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

- `supabase/tests/backlog-4293-p2b/rollback-20270102100000.sql` (md5 `c2e9f7af48671ed46291193c96e33531`), read first: `rollback-preread-4293s4-g3.sql`, read after: `postcheck-final-4297p1.sql`; stop point after 20270102100000: `supabase/tests/backlog-4293-p2b/DRAFT-ROLLBACK-LIST-20270102100000.txt`
- `supabase/tests/backlog-4297/rollback-20270101100000.sql` (md5 `f109d1db0e41138a81f1f1ee95b7073c`), read first: `rollback-preread-4293s4-p1.sql`, read after: `postcheck-final-4295w1.sql`; stop point after 20270101100000: `supabase/tests/backlog-4297/DRAFT-ROLLBACK-LIST-20270101100000.txt`
- `supabase/tests/backlog-4295/rollback-20261231100000.sql` (md5 `7ac6072ed5b56a5cd7d50d4beb4ed0f4`), read first: `rollback-preread-4293s4-w1.sql`, read after: `postcheck-20261230110000.sql`; stop point after 20261231100000: `supabase/tests/backlog-4295/DRAFT-ROLLBACK-LIST-20261231100000.txt`
- `supabase/tests/backlog-4293/rollback-20261230110000.sql` (md5 `95716a466204c77c9472b7a42102606b`), read first: `rollback-preread-4293s4-g2.sql`, read after: `postcheck-20261230100000.sql`; stop point after 20261230110000: `supabase/tests/backlog-4293/DRAFT-ROLLBACK-LIST-20261230110000.txt`
- `supabase/tests/backlog-4293/rollback-20261230100000.sql` (md5 `c5b4b850c666930beaf8458a179a26c6`), read first: `rollback-preread-4293s4-g1.sql`, read after: `preread-4293s4.sql`; stop point after 20261230100000: `supabase/tests/backlog-4293/DRAFT-ROLLBACK-LIST-20261230100000.txt`

Each draft list keeps the entries up to that stop point, then sends for each version the read before, the rollback and the read
after it. It is copied over `RELEASE-LIST.txt` on a branch, committed and armed from there; it is never armed as it is. If only 20270102100000 goes
back, the list ends with `postcheck-final-4297p1.sql`: stop there.

- **20270102100000 and 20261230110000 must not go back while a brokerage has a live group, and 20261230100000 not while any group row exists** (it drops the rows, and there is no
  copy). The rollback files do not look at groups; the reads before them do and refuse. A group made between the read and the rollback is not seen.
- **20270101100000** refuses by itself while a brokerage has AI app connections off, unless the exact number is acknowledged. The owner decides that. Then
  `ACK_OFF` in `gen_4293s4.py` is set to the number, the files are written again, and `rollback-ack-20270101100000.sql` takes the place of the rollback in
  the list. That moves the rehearsal calls too, so `check` refuses until their pins are moved with them, on the coordinator's word. It leaves two owner-only tables behind with the rows it removed.
- **20261231100000** goes back before 20261221100000 of BACKLOG-4275 can: that rollback refuses while the web functions exist.
- Every rollback but that of 20270101100000 refuses while any later version is in the ledger.
- After a rollback `RELEASE-LIST.txt` itself is not used to go forward again: its entries stay recorded as ok.

### Rehearsal

`harness-4293s4-card-rehearsal.sql` is one rolled-back call for the hosted test database, never production; `-a.sql` and `-b.sql` are the same in two calls (a:
the card, its finals and rollbacks; b: the mutations). Order, expected answer and what it cannot show are in the header;
`gen_4293s4.py judge <saved answer> [one|a|b]` reads the answer.

Result: sent on 2026-12-25 at commit d025372e5 as the two calls, each once, each judged `rehearsal: OK`, the database unchanged after each
(tracker row 0efcb487, accepted in row 81c5bbed). The one-call file was not sent. `gen_4293s4.py check` refuses when one of the three moves.

| call | md5 | in the database | locks held at most |
|---|---|---|---|
| a | `2b4f7c103579a9039d424713aff69893` | 1,795.0 ms | 1,561.3 ms |
| b | `bf2eae95da3d9cb26f61e2ac1a74fb3f` | 1,254.1 ms | 1,170.0 ms |

The plan reads ran for the admin only: that database has no broker they can use. They have not run for a broker on any database.
<!-- gen_4293s4 end -->

<!-- gen_4297s5 begin: generated by supabase/tests/backlog-4272-release/gen_4297s5.py; do not hand-edit -->
## Entries 504-537: BACKLOG-4275, 4297, 4294 and 4305, migrations 20270103100000, 20270105100000, 20270106100000, 20270108100000, 20270109100000, 20270110100000

On one day, each on a new arm: **the seven reads**, 504 to 510; **5A**, 511 to 523 (13 sends); **5B**, 524 to 537 (14 sends). Production starts at ledger 20270102100000, 389 rows,
stands at 20270106100000, 392 rows, between them, and ends at 20270110100000, 395 rows. `RELEASE-LIST.txt` through entry 537 has md5
`f90a5a516f234d84152e596c0fab1c7c`.

| entry | sitting | kind | file | md5 | bytes | role |
|---|---|---|---|---|---|---|
| 504 | reads | read | `supabase/tests/backlog-4272-release/survey-preread-4297s5.sql` | `a3d6d34dd38e19ecf15c7055a984ff16` | 34691 | the read preread, answering its red terms in a row: judged against expected-reads-4297s5.txt |
| 505 | reads | read | `supabase/tests/backlog-4272-release/survey-check-c03-4297s5.sql` | `cd251d5dbeba557840b617c0d61a7cb6` | 28974 | the read check-c03, answering its red terms in a row: judged against expected-reads-4297s5.txt |
| 506 | reads | read | `supabase/tests/backlog-4272-release/survey-check-c05-4297s5.sql` | `dc5e1e7154182a601ee3f6b819f458e5` | 19803 | the read check-c05, answering its red terms in a row: judged against expected-reads-4297s5.txt |
| 507 | reads | read | `supabase/tests/backlog-4272-release/survey-check-c06-4297s5.sql` | `984987ed0ea61a77fdbf3160ff3de9d3` | 19348 | the read check-c06, answering its red terms in a row: judged against expected-reads-4297s5.txt |
| 508 | reads | read | `supabase/tests/backlog-4272-release/survey-check-c08-4297s5.sql` | `b02c207f1f0f23bd44ae9d72555ffb47` | 17775 | the read check-c08, answering its red terms in a row: judged against expected-reads-4297s5.txt |
| 509 | reads | read | `supabase/tests/backlog-4272-release/survey-check-c09-4297s5.sql` | `b18859cee21a19c25516951acdffd587` | 23815 | the read check-c09, answering its red terms in a row: judged against expected-reads-4297s5.txt |
| 510 | reads | read | `supabase/tests/backlog-4272-release/survey-postread-4297s5.sql` | `1b64b6b834a4771fee67cd6dfe13ac85` | 41936 | the read postread, answering its red terms in a row: judged against expected-reads-4297s5.txt |
| 511 | 5A | read | `supabase/tests/backlog-4272-release/preread-4297s5.sql` | `e6e8e18894523dba0bd722b2d049d635` | 34945 | pre-read: raises unless the database is in the state the six migrations need and every condition of the card holds |
| 512 | 5A | apply | `supabase/tests/backlog-4275-trim/apply-20270103100000.sql` | `6c884338b6ff697cde389d58d61dc7cd` | 53101 | migration 20270103100000 unchanged and its ledger row (marker `pre4275trim`) |
| 513 | 5A | read | `supabase/tests/backlog-4272-release/check-c03-4297s5.sql` | `51a946ff3d6b7b2fc02018d60fc72979` | 29188 | card check of 20270103100000, and the pre-check of 20270105100000; raises |
| 514 | 5A | read | `supabase/tests/backlog-4263-prod/postcheck-20270103100000.sql` | `21acd124ce611da67a6b53b1a5c8c096` | 25853 | cumulative post-check of 20270103100000; raises |
| 515 | 5A | read | `supabase/tests/backlog-4263-prod/postcheck-final-4275trim.sql` | `c74a4a8def212ed493885ef489acabd8` | 283146 | cumulative post-check, state through 20270103100000; raises |
| 516 | 5A | apply | `supabase/tests/backlog-4297-p2/apply-20270105100000.sql` | `5818845d986597511868c16136e0cc77` | 43061 | migration 20270105100000 unchanged and its ledger row (marker `pre4297p2`) |
| 517 | 5A | read | `supabase/tests/backlog-4272-release/check-c05-4297s5.sql` | `2f33eb7a7df1ba8665ef05d60e7ea432` | 20017 | card check of 20270105100000, and the pre-check of 20270106100000; raises |
| 518 | 5A | read | `supabase/tests/backlog-4263-prod/postcheck-20270105100000.sql` | `127690578a5affc9733390209dab8615` | 28373 | cumulative post-check of 20270105100000; raises |
| 519 | 5A | read | `supabase/tests/backlog-4263-prod/postcheck-final-4297p2.sql` | `2720f4b7547fcc6430562a3b34fa5c3f` | 285317 | cumulative post-check, state through 20270105100000; raises |
| 520 | 5A | apply | `supabase/tests/backlog-4294/apply-20270106100000.sql` | `ffa7dab09e336c5e7ef0c5866b4ce4f3` | 60027 | migration 20270106100000 unchanged and its ledger row (marker `pre4294p1`) |
| 521 | 5A | read | `supabase/tests/backlog-4272-release/check-c06-4297s5.sql` | `7d60d5f79d229044eb4b365ffe97ad33` | 19562 | card check of 20270106100000, and the pre-check of 20270108100000; raises |
| 522 | 5A | read | `supabase/tests/backlog-4263-prod/postcheck-20270106100000.sql` | `b957d9bf45198b896880b7b2826d9e47` | 29669 | cumulative post-check of 20270106100000; raises |
| 523 | 5A | read | `supabase/tests/backlog-4263-prod/postcheck-final-4294p1.sql` | `fe5f076ba57edcb955c6f5689d111fa0` | 290390 | cumulative post-check, state through 20270106100000; raises |
| 524 | 5B | read | `supabase/tests/backlog-4272-release/check-c06-4297s5.sql` | `7d60d5f79d229044eb4b365ffe97ad33` | 19562 | opening read of sitting 5B: the file of the last check of 20270106100000 again; raises |
| 525 | 5B | apply | `supabase/tests/backlog-4294-p2/apply-20270108100000.sql` | `97ad68e5693c5f87316e1a1893f6ed60` | 30393 | migration 20270108100000 unchanged and its ledger row (marker `pre4294p2`) |
| 526 | 5B | read | `supabase/tests/backlog-4272-release/check-c08-4297s5.sql` | `77e92713e1af15c479e37105cad0f861` | 17989 | card check of 20270108100000, and the pre-check of 20270109100000; raises |
| 527 | 5B | read | `supabase/tests/backlog-4263-prod/postcheck-20270108100000.sql` | `f93e4d1e5880f5b401fd91fe1b53039a` | 25009 | cumulative post-check of 20270108100000; raises |
| 528 | 5B | read | `supabase/tests/backlog-4263-prod/postcheck-final-4294p2.sql` | `0f48335510d6f847b3398124ae184411` | 291097 | cumulative post-check, state through 20270108100000; raises |
| 529 | 5B | apply | `supabase/tests/backlog-4297-notices/apply-20270109100000.sql` | `e9f79c88214ac7eb96ec54c4776c7c32` | 33621 | migration 20270109100000 unchanged and its ledger row (marker `pre4297n`) |
| 530 | 5B | read | `supabase/tests/backlog-4272-release/check-c09-4297s5.sql` | `8b44ce70fe0a4a7d1d73ee8bb8108fb8` | 24029 | card check of 20270109100000, and the pre-check of 20270110100000; raises |
| 531 | 5B | read | `supabase/tests/backlog-4263-prod/postcheck-20270109100000.sql` | `9f313b6e4e98e42bbf98ca7783b6d938` | 31501 | cumulative post-check of 20270109100000; raises |
| 532 | 5B | read | `supabase/tests/backlog-4263-prod/postcheck-final-4297n.sql` | `f37d79a98821d02be4a845d11754bfc3` | 299757 | cumulative post-check, state through 20270109100000; raises |
| 533 | 5B | apply | `supabase/tests/backlog-4305/apply-20270110100000.sql` | `656c04662d69d8d310cdd69134f85708` | 50690 | migration 20270110100000 unchanged and its ledger row (marker `pre4305`) |
| 534 | 5B | read | `supabase/tests/backlog-4305/postcheck-20270110100000.sql` | `4d14bcc5f9dbff3515a2651d2ad91dcf` | 16554 | the kit's own post-check of 20270110100000; raises |
| 535 | 5B | read | `supabase/tests/backlog-4263-prod/postcheck-20270110100000.sql` | `6328b2974eef1280901929d039d35f05` | 36809 | cumulative post-check of 20270110100000; raises |
| 536 | 5B | read | `supabase/tests/backlog-4272-release/postread-4297s5.sql` | `afebba600efa5592e7f152f8f63b8844` | 42145 | post-read: ledger, the thirteen replaced functions, their access lists, the conditions; raises |
| 537 | 5B | read | `supabase/tests/backlog-4263-prod/postcheck-final-4305.sql` | `7bfcb4de2f9a3b24d1a07ce24c1039b5` | 312096 | cumulative post-check, state through 20270110100000; raises |

The order is fixed: each migration refuses once its own or a later version is in the ledger, so one that is skipped can only come back
renumbered. 20270103100000 must be in before 20270105100000, although 20270105100000 does not ask for it: the reads do.

### Which final belongs to which apply

A final describes the state through one version. It is read right after that version's apply and at no other time: the finals before
`postcheck-final-4297n.sql` pin that `org_ai_connection_settings_audit` has no trigger and are red once 20270109100000 is in.

| after apply | version | entry | final |
|---|---|---|---|
| 512 | 20270103100000 | 515 | `postcheck-final-4275trim.sql` |
| 516 | 20270105100000 | 519 | `postcheck-final-4297p2.sql` |
| 520 | 20270106100000 | 523 | `postcheck-final-4294p1.sql` |
| 525 | 20270108100000 | 528 | `postcheck-final-4294p2.sql` |
| 529 | 20270109100000 | 532 | `postcheck-final-4297n.sql` |
| 533 | 20270110100000 | 537 | `postcheck-final-4305.sql` |

### Preconditions

- **P1.** Every entry before the first one of the arm is done: 504 for the seven reads, 511 for 5A, 524 for 5B. Each arm needs the owner's go and a
  slot of the coordinator.
- **P2.** Armed from a pushed commit; the before-note states its SHA and the list md5.
- **P3.** Each apply is the file applied on the hosted test database, plus the marker at the end of line 1 for 20270103100000, 20270106100000 and
  20270108100000. `embed_check_4297s5.py` proves it byte for byte against the commit each was sent from. 533 holds the line
  `SET LOCAL statement_timeout = '10s';` in the kit's own file, so it ran on the hosted test database first.
- **P4.** 20270110100000 is applied on the hosted test database, and both forms of its two-session run are done there.
- **P5.** The two sittings and the main merge are on the same day, the sittings first. If 5B cannot run that day, production stays at 20270106100000, the main
  merge waits, and 5B needs a new slot. It then opens with 524, the last check of 5A again.
- **P6.** From 511 until the read-back after the main merge nobody saves plan features and nobody creates a plan on production, and nobody gives the plan key
  `ai_connections_switch` to a plan or an organization.
- **P7.** No send in minutes 20 to 30 of the hour (the erase job runs at 23) and none from 04:05 to 04:25 UTC (from 520 on a job runs at 04:13).
  The clock is read again before the `next` of each apply.
- **P8.** `mcp_call_log` holds at most 1010 rows, ten times the 101 of the hosted test database. 511 and the checks up to 533 refuse above it: then a
  measurement on the test database comes first.
- **P9.** The version of the deployed `cloud-blob-erase` function is read from the project's function list and written into the before-note. It is not in the
  database. Version: ______ , read at: ______ .
- **P10.** The seven reads were answered as expected by the hosted test database (state `test-10`), any difference explained; and by production, as entries 504 to
  510, on the day of 5A and before it.

- **P11.** Nobody switches the erase job to live from 512 on until the read-backs of this release are done, the one after the main merge included. The reads do not
  prevent it: they look at the runs on record, so they only notice a live run afterwards.

### Conditions every read holds

| condition | where | when it does not hold |
|---|---|---|
| no run of the erase job on record is anything but a practice run | every read of this card | stop |
| the newest run is a practice run of the last 3 hours | every read | stop. The setting itself is not in the database: these two lines are the evidence |
| enabled plan rows of `ai_connections_switch`: 0 | every read | stop |
| organization overrides naming it: 0 | every read | stop |
| brokerages with AI app connections off: 0 | every read | stop |
| no plan row of the key, enabled or not; no plan created and no plan feature saved since 516 | from 517 on, so 524 asks it between the sittings | stop |
| the deal history switch is off and its table is empty | from 521 on | stop |
| the thirteen replaced functions have the new bodies, and their access lists name the same roles as before | 536 | stop |

A plan that is created gets a row of the key that is not enabled. That is no grant, but it breaks P6, and the rollback of 20270105100000 then refuses.
`plan_changes_last_24_hours` counts plans created and plan features saved in the admin log, before 516 too.

### The seven reads before 5A: entries 504 to 510

They show that every read of this card runs on production without an error before anything there changes. Read-only, no COMMIT; the generator refuses a file
that has one. `survey-*.sql` hold the seven reads of this card word for word, with another last statement: they answer the red terms in a row instead of raising. Their first
statement makes the transaction read-only, and the answer names the database. `expected-reads-4297s5.txt` lists the red terms of each by name, on the
hosted test database and on production before 5A.

**Pass rule** (tracker row c405d1ba). Every answer names production (`not the hosted test database`); the pre-read has 0 red; each of the other six is red in EXACTLY its
expected terms, no more and no fewer. The sender records each as `ok` whatever is red, so nothing stops by itself: after each send the operator runs
`gen_4297s5.py judge-survey production <read> <the .answer file>`, and reads the answer too. An error, a difference or a missing answer: **5A does not start**, and the
coordinator is told. The six are sent again inside 5A and 5B, raising, each at its own point.

```
python3 -I supabase/tests/backlog-4272-release/gen_4297s5.py judge-survey production preread ~/Library/Logs/keepr-prod-apply/release-4272/504.1.answer
python3 -I supabase/tests/backlog-4272-release/gen_4297s5.py judge-survey production check-c03 ~/Library/Logs/keepr-prod-apply/release-4272/505.1.answer
python3 -I supabase/tests/backlog-4272-release/gen_4297s5.py judge-survey production check-c05 ~/Library/Logs/keepr-prod-apply/release-4272/506.1.answer
python3 -I supabase/tests/backlog-4272-release/gen_4297s5.py judge-survey production check-c06 ~/Library/Logs/keepr-prod-apply/release-4272/507.1.answer
python3 -I supabase/tests/backlog-4272-release/gen_4297s5.py judge-survey production check-c08 ~/Library/Logs/keepr-prod-apply/release-4272/508.1.answer
python3 -I supabase/tests/backlog-4272-release/gen_4297s5.py judge-survey production check-c09 ~/Library/Logs/keepr-prod-apply/release-4272/509.1.answer
python3 -I supabase/tests/backlog-4272-release/gen_4297s5.py judge-survey production postread ~/Library/Logs/keepr-prod-apply/release-4272/510.1.answer
```

| read | md5 | terms | red, test database (0109 in) | red, test database (0110 in) | red, production before 5A |
|---|---|---|---|---|---|
| `survey-preread-4297s5.sql` | `a3d6d34dd38e19ecf15c7055a984ff16` | 96 | 28 | 33 | 0 |
| `survey-check-c03-4297s5.sql` | `cd251d5dbeba557840b617c0d61a7cb6` | 78 | 12 | 11 | 43 |
| `survey-check-c05-4297s5.sql` | `dc5e1e7154182a601ee3f6b819f458e5` | 51 | 9 | 9 | 15 |
| `survey-check-c06-4297s5.sql` | `984987ed0ea61a77fdbf3160ff3de9d3` | 65 | 7 | 7 | 35 |
| `survey-check-c08-4297s5.sql` | `b02c207f1f0f23bd44ae9d72555ffb47` | 55 | 7 | 7 | 12 |
| `survey-check-c09-4297s5.sql` | `b18859cee21a19c25516951acdffd587` | 59 | 2 | 7 | 29 |
| `survey-postread-4297s5.sql` | `1b64b6b834a4771fee67cd6dfe13ac85` | 97 | 5 | 2 | 25 |

On the hosted test database one term is red in every read for a reason of its own: the override of the plan key that the owner's test left on one brokerage.

**On the hosted test database first**, one read-only sitting of the same seven files on its own note, once 20270110100000 is applied there. Each answer is judged with
`gen_4297s5.py judge-survey test-10 <read> <answer>`. A difference: stop and explain; this card does not go to production until it is explained.
Read there on 2026-12-26 (tracker row cfc84efd): the first six were red in exactly their expected terms. `survey-postread-4297s5.sql` was not: seven of its
EXECUTE terms asked for the effective right, which counts memberships. They now read the function's own access list, as the finals do, and that file is read there again.

### Locks

`lock_timeout` is 3 s for each lock. An apply that does not get a lock changes nothing.

| entry | locks until the apply commits | who waits |
|---|---|---|
| 512 | ACCESS EXCLUSIVE on `cloud_message_files`, `cloud_autosave_settings` | every Keepr Cloud call of a desktop, every AI app call that checks the person's settings |
| 516 | SHARE on `org_ai_connection_settings` | a change of the switch; the deletion of a brokerage |
| 520 | ACCESS EXCLUSIVE on `cloud_release_switches`, `cloud_deals`, `cloud_deal_parties` | every Keepr Cloud save, My deals, every AI app call that reads deals |
| 525 | no table | nobody |
| 529 | SHARE ROW EXCLUSIVE on `org_ai_connection_settings_audit` | a change of the switch |
| 533 | SHARE ROW EXCLUSIVE on `organizations`, then ACCESS EXCLUSIVE on `mcp_call_log` while its rows are read once | a change of a brokerage; every AI app call |

The first five took 1 to 2 s each on the hosted test database. 533, measured there on 2026-12-26 at 14:32:06 UTC: one call, HTTP 200, 0.8 s of wall time, with
101 rows in `mcp_call_log`, no wait for a lock (tracker row c20e9d54). A desktop call gives up after 30 s.

### Stop conditions

| entry | stops on | then |
|---|---|---|
| 511 | 22P02 `PREREAD 4297S5 REFUSED: ...`; or any other error | nothing was applied; report the terms and values |
| 512, 516, 520, 525, 529, 533 | P0001 `MIGRATION <version> REFUSED, nothing changed: ...` or `POST-CHECK <version> FAILED: ...`; or any other SQLSTATE | rolled back, that migration is not applied; report |
| 512, 516, 520, 525, 529, 533 | 55P03 or 40P01 | rolled back; the arm is kept. Do not run `next`: report. One re-send only on the coordinator's go, after `state` and `resolve <entry> --read <state answer>` |
| 533 | 57014: a statement ran into its 10 s | rolled back; nothing more is sent; tell the coordinator, with the number of rows. The limit is for each statement, not for the whole apply |
| 512, 516, 520, 525, 529, 533 | result unknown | the lost-answer procedure below |
| 512, 516, 520, 525, 529, 533 | ok, but `elapsed_ms` above 10000 in the `.result` file | stop even on ok: send nothing further and delete the arm file; report the time. The migration is applied; no rollback without a go |
| 513, 517, 521, 526, 530, 534, 536 | 22P02 `CHECK ...`, `POSTCHECK ...` or `POSTREAD 4297S5 REFUSED: ...`; or any other error | stop: the next apply is not sent. Its own apply is in place: ask before any rollback |
| 514, 518, 522, 527, 531, 535 | 22P02 `POSTCHECK <version> FAILED: ...`; or any other error | stop; ask before any rollback |
| 515, 519, 523, 528, 532, 537 | 22P02 `POSTCHECK final-... FAILED: ...`; or any other error | stop; report; no rollback |

- The operator reads every answer, and the `elapsed_ms` of every apply, before the next `next`. No red is reinterpreted during a sitting.
- The sender has one way past a red read, its command `accept`. It is not used on this card without the coordinator's go.
- A check whose ONLY red term is an old transaction or a lock says nothing about the migration: stop, report; on the coordinator's word the
  same read is sent again under a new arm.
- `report_only` of a final comes back as `ok`. One line is expected at each: the service_role grants of `submission_checklist_items`
  (`../backlog-4263-prod/README.md`, F-12b). **Any other line is a stop**, one about `org_ai_disconnect_notices_who` at 537 included. 536 reads that text too and refuses.
- The sender deletes the arm after any result but `ok`. After 510 the arm of the seven reads is deleted by hand, after 523 that of 5A.
- The per-version post-check of 20270109100000 on this card is md5 `9f313b6e4e98e42bbf98ca7783b6d938`, the only one that can pass; an older copy is not used.

### After the last entry

`readback-4297s5.sql`, read-only, outside the sender: once after 537, once right before the main merge, once after it. `ok` true, `bad` empty, `plan_rows_enabled` 0. `plan_changes`
counts plans created and plan features saved since 516.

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

- `supabase/tests/backlog-4305/rollback-20270110100000.sql` (md5 `faae12558084be632ae7de16c85b291b`), read first: `rollback-preread-4297s5-c10.sql`, read after: `postcheck-final-4297n.sql`; stop point after 20270110100000: `supabase/tests/backlog-4305/DRAFT-ROLLBACK-LIST-20270110100000.txt`
- `supabase/tests/backlog-4297-notices/rollback-20270109100000.sql` (md5 `f50698d532a8f5246259514d2f932f69`), read first: `rollback-preread-4297s5-c09.sql`, read after: `postcheck-final-4294p2.sql`; stop point after 20270109100000: `supabase/tests/backlog-4297-notices/DRAFT-ROLLBACK-LIST-20270109100000.txt`
- `supabase/tests/backlog-4294-p2/rollback-20270108100000.sql` (md5 `1845d5901c5fb57895aa6ce942f6a81d`), read first: `rollback-preread-4297s5-c08.sql`, read after: `postcheck-final-4294p1.sql`; stop point after 20270108100000: `supabase/tests/backlog-4294-p2/DRAFT-ROLLBACK-LIST-20270108100000.txt`
- `supabase/tests/backlog-4294/rollback-20270106100000.sql` (md5 `7e37ff7264162c8e10b93a67eb9f7239`), sent as `rollback-guarded-20270106100000.sql`, read after: `postcheck-final-4297p2.sql`; stop point after 20270106100000: `supabase/tests/backlog-4294/DRAFT-ROLLBACK-LIST-20270106100000.txt`
- `supabase/tests/backlog-4297-p2/rollback-20270105100000.sql` (md5 `1204bddf85dea06766f341002e93829d`), read first: `rollback-preread-4297s5-c05.sql`, read after: `postcheck-final-4275trim.sql`; stop point after 20270105100000: `supabase/tests/backlog-4297-p2/DRAFT-ROLLBACK-LIST-20270105100000.txt`
- `supabase/tests/backlog-4275-trim/rollback-20270103100000.sql` (md5 `c04eea19cf9fc78942b5a47c36bc48fe`), sent as `rollback-guarded-20270103100000.sql`, read after: `preread-4297s5.sql`; stop point after 20270103100000: `supabase/tests/backlog-4275-trim/DRAFT-ROLLBACK-LIST-20270103100000.txt`

| version | its rollback can be used |
|---|---|
| 20270110100000 | until the action is used once. After that it refuses; the action is stopped with `REVOKE EXECUTE ON FUNCTION public.disconnect_org_ai_apps(uuid) FROM authenticated` |
| 20270109100000 | while no notice waits to be sent, or with their exact number acknowledged; not before 20270110100000 is gone |
| 20270108100000 | while no live run of the erase job is on record and no later version is in the ledger. Messages of an earlier computer are hidden again |
| 20270106100000 | while its switch is off and the table is empty. The file itself does not refuse for 20270108100000, 20270109100000 or 20270110100000: it is only sent as `rollback-guarded-20270106100000.sql`, one call that reads, refuses or rolls back |
| 20270105100000 | while no plan row, enabled or not, and no override names the plan key, and no brokerage is off. The read before it finds such a row: stop, ask the coordinator |
| 20270103100000 | while the erase job only practises. The file itself does not refuse for later versions: it is only sent as `rollback-guarded-20270103100000.sql`, one call. Before any rollback of 20261221115000, 20261221110000 or 20261221100000 |

After a rollback `RELEASE-LIST.txt` itself is not used to go forward again: its entries stay recorded as ok.
<!-- gen_4297s5 end -->

<!-- gen_4306s6 begin: generated by supabase/tests/backlog-4272-release/gen_4306s6.py; do not hand-edit -->
## Entries 538-543: BACKLOG-4306, migration 20270111100000

One sitting on a new arm. `RELEASE-LIST.txt` through entry 543 has md5 `74d62f71bbbd90a608a26c2a80ee3f0b`.

| entry | kind | file | md5 | bytes | role |
|---|---|---|---|---|---|
| 538 | read | `supabase/tests/backlog-4272-release/preread-4306s6.sql` | `40f91296ce9b462bdb62a95f009382cd` | 4696 | opening read; raises; reports two counts |
| 539 | apply | `supabase/tests/backlog-4306/apply-20270111100000.sql` | `eb6b4749474436bbc45826054086bfde` | 45793 | migration 20270111100000 unchanged and its ledger row (marker `pre4306`) |
| 540 | read | `supabase/tests/backlog-4306/postcheck-20270111100000.sql` | `03889fe9450298a4679eaa9e5814a073` | 21502 | the kit's own post-check; raises |
| 541 | read | `supabase/tests/backlog-4263-prod/postcheck-20270111100000.sql` | `9de9d5077c8811727798b1e1e859345a` | 35478 | cumulative post-check; raises |
| 542 | read | `supabase/tests/backlog-4272-release/postread-4306s6.sql` | `939702fa89400c6b4036e65ed8e9a75c` | 2310 | post-read; raises; reports the same two counts |
| 543 | read | `supabase/tests/backlog-4263-prod/postcheck-final-4306.sql` | `0d03068e64522397cd8aa3c85975085f` | 324108 | cumulative post-check, state through 20270111100000; raises |

538 raises unless each of these holds:

- this is not the hosted test database
- ledger ends at 20270110100000
- ledger 20270111100000 absent
- no table of this migration yet
- no function of this migration yet
- no trigger of this migration yet
- no job of this name yet
- deactivated_with_an_older_connection: 0
- deactivated_with_a_connection_and_no_date: 0
- nobody waits for a lock on organization_members

542 raises unless each of these holds:

- this is not the hosted test database
- ledger ends at 20270111100000
- due rows: 0
- the job

- **539 is sent directly after the ok answer of 538.** Otherwise: stop.
- **Before 539 is sent at any later time, or again**, `preread-4306s6.sql` is read once more, read-only, outside the sender. It must answer `ok`. Otherwise: stop.
- **Right before 539**, at the armed commit: `python3 -I supabase/tests/backlog-4272-release/embed_check_4297s5.py 539` must exit 0. It reads the file out of `HEAD` and compares the migration text inside it with
  the pinned md5.
- **The two counts.** 538 and 542 both report `mcp_connections` and `org_ai_disconnect_events`. The sender does not compare them; the operator does. A difference: stop and report.
- **The two deactivated counts** that 540 reports, `deactivated_with_an_older_connection` and `deactivated_with_a_connection_and_no_date`: the operator reads them too.
- **After the first run of the job**, `postread-4306s6.sql` is read once more, read-only, outside the sender, and the operator compares the two counts again. A difference: stop and report.
- The operator reads every answer before the next `next`. Any result but `ok` is a stop: report it.
- The sender's command `accept` is not used on this card without the coordinator's go.

### 539 refused with 55P03 or 40P01

After the first such refusal under an arm the sender keeps the arm, for one re-send. Do not run `next`: report. Only on the coordinator's go, in this order:

1. `state`, then `resolve 539 --read <state answer>`.
2. `preread-4306s6.sql` once more, outside the sender, as above: `ok`, or stop.
3. The embed check, then `next`.

### Lost answer on 539

1. Never re-send it. Do not run `next`; the sender has deleted the arm.
2. `marker-read-4306s6.sql`, read-only, outside the sender, at least one minute after the send. `running` above 0: not finished; read again later. With `running` 0, it is applied when `ledger_row` is
   true and not applied when it is false.
3. Report. On the coordinator's go: a new arm, one `state`, then `resolve 539 applied|not-applied --read <state answer>`. The `--read` file is the answer of that `state`; the answer of the marker read
   cannot be used there.
4. After `not-applied`, `next` sends it again: only on a separate go, and only after `preread-4306s6.sql` has answered `ok` once more, as above.

### Lost answer on a read

Never re-send it. Do not run `next`. One `state` read, then report. The sitting continues on the coordinator's word.
<!-- gen_4306s6 end -->
