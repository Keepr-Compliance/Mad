# backlog-4272-release

`RELEASE-LIST.txt` names the files `scripts/prod-sql/keepr-prod-apply.js` may send, in order. The sender sends one entry per
`next`: the first entry with no `ok` result. Kinds are `apply` and `read` only. Every entry is sent when its turn comes, so a
file that must not be sent is not listed.

Entries 001-076 are the BACKLOG-4272 release. This file covers entries 077-084 and 085-105.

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

## Entries 085-105: migration 20261217120000, then 20261220100000-20261220130000 and an ANALYZE

Order (coordinator ruling): the portal release is live in production, then BACKLOG-4284 20261217120000, then BACKLOG-4271
20261220100000, 110000, 120000 and 130000. The entries must not be armed before that portal is live.

| entry | kind | file | sitting |
|---|---|---|---|
| 085 | read | `state-read-4271.sql`: state read before the first apply | A |
| 086 | read | `../backlog-4263-prod/postcheck-final-4284w.sql`: starting-state final (as 083) | A |
| 087 | apply | `../backlog-4284/apply-20261217120000.sql` (approval page version 2 -> 3) | A |
| 088 | read | `../backlog-4263-prod/postcheck-20261217120000.sql`: post-check of 087 | A |
| 089 | read | `../backlog-4263-prod/postcheck-final-4284c.sql`: final, state through 20261217120000 | A |
| 090 | apply | `../backlog-4271-s3a/apply-20261220100000.sql` (message consent) | A |
| 091 | read | `../backlog-4263-prod/postcheck-20261220100000.sql`: post-check of 090 | A |
| 092 | read | `../backlog-4263-prod/postcheck-final-s3b1.sql`: final, state through 20261220100000 | A |
| 093 | apply | `../backlog-4271-sw/apply-20261220110000.sql` (upload single write) | A |
| 094 | read | `../backlog-4263-prod/postcheck-20261220110000.sql`: post-check of 093 | A |
| 095 | read | `state-read-4271.sql`: state read closing sitting A | A |
| 096 | read | `state-read-4271.sql`: state read opening sitting B, with the quiet check | B |
| 097 | apply | `../backlog-4271-sw/apply-20261220120000.sql` (link sort key backfill) | B |
| 098 | read | `../backlog-4263-prod/postcheck-20261220120000.sql`: post-check of 097 | B |
| 099 | read | `state-read-4271.sql`: read-back of the backfill (links without a key, keys off the message key) | B |
| 100 | read | `../backlog-4263-prod/postcheck-final-4271sw.sql`: final, state through 20261220120000 | B |
| 101 | apply | `../backlog-4271-sw/apply-20261220130000.sql` (index and reader) | B |
| 102 | read | `../backlog-4263-prod/postcheck-20261220130000.sql`: post-check of 101 | B |
| 103 | apply | `analyze-after-20261220130000.sql`: `ANALYZE public.cloud_message_links;` | B |
| 104 | read | `../backlog-4263-prod/postcheck-final-x3.sql`: final, state through 20261220130000 | B |
| 105 | read | `state-read-4271.sql`: state read after the last apply | B |

### Preconditions

- **087 (20261217120000)** is not sent until a portal that renders approval page 3 is live in production. Before that,
  every new AI-app connection stops at the approval page.
- **090 (20261220100000)** is not sent until a portal that accepts the widened answers of the approval view, the
  connect-notice claim and the connection access list is live in production.
- Both come in the same portal release. The coordinator reads the production deployment before the arm.

### Sittings

- **Sitting A: 085-095.** After an ok 095 the operator stops and deletes the arm file. The sender does not stop by itself
  at 095; with a live arm, `next` would send 096.
- **Sitting B: 096-105**, on a new arm, at a quiet moment: no upload running and outside the scheduled jobs that touch
  the message tables (the coordinator names the window). 097 updates every message link without a sort key; 101 holds
  ACCESS EXCLUSIVE on `cloud_message_links` for its whole transaction.
- Read 096 before 097: if it shows a recent write to either message table or an active client session that may be an
  upload, do not send 097; delete the arm and wait. 096 is not sent again once it is ok, so the re-check before a later
  arm is the coordinator's own read, outside the sender. An upload that races 097 makes it fail whole (its counts
  disagree or its row lock times out); nothing is applied.

### The state read and the ANALYZE file

- `state-read-4271.sql` reports values and pins none; it is the same file at 085, 095, 096, 099 and 105. It reads the
  4271 columns through `pg_attribute` and the link sort key through `to_jsonb(row)`, so it cannot raise where they do
  not exist yet. At 105 it also reports `last_analyze` of `cloud_message_links`, which shows that 103 ran.
- `analyze-after-20261220130000.sql` is kind `apply`: it writes planner statistics, it is the statement the
  20261220130000 header names for after commit, and `resolve` treats a read as changing nothing. It writes no ledger row
  and changes no definition; it takes SHARE UPDATE EXCLUSIVE, so the sender's 3 s `lock_timeout` bounds its wait. It is
  the only apply in the list that is not a migration wrapper; the test fails on any other.

### Stop rules

- **A red POST-CHECK (088, 091, 094, 098, 102): stop.** No rollback until the coordinator has read the answer.
- **A red FINAL (086, 089, 092, 100, 104): hold and read.** No rollback; report it. The sender cannot pass a red read,
  so every later entry is unreachable until a list change. A red 086 ends the sitting with nothing applied. 089, 092 and
  100 have never run on any database.
- **A lost answer on an apply** (unknown, timeout): never re-send. Re-arm only on the coordinator's go, run `state`,
  decide from the ledger, then `resolve`. 103 is the exception: it writes no ledger row and is repeatable, so a re-send
  is harmless; the coordinator decides (`resolve 103 not-applied`, then `next`).
- A non-empty `report_only` comes back as `ok`. The operator reads every answer before the next `next`.
- No rollback entries in this list. A rollback replaces the entries from the red one onward, in its own list PR, with
  its own review and arm. Order: `../backlog-4271-sw/rollback-20261220130000.sql`, then
  `../backlog-4271-sw/rollback-20261220110000.sql` (also removes 20261220120000), then
  `../backlog-4271-s3a/rollback-20261220100000.sql`, then `../backlog-4284/rollback-20261217120000.sql`. Each
  4284 rollback refuses while a later version is in the ledger, so they run newest first. From 090 on,
  `rollback-20261217120000.sql` refuses, and with it the whole 4284 chain. It also refuses once a connection holds
  approval page version 3.
- No rollback-and-re-apply rehearsal on production.

### Never listed (085-105)

- The harness, timing, probe and two-session files (`harness-*`, `two-session/*`), the rollbacks and
  `readback-after-rollback-*`. The test fails on any of them.
- BACKLOG-4276 (20261220150000-20261220190000) and BACKLOG-4275 (20261221100000, 20261221110000) come after 105 in a
  later list. The test fails if an entry names one of those versions.
