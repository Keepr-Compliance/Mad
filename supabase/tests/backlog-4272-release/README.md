# backlog-4272-release

`RELEASE-LIST.txt` names the files `scripts/prod-sql/keepr-prod-apply.js` may send, in order. The sender sends one entry per
`next`: the first entry with no `ok` result. Kinds are `apply` and `read` only. Every entry is sent when its turn comes, so a
file that must not be sent is not listed.

Entries 001-076 are the BACKLOG-4272 release. This file covers entries 077-084, 085-095 and 096-178.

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
Sitting B (096-178) was appended only after sitting A's results had been read; `next` starts at 096, the first entry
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

## Entries 096-178: sitting B (20261220120000 as chunk requests and a final request, then 20261220130000, an ANALYZE and a reader-plan read)

On a new arm, at a quiet moment inside the window the coordinator names. `SW` = `../backlog-4271-sw`.

| entry | kind | file |
|---|---|---|
| 096 | read | `state-read-4271.sql`: state read opening sitting B |
| 097-168 | apply | `SW/chunk-2500.sql`, the same file 72 times: up to 2,500 NULL sort keys filled per request |
| 169 | apply | `SW/final-20261220120000.sql`: the migration's pre-check and post-check (no NULL, no mismatch), then its ledger row |
| 170 | read | `../backlog-4263-prod/postcheck-20261220120000.sql`: post-check of 20261220120000 |
| 171 | read | `state-read-4271.sql`: read-back of the fill |
| 172 | read | `../backlog-4263-prod/postcheck-final-4271sw.sql`: final, state through 20261220120000 |
| 173 | apply | `SW/apply-20261220130000.sql` (NOT NULL, index and reader) |
| 174 | read | `../backlog-4263-prod/postcheck-20261220130000.sql`: post-check of 173 |
| 175 | apply | `analyze-after-20261220130000.sql`: `ANALYZE public.cloud_message_links;` |
| 176 | read | `SW/reader-plan-read-4271.sql`: the reader's page-1 plan in its own request; raises unless it uses `cloud_message_links_deal_sort_idx` |
| 177 | read | `../backlog-4263-prod/postcheck-final-x3.sql`: final, state through 20261220130000 |
| 178 | read | `state-read-4271.sql`: state read after the last apply |

`SW/apply-20261220120000.sql` (the whole fill in one statement) is not listed; the test fails if it is.

### The chunk requests (097-168)

Every chunk request is the same file: NULL-only, so a re-send, or a send after the last NULL is gone, changes nothing.
Each one refuses unless 20261220110000 is applied, runs the UPDATE as its own statement, and then raises, rolling the
whole request back, when the request has run more than 3,000 ms inside the database or updated fewer than 2,500 links
while NULL keys remain. Otherwise it answers one row: `chunk` = `updated`, `null_after`, `in_db_ms`, `limit`.

Chunk entries after the last NULL is gone answer `updated` 0 and `null_after` 0: that is expected, not a stop.

**Arm only if** `chunk-read-4271.sql` (sent outside the sender immediately before the arm) shows: quiet (as below);
`null_without_message` = 0; `null_message_key` = 0; `chunks_needed_2500` <= 70 (72 entries less 2). Otherwise do not
arm; the coordinator decides.

After every chunk `next`, before the next one, the operator reads both:
- the answer (`NNN.A.answer`, also printed): `in_db_ms`, `updated`, `null_after`;
- the result (`NNN.A.result`): `elapsed_ms`, the wall time of the call.

### Stop rules for the chunk requests

- A chunk that raises (over 3,000 ms in the database, or short with NULLs left) is refused and rolled back; the sender
  deletes the arm. Stop. Send `chunk-read-4271.sql` and report. Resume only on the coordinator's word, at 1,250 links:
  the fallback list (below).
- A chunk whose `elapsed_ms` is over 6,000 with an ok result: stop, delete the arm by hand, send `chunk-read-4271.sql`,
  report. Same resume rule.
- Any other refusal: stop and report; the arm is already deleted.

### The fallback list (1,250 links a request)

Branch `chore/BACKLOG-4271-prod-release-list-b-fallback1250`: one commit on this branch that changes only the sitting B
lines of `RELEASE-LIST.txt` (and the test's two constants): 096 as here, then `SW/chunk-1250.sql` 144 times, then the
final request and the same tail. Entries 001-096 are byte-identical to this list. Arm it with its own list md5 and
commit. Chunk entries already ok under this list are sent again as 1,250 chunks (harmless: NULL-only); 001-096 stay
done.

### Lost answer on a chunk request

1. Do not run `next`; the arm is already deleted.
2. Send `chunk-read-4271.sql` until `chunk_running` = 0 (the chunk marker is on line 1 of the file).
3. Compare its `sort_key_null` with `null_after` of the previous chunk's answer: lower by up to 2,500 means the lost
   chunk committed; equal means it rolled back; anything else, report and wait.
4. On the coordinator's go: new arm, `state`, then `resolve <seq> applied` or `resolve <seq> not-applied` with `--read`
   on that state answer, then `next`. A re-send is allowed only once, after a first 55P03 or 40P01.

The final request (169) follows the sitting A rule: wait until `final_running` = 0, then read the ledger for
20261220120000; it refuses a second send once committed, on its own ledger row.

### Preconditions for sitting B

- **B1.** The chunk size is the one measured on the test database (2,500 links, rolled-back probe kit
  `backlog-4271-idx`, call c5) and the index migration's lock was measured there at production size.
- **B2.** Sitting A finished with an ok 095 and its values as expected.
- **B3.** The quiet gate passes immediately before 097 (the first chunk) and again immediately before 173.
- **B4.** After 169, before 173: `cloud_message_links` has been processed by autovacuum since 169 committed
  (`last_autovacuum` later than 169's result time).
- A draft rollback list for 20261220130000 exists before the arm: it replaces the entries from 174 with a state read,
  `SW/rollback-20261220130000.sql` and a state read.

### The quiet gate before 097 and before 173

096 is a record of the sitting's start, not the gate. The gate is `quiet-read-4271.sql` (or the same columns in
`chunk-read-4271.sql`), a read-only query sent outside the sender immediately before the `next` that sends 097, and
again immediately before the `next` that sends 173. Not before every chunk. Every time, fresh.

Quiet means all of:
- the last write to `cloud_message_links` and to `cloud_messages` is more than 10 minutes old;
- no active API session (`api_active` = 0);
- no session idle in a transaction (`idle_tx` = 0);
- no waiting lock (`waiting` = 0).

Not quiet: do not send. Wait and read again, or delete the arm.

### The ANALYZE file

`analyze-after-20261220130000.sql` is kind `apply`: it writes planner statistics. It writes no ledger row and changes no
definition; it takes SHARE UPDATE EXCLUSIVE, so the sender's 3 s `lock_timeout` bounds its wait. 178 reports
`last_analyze`.

### The reader-plan read (176)

In its own request after 173 committed and after the ANALYZE. A red 176 (the plan does not use
`cloud_message_links_deal_sort_idx`, or the index is not valid): hold and read; no rollback; report.

### Stop rules (sitting B, after the chunks)

- **A red POST-CHECK (170, 174): stop.** No rollback until the coordinator has read the answer. For 174, the draft
  rollback list for 20261220130000 is the path, on the coordinator's read.
- **A red FINAL (172, 177) or a red 176: hold and read.** No rollback; report it.
- **A red 169** (a NULL or a mismatch left, or the pre-check): nothing applied; stop; report.
- Rollback order for sitting B (each in its own list PR): `SW/rollback-20261220130000.sql`, then
  `SW/rollback-20261220110000.sql` (also removes 20261220120000), then the sitting A order above. Keys filled by the
  chunks stay until `rollback-20261220110000.sql` drops the column; nothing else needs undoing.

### Lost answer on 173 or 175

The rule of sitting A applies, with these markers for step 2: 173 `pre4271x3`, 175 `analyze4271x3` (each on line 1).
173 refuses a second send once committed, on its own ledger row. 175 writes no ledger row and is repeatable: after
step 2, `resolve 175 applied` if `last_analyze` of `cloud_message_links` is later than 175's intent time, otherwise
`resolve 175 not-applied` and `next`.

### Never listed (096-178)

- `quiet-read-4271.sql` and `chunk-read-4271.sql`: sent outside the sender. The test fails if either is listed.
- `SW/apply-20261220120000.sql`, `SW/rehearsal/*`, the harness, timing, probe and two-session files, the rollbacks and
  `readback-after-rollback-*`.
- BACKLOG-4276 and BACKLOG-4275 versions come after 178, in a later list.

### Test-database rehearsal (written, not sent; each send needs the coordinator's go)

- **(i) A committed no-op chunk send through the sender: not possible without a code change.** The sender has one
  project ref as a constant and the test pins that it has exactly one; it has no way to address the test project.
  No other route is used in its place here.
- **(i-b) Marker visible in `pg_stat_activity.query` (two sessions; specified only).** Session 1 sends, through the
  test project's query endpoint, one body = the sender's apply prefix + `-- marker: rehmark4271vis` + `SELECT
  pg_catalog.pg_sleep(20);`. Within those 20 s, session 2 reads `SELECT position('rehmark' || '4271vis' IN a.query),
  length(a.query), left(a.query, 120) FROM pg_stat_activity a WHERE a.pid <> pg_backend_pid() AND a.query LIKE '%' ||
  'rehmark' || '4271vis' || '%'`. Pass: one row, position under 900. Shows what the endpoint does to the text; the
  test database's `track_activity_query_size` must be read in the same session 2 call and compared with production's.
- **(ii)** `SW/rehearsal/chunk-2500-stop0.sql`: the chunk file with its limit at 0 ms, behind the test-database guard.
  Expected: the STOPPED error, nothing written. Proves the stop path and its message on PostgreSQL 17. Does not prove
  timing, or the short-update term (the test tables have no NULL keys).
- **(iii)** `SW/rehearsal/final-20261220120000-envelope.sql`: one rolled-back call; deletes ledger row 20261220120000,
  runs the final file's bytes, ends in `REHEARSAL-ANSWER {...}`. Proves the pre-check and post-check run and the
  ledger INSERT is accepted. Does not prove the red path of the post-check (no NULL keys to plant).
