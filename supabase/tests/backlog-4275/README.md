# BACKLOG-4275 PR-0: measurements of the existing message-file code (WRITTEN, NOT SENT)

`probe_files.py` writes four rolled-back call files for the hosted test database. They measure the code that exists at
`int-portal/broker-tools` @ `5a9c52761` (migrations through `20261220190000`). No migration, no product code, no switch.
Nothing in this folder has run on PostgreSQL.

```
python3 -I probe_files.py                 # write the call files
python3 -I probe_files.py check           # the files equal what the generator writes; the static rules
python3 -I probe_files.py judge ANSWERS [f0|f1|f2|f3 ...]   # breakdown, findings, problems; exit 1 on any problem
python3 -I probe_files.py selftest [--control-green-ok]     # planted answers and planted texts
```

## Each call

Every call is many statements sent as ONE call (one implicit transaction):

1. `statement_timeout` 45 s, `lock_timeout` 3 s, `idle_in_transaction_session_timeout` 60 s.
2. The test-database guard of `backlog-4271-sw` (refuses if `pm_backlog_items` has more than 100 rows, or if the test
   marker user is absent).
3. Temporary tables, the pg_temp helpers (imported from `backlog-4276/harness_t1.py` and `probe_vis.py`, plus this
   folder's own `fl_*`), the fixture, then exactly one main block.
4. The main block ends in an unconditional `RAISE EXCEPTION 'FILES-ANSWER <json>'`, so nothing persists. A runtime
   error in the probe's own code is recorded (`main_err`, or `err` of one step). A timeout is not caught: no answer.

`session_replication_role` is set only by `SET LOCAL` statements in the fixture's DO block and the main block, never by
`set_config` and never inside a helper (rows 7020c4e1, 209c2631).

| Call | File | Measures | Expected |
|---|---|---|---|
| f0 | `probe-4275-f0-structure.sql` | Database facts: server version, ledger 150000-190000, approval page, switches, erase job (live flag, runs per mode, `cron.job` row), others' file/blob/bucket counts, the policies on the five tables, role flags, live md5 of the 17 functions measured. Every mechanism once: both readers (the trap), one plan tree, rows added with triggers off, the stage guard, a read as postgres, a tombstone call, a dry erase claim, the write-counter control. | 3 to 8 s |
| f1 | `probe-4275-f1-readers.sql` | The trap at the fixture's own messages (M25: 25 files; M1: 1). Then N, 2N, 4N: messages with 5 files each in deal D1 (60, 120, 240; the list reads a page of 50) and files on one wide message (200, 400, 800). Per stage: both readers called as the wrapper calls them (time, buffer hits), the extracted list statement and get file block as mcp_reader (plan tree), their cores as mcp_reader and as postgres. Exponents fitted by the judge. | 4 to 14 s |
| f2 | `probe-4275-f2-removal.sql` | Each in a block that is undone: tombstone kind `file`; tombstone of a message's only link (orphan rule); of one of two links; one blob held by two messages (C-FENCE-SHARED); `cloud_delete_deal`; Keepr Cloud off (`set_my_cloud_autosave` false). Then the dry erase claim and the extracted live selection (steps d and e, no `FOR UPDATE`, no lease) at 250, 500, 1,000 fenced fixture blobs. Then the dry scrub. | 4 to 14 s |
| f3 | `probe-4275-f3-size.sql` | 1,000 file rows on one message with names of 13 to 76 characters: `pg_column_size` per row (primary figure), relation and index growth (secondary: can read low when free space is reused), blob row size. Three 200,000-character values in a temporary table (repetitive, hexadecimal, word salad): stored bytes after TOAST compression. | 2 to 6 s |

A stage runs only if the call is predicted to stay under 38 s; the prediction is 4x the whole previous stage (every
query it ran). A skipped stage keeps the earlier sizes; the judge fails a call with fewer than two sizes measured.

## Send order

f0 first. Stop unless `python3 -I probe_files.py judge ANSWERS f0` prints `f0: structure OK`. Then f1, f2, f3 (each
independent). Judge all four together at the end: `judge ALL.txt` (answers may be concatenated in one file).

f0 fails structure, by design, when `messages_upload` is off on the database: both readers then answer `not_entitled`
and nothing about files can be measured. The probe never flips the switch: record "off" as the finding.

## Tables written

Every write is rolled back by the final RAISE. All fixture rows have ids from `gen_random_uuid()`; no UPDATE or DELETE
touches a row that existed before the call (static rule: every UPDATE/DELETE in the call's text is keyed by `pg_temp.`).

Written by the call's own text (the static rule allows only these, plus `pg_temp.*`):

| Table | Rows |
|---|---|
| `auth.users`, `public.users` | one fixture user `fx4275-<run>@example.test` |
| `public.organizations`, `public.organization_members`, `public.organization_plans` | one organization, one membership, one plan row |
| `public.cloud_deals` | D1, D2 (install IA) |
| `public.cloud_messages`, `public.cloud_message_links` | fixture messages and their links |
| `public.cloud_message_files` | fixture file rows (direct: no writer stores a file row today); one f2 UPDATE of a fixture row (MB's blob id), keyed by `pg_temp.t_fx` |
| `public.cloud_blobs` | one uploaded blob per fixture file; f2's fenced blobs |

Written by the product functions the calls invoke (the judge reads `pg_stat_xact_user_tables` at the end of each call
and fails on any table outside both lists; f0 proves the counter sees an undone insert):

| Table | By |
|---|---|
| `public.member_addons` | `assign_member_addon` (fixture, as service_role) |
| `public.cloud_autosave_settings` | `set_my_cloud_autosave`, `cloud_claim_install` (fixture); turning off (f2) |
| `public.cloud_blob_erase_runs` | the dry claim (f0, f2) and the dry scrub (f2): one run row each, this call's own |
| `public.cloud_todo_feed_head`, `public.cloud_todo_history` | `cloud_delete_deal`, turning off (f2) |
| `public.cloud_todo_ops`, `public.cloud_removed_installs`, `public.cloud_off_purges` | turning off (f2) |
| `public.mcp_connections`, `public.mcp_authorization_requests` | turning off (f2) through `_mcp_disconnect_all_for` (`20261112170000:412`): a DELETE keyed to the fixture user, 0 rows expected |
| `public.mcp_call_log` | turning off (f2) through `_mcp_disconnect_all_for`: one INSERT, always |

Not on either list, and not reached by these calls: `cloud_computer_moves` and `cloud_computer_move_notices`
(`cloud_claim_install` writes them only when it replaces an active computer; the fixture's first claim does not),
`cloud_deal_parties` (tombstone kind `party`, not called), `cloud_blob_erase_leases` and the live claim's deletes (live
branch, not called). The judge fails the call if any of them is written.

No connection is created and no token or consent row is written: the readers are called as the wrapper calls them (as
postgres with the user's claims, read-only; the reader runs as its owner `mcp_reader`). The only connection-table
statements are the turn-off's DELETEs on `mcp_connections` and `mcp_authorization_requests` (fixture user, 0 rows
expected) and its INSERT into `mcp_call_log` (table above).

Two effects survive the rollback (sequences are not transactional): the global `cloud_todo_seq` advances
(`_cloud_todo_take_seq`, `20261118110000:216`, reached by `cloud_delete_deal` and the turn-off in f2), and the
`mcp_call_log` identity advances (the turn-off's INSERT). Both leave gaps only; no reader depends on gap-free values. `mcp_settings`
and `cloud_release_switches` are read, never written (static rule).

## How to judge

`judge` prints per call: totals, switches, per-stage time and buffer hits, plan trees, exponents, the trap finding
(`TRAP CONFIRMED` / `TRAP NOT REPRODUCED`), the removal facts, the size per 1,000 rows and the TOAST sizes, and the
tables written. It exits 1 on: a missing call, a main-block error, a step error, a live function body that differs
from the repo body (17 pins), `messages_upload` off, a table written outside the lists, fewer than two sizes, a missing
scenario, and (f0) any failed mechanism. A finding is not a problem: the trap not reproduced, a flat exponent.

## Static rules (each reddened by a planted text in `selftest`)

No COMMIT, SAVEPOINT, TRUNCATE, COPY, dblink, `http_*`, `net.`, NOTIFY, LISTEN, `pg_sleep`, `lo_import`; no
`set_config` of `session_replication_role`; no helper that names it; writes only to the listed tables; every
UPDATE/DELETE keyed by `pg_temp.`; one main block, no RETURN in it, ending in the unconditional answer RAISE; the three
timeouts first; no harness temp object (`pg_temp.*`) named while the role is switched (`role_static` of
`backlog-4271-sw/harness_x3.py`); no DDL except temporary tables and `pg_temp` functions (no GRANT, REVOKE, ALTER, DROP); no storage API
call; no live erase claim or scrub; no switch or setting changed; each stored query one read-only SELECT.

## What PR-0 deliberately does not measure

- **The wrappers end to end** (`mcp_get_message`, `mcp_list_deal_messages`). Calling them needs the portal secret,
  which the 4276 harness sets by an UPDATE of the existing `mcp_settings` row, and a consent chain; this brief allows
  neither. The wrappers' only permission before the reader is `_mcp_conn_reads_messages` (`notice_version >= 2`,
  `20261123140000:138`); f0 pins its live body and both wrapper bodies by md5.
- **The live erase claim**: it deletes run rows older than 30 days, leases and deletes other users' removed rows and
  fenced blobs. f2 runs the dry claim and the live selection query without locks.
- **Anything in Storage**: uploads, ETag and metadata keys (SR item f), rowless objects (C-ERASE-ROWLESS), deleting an
  auth user who owns objects (SR item e). No storage API call is made.
- **The batched turn-off path** (`cloud_off_purge`): it runs only when the erase job is live and the owner is over the
  inline threshold; f2 records `_cloud_erase_job_live()` and both thresholds.
- **The live scrub** and the one-computer move paths.
- **Rows of 200,000-character text at scale**: removed by the SR; f3 measures three values in a temporary table only.
- **Production**: every figure is from the hosted test database.
