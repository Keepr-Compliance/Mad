# backlog-4272-release

`RELEASE-LIST.txt` names the files `scripts/prod-sql/keepr-prod-apply.js` may send, in order. The sender sends one entry per
`next`: the first entry with no `ok` result. Kinds are `apply` and `read` only. Every entry is sent when its turn comes, so a
file that must not be sent is not listed.

Entries 001-076 are the BACKLOG-4272 release. This file covers entries 077-084, 085-095 and 096-105.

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
Sitting B (096-105) was appended only after sitting A's results had been read; `next` starts at 096, the first entry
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

`state-read-4271.sql` reports values and pins none; it is the same file at 085 and 095 (and later at 096, 099 and 105).
It reads the 4271 columns through `pg_attribute` and the link sort key through `to_jsonb(row)`, so it cannot raise
where they do not exist yet.

Link sort-key fields, by position:

| position | `sort_key_null` | `sort_key_off_message_key` |
|---|---|---|
| 085 (no `sort_at` column) | null | null |
| 095, 096 (column added by 093, not yet filled) | the links written before 093 | 0 |
| 099, 105 (after 20261220120000) | 0 | 0 |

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
2. Wait until no database backend is still running the entry: read `pg_stat_activity` (read-only, outside the sender)
   until no backend's query text contains the entry's marker: 087 `pre4284c`, 090 `pre4271v4a`, 093 `pre4271sw`. The
   transaction may still be running or committing after the client has given up. Each marker is on line 1 of its
   file, inside the first 900 bytes sent (the test checks every apply from 085 on: marker on line 1, under 900 bytes
   with the sender's prefix, in no other listed apply file).
3. Only then read the ledger for that version, and report to the coordinator.
4. On the coordinator's go: new arm, `state`, then `resolve <seq> applied` if the ledger row is present or
   `resolve <seq> not-applied` if it is absent (the whole body rolled back), with `--read` on that state answer; then
   `next`.

Every migration apply here refuses a second send once it has committed, with nothing changed: 087 and 093 on their own
ledger row, 090 on its objects and its replaced bodies. A re-send after a missed commit is therefore fail-closed.

### Never listed (085-095)

- The harness, timing, probe and two-session files (`harness-*`, `two-session/*`), the rollbacks and
  `readback-after-rollback-*`. The test fails on any of them.
- 20261220120000 and 20261220130000 belong to sitting B (below).
- BACKLOG-4276 (20261220150000-20261220190000) and BACKLOG-4275 (20261221100000, 20261221110000) come after sitting B.
  The test fails if an entry names one of those versions.

## Entries 096-105: sitting B (migrations 20261220120000 and 20261220130000, then an ANALYZE)

On a new arm, at a quiet moment inside the window the coordinator names.

| entry | kind | file |
|---|---|---|
| 096 | read | `state-read-4271.sql`: state read opening sitting B |
| 097 | apply | `../backlog-4271-sw/apply-20261220120000.sql` (link sort key backfill) |
| 098 | read | `../backlog-4263-prod/postcheck-20261220120000.sql`: post-check of 097 |
| 099 | read | `state-read-4271.sql`: read-back of the backfill |
| 100 | read | `../backlog-4263-prod/postcheck-final-4271sw.sql`: final, state through 20261220120000 |
| 101 | apply | `../backlog-4271-sw/apply-20261220130000.sql` (NOT NULL, index and reader) |
| 102 | read | `../backlog-4263-prod/postcheck-20261220130000.sql`: post-check of 101 |
| 103 | apply | `analyze-after-20261220130000.sql`: `ANALYZE public.cloud_message_links;` |
| 104 | read | `../backlog-4263-prod/postcheck-final-x3.sql`: final, state through 20261220130000 |
| 105 | read | `state-read-4271.sql`: state read after the last apply |

097 updates every message link without a sort key, as one statement. 101 holds ACCESS EXCLUSIVE on
`cloud_message_links` for its whole transaction; every upload and AI-app message read waits for it.

### Preconditions for sitting B

- **B1.** The coordinator's timing runs on the test database are done and read: 20261220130000 at production size, and
  the 20261220120000 backfill at production size sent through the same query endpoint the sender uses, each well under
  the sender's client timeout and with its HTTP answer received.
- **B2.** Sitting A finished with an ok 095 and its values as expected.
- **B3.** The fresh quiet read (below) passes immediately before 097 and again immediately before 101, and 096 shows
  enough free database size for the backfill (the threshold is in the tracker).
- A draft rollback list for 20261220130000 exists before the arm: it replaces the entries from 102 with a state read,
  `../backlog-4271-sw/rollback-20261220130000.sql` and a state read.

### The quiet gate before 097 and before 101

096 is a record of the sitting's start, not the gate: once it is ok it is never sent again. The gate is
`quiet-read-4271.sql`, a read-only query sent outside the sender immediately before the `next` that sends 097, and
again immediately before the `next` that sends 101. Every time, fresh.

Quiet means all of:
- the last write to `cloud_message_links` and to `cloud_messages` is more than 10 minutes old;
- no active API session (`api_active` = 0);
- no session idle in a transaction (`idle_tx` = 0);
- no waiting lock (`waiting` = 0).

Not quiet: do not send. Wait and read again, or delete the arm. An upload that races 097 anyway makes it fail whole
(its counts disagree, or a row lock times out); nothing is applied.

### The ANALYZE file

`analyze-after-20261220130000.sql` is kind `apply`: it writes planner statistics, it is the statement the
20261220130000 header names for after commit, and `resolve` treats a read as changing nothing. It writes no ledger row
and changes no definition; it takes SHARE UPDATE EXCLUSIVE, so the sender's 3 s `lock_timeout` bounds its wait. It is
the only apply in the list that is not a migration wrapper; the test fails on any other. 105 reports `last_analyze`.

### Stop rules (sitting B)

- **A red POST-CHECK (098, 102): stop.** No rollback until the coordinator has read the answer. For 102, the draft
  rollback list for 20261220130000 is the path, on the coordinator's read.
- **A red FINAL (100, 104): hold and read.** No rollback; report it. 100 has never run on any database.
- 097 failing whole because an upload raced it (a post-check failure inside 097, a count mismatch, a row-lock timeout,
  a deadlock): nothing applied; stop; the coordinator decides a later arm.
- Rollback order for sitting B (each in its own list PR): `../backlog-4271-sw/rollback-20261220130000.sql`, then
  `../backlog-4271-sw/rollback-20261220110000.sql` (also removes 20261220120000), then the sitting A order above.

### Lost answer on an apply in sitting B

The rule of sitting A applies, with these markers for step 2: 097 `backfill4271sk`, 101 `pre4271x3`, 103
`ANALYZE public.cloud_message_links`. 097 and 101 refuse a second send once committed, on their own ledger row.

**103 is the exception**: it writes no ledger row and is repeatable. After step 2, `resolve 103 applied` if
`last_analyze` of `cloud_message_links` is later than 103's intent time, otherwise `resolve 103 not-applied` and
`next` (a re-send is harmless).

### Never listed (096-105)

- `quiet-read-4271.sql`: the gate is sent outside the sender. The test fails if it is listed.
- The harness, timing, probe and two-session files, the rollbacks and `readback-after-rollback-*`.
- BACKLOG-4276 and BACKLOG-4275 versions come after 105, in a later list.
