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

---

# BACKLOG-4275 PR-1: migration 20261221100000, the files gate (WRITTEN, NOT SENT)

`gen_f1.py` (with `harness_f1.py`) writes the migration, its apply and rollback files and four staged rolled-back
control calls. Nothing here has run on PostgreSQL.

```
python3 -I gen_f1.py                 # write the files
python3 -I gen_f1.py check           # files equal what the generator writes; static rules; no stray harness-4275f1-*.sql
python3 -I gen_f1.py bodies          # every body md5
python3 -I gen_f1.py footprint       # tables the calls write
python3 -I gen_f1.py judge ANSWERS [s0]
python3 -I gen_f1.py selftest [--control-green-ok]
```

## The migration

- **The gate.** `_mcp_r_list_deal_messages` and `_mcp_r_get_message` take a last argument `p_files boolean` (no
  default). The file rows of both are selected only `AND p_files IS TRUE`, so `files` is `[]` and `files_more` is `0`
  exactly as for a message without files. Both readers are dropped and created again as their owner `mcp_reader`
  (`GRANT CREATE ON SCHEMA` / `SET ROLE` / `RESET ROLE` / `REVOKE`), with today's language, volatility, security,
  search_path and the same `REVOKE ALL ... FROM PUBLIC, anon, authenticated, service_role` / `GRANT EXECUTE ... TO
  postgres` lines, in one transaction.
- **The tools** `mcp_list_deal_messages` and `mcp_get_message` (same signature, owner, settings and grants) pass
  `public._mcp_files_open(g.connection_id)` as the argument of the reader call itself, so the connection, the setting,
  the switch and the file rows are read in one statement (one snapshot). Their `_mcp_reader_ok` literals name the new
  signatures.
- `_mcp_files_min_notice()` = 5; `_mcp_conn_files(connection)`: active and `notice_version >= 5`; `_mcp_files_open`:
  that AND the person's `cloud_autosave_settings.files_enabled` AND `cloud_release_switches.files_upload` (a missing row
  reads as off). The highest approval page today is 4: the gate is closed for every connection.
- Columns: `cloud_autosave_settings.files_enabled boolean NOT NULL DEFAULT true`, `files_changed_at timestamptz`;
  `cloud_release_switches.files_upload boolean NOT NULL DEFAULT false`; `cloud_message_files.text_content` (CHECK at
  most 200,000 characters), `text_state` (`none`, `extracted`, `empty`, `not_extracted`; default `none`); CHECK
  `removed_at IS NULL OR text_content IS NULL`; BEFORE UPDATE trigger `cloud_message_files_text_clear` (clears the text
  when the row is removed).
- Plan key `cloud_file_quota_mb` (integer, default `5120`, min_tier NULL, category sync, is_built false) and a row with
  `5120` on every plan. `_cloud_file_quota_mb(user)`: the value of the organization the person's Keepr Cloud licence
  comes from: an effective override (`_override_effective`) else the plan row else the default; `enabled` is not read
  (a limit, not a switch); a value that is not 1 to 9 digits, no licence, or any error gives the default. Its only
  raise is the caller check (42501 unless the person, the service role, or a session without request claims).
- The migration never names `mcp_settings` (the `team-readers-4276.test.ts` tripwire allows that only by file name).
- No API role may execute any new function. No writer, no tool, no approval-page change.

## Send order and expected time (hosted test database, `20261220190000` applied, `20261221100000` not)

| Call | File | Units | Expected |
|---|---|---|---|
| s0 | `harness-4275f1-s0-structure.sql` | clean, M_grant_authenticated | 6 to 14 s |
| c1 | `harness-4275f1-controls-1.sql` | clean + 7 gate mutants | 12 to 26 s |
| c2 | `harness-4275f1-controls-2.sql` | clean + 6 (security, CHECK, trigger, resolver, rollback) | 11 to 24 s |
| c3 | `harness-4275f1-controls-3.sql` | clean, M_cost_per_row, M_switch_default_true | 8 to 18 s |

**Send rule.** Send outside minutes 20 to 26 of the hour (the erase job at :23 reads `cloud_message_files`). After s0
answers, read its `unit_ms`: if one unit's time x 8 is above 30 s, split c1 into two calls before sending it (c1 is
clean + 7 units; its top estimate is 26 s, a unit starts only before 38 s). Expect a `lock_timeout` miss if a desktop
holds a row lock on the settings table while a unit's ADD COLUMN waits.

s0 first; stop unless `judge ANSWERS s0` prints `s0: structure OK`. Then c1, c2, c3. Each call: 45 s statement
timeout, lock_timeout 3 s, one main block, a unit starts only before 38 s. Estimates are reasoned from PR-0's timings
(get reader about 20 ms, list about 60 ms on 5 messages; row c573f9b2), not measured.

## Tables written (every write rolled back by the final RAISE)

By the call's own text: `auth.users`, `users`, `organizations`, `organization_members`, `organization_plans` (fixture
rows; the two fixture brokerages' overrides inside a unit), `cloud_deals`, `cloud_messages`, `cloud_message_links`,
`cloud_message_files`, `cloud_blobs` (fixture rows, triggers off), `mcp_settings` (the one row: portal secret for this
call, as the 4276 T2 harness), `mcp_connections` (K's `notice_version`, triggers off), `mcp_rate_counters` (this call's
buckets), `cloud_autosave_settings` (U's `files_enabled`), `cloud_release_switches` (the one switch row, `files_upload`,
inside a unit only), `plan_features` (the quota key's row on the fixture plan, written by the unit's own migration).

Through product functions (the consent fixture of the 4276 T2 harness plus the tools): `member_addons`,
`cloud_autosave_settings`, `cloud_todo_feed_head` (assign / turn on / claim), `mcp_oauth_clients`,
`mcp_authorization_requests`, `mcp_authorization_codes`, `mcp_connections`, `mcp_tokens`, `ai_app_connect_notices`,
`mcp_call_log`, `mcp_rate_counters` (register, consent chain, each tool call), `mcp_message_reads` (each answer
returned), `feature_definitions` / `plan_features` (the migration and rollback under test). The judge reads
`pg_stat_xact_user_tables` at the end of every call and fails on any other table: s0 is the measurement of this list.

Locks: each unit holds ACCESS EXCLUSIVE on `cloud_autosave_settings`, `cloud_release_switches` and
`cloud_message_files` (ADD COLUMN) and a row lock on the one switch row until the unit is undone (about 1 to 2 s);
the fixture holds the `mcp_settings` row for the whole call. Keepr Cloud calls on the test database wait meanwhile.

## Checks (17 per unit) and mutants

`T_applied`, `T_live` (the mutation is in place), `C_acl_exact`, `C_invoker_or_definer`, `C_owner`, `C_config` (the four
functions against the base read before any unit; the five new functions: no API role), `C_defaults` (right after the
apply and before the first input is written: `files_upload` default `false` and every switch row false, `files_enabled`
default `true`, every settings row true and the fixture person's true, `files_changed_at` null; the expected values are
literals in `harness_f1.py`, separate from `gen_f1.py`'s `COLUMNS`, and `gen_f1.py` has a static rule on the DDL
literal), `C_gate_closed_v4` (page 4,
setting and switch on: no file through either tool, every other key equal to today's answer), `C_quota_resolver`,
`C_cost` (buffer hits of both readers on a message of N = 150 files and one of 4N = 600, gate closed and open; the file
part of the cost is (open - closed) at each size, so the reader's fixed cost cancels; it must be positive and grow
less than 7 x from N to 4N),
`C_gate_inputs` (page 5: files only with setting AND switch on, all four combinations), `C_no_files_shape`,
`C_text_check` (triggers off: the CHECK refuses both writes; on: the trigger clears the text), `C_rerun_refused`,
`C_rb_runs`, `C_rb_restored` (the four functions back with the base facts, every new object gone, no ledger row),
`C_rb_same` (today's list answer again).

| Mutant | Must red |
|---|---|
| M_grant_authenticated | C_acl_exact |
| M_version_2 (`>= 2`) | C_gate_closed_v4, C_gate_inputs |
| M_no_owner_setting | C_gate_inputs |
| M_no_switch | C_gate_inputs |
| M_list_ungated / M_get_ungated (one reader gated) | C_gate_closed_v4, C_gate_inputs |
| M_tool_true (the get tool passes true) | C_gate_closed_v4, C_gate_inputs |
| M_more_leaks (files hidden, files_more counted) | C_gate_closed_v4, C_no_files_shape |
| M_secdef (get reader INVOKER) | C_invoker_or_definer |
| M_check_omitted | C_text_check |
| M_trigger_omitted | C_text_check |
| M_resolver_raises | C_quota_resolver |
| M_resolver_no_override | C_quota_resolver |
| M_rb_one_char | C_rb_restored |
| M_cost_per_row (per-row count of the message's files) | C_cost |
| M_switch_default_true (column default true and the row set) | C_defaults |

**C_cost threshold: provisional, to be confirmed from the first measured clean and mutant numbers in the s0 and c3
answers (`@cost` of the clean unit and of M_cost_per_row).** Arithmetic behind the 7 (all UNMEASURED estimates): the
file part D(size) = hits(open) - hits(closed). Clean reader: PR-0 fitted an exponent of 0.95 for the get reader, so
D(4N) / D(N) is about 4^0.95 = 3.7 (linear: 4). M_cost_per_row counts the message's file rows once per file row; each
count touches a number of heap pages that itself grows with the message's rows (about 14 extra hits per row at 300
rows and about 26 at 600, review estimate), so over a 4x step the per-row cost grows about 3.5x and D grows about
4 x 3.5 = 14 (review estimate: 13 or more). The threshold 7 is the geometric mean of 3.7 and 13 (sqrt(3.7 x 13) = 6.9);
each side is about 1.9x away (needed: at least 1.4x). A sequential-scan mutant is not quadratic here (the table size
is fixed; ratio about 2), so the mutant keeps the index-correlated per-row count. Rule for confirming: threshold =
geometric mean of the measured clean and mutant ratios, and both at least 1.4x away from it; change `COST_RATIO` in
`harness_f1.py`, regenerate, re-pin. Until c3 has run with a mutant ratio above it and a clean ratio below it, C_cost
is not a proven control. The judge's `@cost` line prints the hits per size for every unit.

## Decisions recorded for later PRs

- The quota resolver `_cloud_file_quota_mb` follows `_org_feature_allowed`'s precedence (effective override, else plan
  row, else key default) with two differences, both harmless today: it skips `_override_above_tier` (equivalent while
  the key's `min_tier` is NULL, because that function returns false when `min_tier` is NULL; if a `min_tier` is ever
  set on the key the two diverge), and a malformed effective override reads as the key default, not the plan value.
  On any error it returns 5120 (equal to every seeded plan value today): if a plan ever gets a LOWER quota, an error
  returns more than the plan allows. PR-2 decides whether an error maps to 0 on the register path.

## Production card (check before apply)

1. The ledger has every version up to `20261220190000` and nothing at or after `20261221100000` (the pre-check
   refuses otherwise).
2. The four functions are at their pinned md5s on production.
3. `SELECT count(*) FROM cloud_message_files` and `FROM cloud_blobs` are 0.
4. `max(mcp_connections.notice_version)` and `mcp_settings.notice_version` are at most 4.
5. `relforcerowsecurity` is false on `mcp_connections`, `cloud_autosave_settings` and `cloud_release_switches` (the
   gate reads them as postgres inside the definer tool).
6. After the apply: `files_upload` false, every settings row `files_enabled` true, one `cloud_file_quota_mb` row per
   plan, the two old reader signatures gone.

Differences from the test database: connections at approval pages 2 to 4 lose the contents of the file keys (files
`[]`, files_more 0; empty today anyway); existing settings rows become `files_enabled` true (opt-out once page 5 and
the switch are live); version numbers are shared across lanes, so page 5 must be reserved for attachments in the
tracker (a page 5 that is not the attachments page would open the gate once the switch is on); DROP + CREATE of the
readers can fail one in-flight tool call at the commit instant, so apply at a quiet time; the new plan key appears
wherever the admin or portal lists the feature definitions (`is_built` false): confirm it renders as intended.

## Rollback order

`rollback-20261221100000.sql` first (it refuses while a later version is in the ledger, while any file row holds text
or a text state, a person changed the setting, `files_upload` is on, or an override or edited plan row names the quota
key), then `rollback-20261220190000.sql` (refuses while 20261221100000 is in the ledger). The older rollbacks that
restore the readers or the tools (m2 110000, sw 130000, sync2-t 140000, sync2-w 180000, m1 100000) pin those bodies by
md5 at their old signatures and refuse while this migration is applied.

## Left for later PRs

(PR-2a below takes the writes, register gate and quota, tombstone branch and the deal-delete question.) PR-2 writes (file rows, register gate and quota enforcement, storage helper, tombstone branch, turning attachments off,
the deal-delete gap of c573f9b2); PR-3 the read tool for one attachment; PR-4 portal tool and admin quota text; PR-5 and
PR-6 the Mac uploader and setting; PR-7 approval page 5 (page text first, then the bump; `LATER_ALLOWED`).

---

# BACKLOG-4275 PR-2a: migration 20261221110000, attachment writes (WRITTEN, NOT SENT)

`gen_f2.py` (with `harness_f2.py`) writes the migration, its apply and rollback files, five staged rolled-back control
calls and a two-session call pair. Nothing here has run on PostgreSQL.

```
python3 -I gen_f2.py                 # write the files
python3 -I gen_f2.py check           # files equal what the generator writes; static rules; no stray .sql in the folder
python3 -I gen_f2.py bodies          # every body md5
python3 -I gen_f2.py footprint       # tables the calls write
python3 -I gen_f2.py judge ANSWERS [s0]
python3 -I gen_f2.py selftest [--control-green-ok]
```

## The migration

- **One write gate**, `_cloud_files_gate(person, computer)` (SECURITY INVOKER, no API role): NULL, or the refusal
  `not_entitled`, `install_removed`, `computer_not_active`, `feature_off` (`messages_upload` off, `files_upload` off, or
  the erase job not live: bytes are taken only where removed bytes are erased), `files_off` (the person's
  `files_enabled`). A missing row reads as off. Called by `cloud_register_blob` and `cloud_upsert_files`.
- **One quota rule**, `_cloud_files_quota(person, sha256, size)` (SECURITY INVOKER, no API role): counts the person's
  unfenced blobs, pending and uploaded; a blob of content the person already holds adds nothing; a new blob is allowed
  only while counted + size stays within `_cloud_file_quota_mb(person)::bigint * 1048576` (the limit itself is
  allowed). Over the limit it refuses (`quota_exceeded`) and never removes anything (owner question q31, the
  recommended option; the rule is in this one function so it can change). It also refuses a new blob while the person
  already has 40 pending blobs (registered, not confirmed, not fenced): `too_many_pending` (lane decision 4cb016e5: a
  pending blob is counted at its declared size, so at most 40 x 50 MB can be uploaded and not yet counted, for the
  pending lifetime of about 24 h). The constant 40 is inside this function. It writes nothing (static rule).
- `cloud_register_blob`: the settings row `FOR NO KEY UPDATE` (was `FOR SHARE`), then the gate, the size checks, the
  quota, the insert. Same signature, owner, settings, grants and answers otherwise.
- `cloud_upsert_files` (was `feature_off` always): file rows of this computer's messages that a live link ties to the
  deal; rows `{local_id, content_hash, base_version?, message_channel_kind, message_local_id, filename, mime_type?,
  size_bytes?, not_saved_reason?, blob_sha256?, text_content?, text_state?, source_updated_at?}`; a blob only when it is
  the person's own, uploaded and unfenced (`blob_unavailable` otherwise); a message not tied to the deal is
  `parent_missing`; a row whose `content_hash` is stored is `unchanged`. A replaced blob is fenced when no row holds it.
  When a blob is attached, the row's `size_bytes` is the blob's stored size, not the client's.
- `cloud_tombstone` kind `file` (was `feature_off`): removes file rows (ids = `cloud_message_files.id`) of this
  computer's messages and fences their blobs. Never gated on the attachments switch or setting. Like the message arm,
  it moves `last_synced_at` of the deals that hold a removed file (the message arm moves its link's deal) and leaves it
  when nothing was removed (an id already removed or not found).
- `get_my_cloud_autosave_state`: `storage.quota_bytes` (was NULL), `counted_bytes`, `over_quota` (from the quota rule);
  `used_bytes` unchanged (uploaded only).
- **Removal keeps no metadata** (brief fact 3, lane rule 4): the trigger function `_cloud_message_file_text_clear` also
  clears `filename`, `mime_type`, `size_bytes`; the trigger fires when any of the four is set on a removed row; CHECK
  `cloud_message_files_removed_meta_ck` (removed => `filename`, `mime_type`, `size_bytes`, `blob_id` NULL) holds when
  triggers are off. The PR-1 migration file is not edited (md5 `f23f96514b2b81acc6c0d947363b4730`, static rule).
- **Not changed** (lane decision f32ca12b): deal deletion. `cloud_delete_deal` is a soft remove kept 30 days
  (restorable); messages, links, file rows and blobs stay; the purge (`_cloud_todo_purge_deal`, daily job or "delete
  for good") deletes the deal, the orphan rule removes the files and the blobs are fenced. `C_purge_files` proves it.

## Design fact: mcp_reader is a member of authenticated

`mcp_reader` (NOLOGIN; the owner of the AI-app readers) is a member of `authenticated` with inherit
(`20261112170000_backlog_4238_mcp_oauth_server.sql:33`, `GRANT authenticated TO mcp_reader`; read on the test database and
on production by 247, row 88919b8d). `has_function_privilege` follows membership, so `mcp_reader` can EXECUTE every
function granted to `authenticated`, here and on production today. Not changed by this PR. The only other role-to-role
grant, `GRANT mcp_reader TO postgres WITH INHERIT FALSE, SET TRUE` (:34), gives postgres no inherited privilege. The
post-checks expect EXECUTE = owner OR granted OR a member (with inherit) of a granted role (`gen_f2.MEMBERS`, re-derived
from the migrations by a static rule). The property that matters is checked directly:

- **The read path reaches no write** (`C_read_path`, and a row in the migration's own post-check, and a static rule over
  the latest body of every `mcp_` / `_mcp_` function in the migrations; the static rule is also TRANSITIVE over the latest
  body of every public function: no `mcp_` / `_mcp_` function reaches `cloud_register_blob`, `cloud_tombstone`,
  `cloud_upsert_files` or `cloud_confirm_blob` through any chain of calls, planted red; the catalog row and
  `C_read_path` are direct-name only, and a dynamic `EXECUTE` would evade all three): no function owned by `mcp_reader` and no
  `mcp_` / `_mcp_` function names `cloud_register_blob`, `cloud_tombstone`, `cloud_upsert_files`, `cloud_confirm_blob`,
  `_cloud_files_gate` or `_cloud_files_quota`. `get_my_cloud_autosave_state` is not on that list: it is a read (STABLE)
  that every reader calls today (e.g. `20261221100000:230`, `:345`). Mutant `M_reader_names_write`.
- **No signed-in person, no write** (`C_no_caller`): register, the writer, the tombstone and the state answer are
  called as postgres with no request claims and as `mcp_reader` with no person in the claims (postgres may `SET ROLE
  mcp_reader`: `20261112170000:34`). Expected: register and writer `{"ok": false, "error": "not_entitled"}`, tombstone
  `{"ok": false, "error": "not_authorized"}`, state `ERR 42501` (not signed in); U's blobs and file rows unchanged.
  The checks inside, in the migration: register :196-197, writer :240-241, tombstone :356-357, state :486. Mutant
  `M_tomb_no_caller`.

## Expectations only PostgreSQL can falsify (read before the next send)

The generator and selftest judge text and planted answers; these rest on catalog behaviour and were not run:
1. EXECUTE by membership (fixed above): only `mcp_reader` in `authenticated`; no other membership in the migrations.
2. `pg_get_triggerdef` text: the pre/post-checks match the trigger's WHEN by pattern (`%(new.<col> IS NOT NULL)%`), not
   by its exact deparsed text; `T_live` reads `mime_type IS NOT NULL` in it.
3. `pg_get_constraintdef` text: `T_live`'s `meta_cols` reads `<col> IS NULL` in it; the 4263-prod `cdef` row is report
   only.
4. Owner, SECURITY DEFINER flag, volatility, `search_path` config and ACL of the five replaced functions: compared to the
   pre-check's own read (no literal ACL), so default privileges cannot falsify them; the two new functions' EXECUTE rows
   assume `REVOKE ALL ... FROM PUBLIC, anon, authenticated, service_role` leaves postgres (owner) only.
5. Row security: the harness reads and writes as postgres (not superuser; BYPASSRLS on the test database per PR-0 f0);
   the readers' policies are not exercised here.
6. `SET ROLE mcp_reader` from postgres (`C_no_caller`): assumed from `SET TRUE` at :34; if refused, the call answers
   `ERR 42501` for every row and `C_no_caller` reds on the register row (it would show, not pass).
7. `cloud_blob_erase_runs` accepts the fixture's live row (no CHECK on mode/outcome in the migrations).
8. jsonb text of the answers (`{"ok": false, "error": ...}`): key order is jsonb's (shorter keys first).
9. `GET STACKED DIAGNOSTICS CONSTRAINT_NAME` names the violated CHECK (`C_meta_check`).
10. `auth.uid()` is NULL with empty request claims (`C_no_caller`).
11. The `\m...\M` word boundaries of the catalog read-path regex (`C_read_path`, the post-check row).
12. CHECK constraints are still enforced under `session_replication_role = replica` (`C_meta_check`).
13. A unit's subtransaction abort releases the switch-row lock and restores the SET LOCAL role and replica setting
    (every unit).
14. The quota statement sees the other register's committed blob after the settings lock (READ COMMITTED, a new
    snapshot per statement): only the race pair exercises it.
15. Supabase default privileges add nothing after the migration's own REVOKE (the post-check EXECUTE rows).
16. One statement reads one snapshot, taken before the functions it calls write: a statement that calls a product
    function and also reads a table inline reads the state BEFORE the call. This is what failed `C_cloud_off` on the
    second s0 (rows 6998cc55): `f2_off` built the answer and the two counts in one `jsonb_build_object`, so the counts
    were the pre-off ones (10 file rows = 7 fixture + w-1, w-2, gate-open; 9 unfenced blobs = 7 fixture + the gate and
    `pending` registrations). The counts now run in a later statement, and a static rule (`snapshot_problems`, planted
    red) refuses any harness statement that calls `as_user`, `call_as`, `f2_reg` or `f2_put` and reads a public table
    inline.

Exercised by s0 (clean + one mutant, parts A and B): 1 to 13, 15 and 16; not by s0: the mutated-CHECK deparse
(`meta_cols` under the c6/c7 mutants) and 14 (race pair only).

## Deferred to PR-2b (20261221115000), no code here

- `set_my_cloud_files`, the attachments-off scrub, replacing `set_my_cloud_autosave` and `cloud_off_purge`. Until then
  `files_enabled` false blocks writes and AI-app reads but does not scrub.
- The storage-side gate (plan MC-3 / C-STO-GATE, lane decision 4cb016e5): the storage INSERT policy and
  `cloud_confirm_blob` are not gated here. A blob registered while the gate was open stays uploadable and confirmable
  until the erase job fences it (24 h, unreferenced); its declared size is already counted. Acceptable while
  `files_upload` is off everywhere.
- Refusing a support (impersonation) session in `cloud_register_blob` and `cloud_upsert_files` (plan security item 10).
  Today both behave as `cloud_upsert_messages` does: no such refusal.

## Erase job and switch-on

Every write is refused while `_cloud_erase_job_live()` is false. On production the erase job has run only dry (247
row 4561b6f4: 163 dry runs, 0 live). Switching attachments on therefore depends on running the erase job live: a
founder decision on the step-3 track, put to him before switch-on, not part of these applies.

## Send order and expected time (hosted test database, `20261221100000` applied, `20261221110000` not)

| Call | File | Units | Expected |
|---|---|---|---|
| s0 | `harness-4275f2-s0-structure.sql` | clean, M_grant_authenticated | 4 to 10 s |
| c1 | `harness-4275f2-controls-1.sql` | clean + 5 gate mutants | 8 to 20 s |
| c2 | `harness-4275f2-controls-2.sql` | clean + 5 writer mutants | 8 to 20 s |
| c3 | `harness-4275f2-controls-3.sql` | clean + 5 writer, inner-function and state mutants | 8 to 20 s |
| c4 | `harness-4275f2-controls-4.sql` | clean + 5 quota mutants | 8 to 20 s |
| c5 | `harness-4275f2-controls-5.sql` | clean + 5 quota-edge, pending-cap and tombstone mutants | 8 to 20 s |
| c6 | `harness-4275f2-controls-6.sql` | clean + 5 removal-metadata mutants | 8 to 20 s |
| c7 | `harness-4275f2-controls-7.sql` | clean + 5 (CHECK columns, purge, rollback, read path) | 8 to 20 s |
| c8 | `harness-4275f2-controls-8.sql` | clean + 1 (no-caller) | 3 to 8 s |

Estimates are reasoned from PR-1's measured units (425 to 775 ms each, row 594e3650) and the SR's 1 to 2.5 s per unit
for this kit (row 6c35da40), not measured. Order: the pre-send read below, then s0; stop unless `judge ANSWERS s0`
prints `s0: structure OK`. Then c1 to c8 in order. Send outside minutes 20 to 26 (the erase job). **Split rule, every
call:** if s0's slowest unit time x the units in the call (6 for c1 to c7, 2 for c8) is above 30 s, split that call
before sending it (a split file is a new file: md5 to 247 first).

**Pre-send read (before s0, and on the production card).** The pre-check refuses the migration while any removed file
row still holds a name, type, size, blob or text (the four existing removers never cleared type and size):

```sql
SELECT count(*) FROM public.cloud_message_files
 WHERE removed_at IS NOT NULL
   AND (filename IS NOT NULL OR mime_type IS NOT NULL OR size_bytes IS NOT NULL OR blob_id IS NOT NULL OR text_content IS NOT NULL);
```

Must be 0. If it is not 0, every unit's `T_applied` fails (the migration under test refuses) and a production apply
refuses with nothing changed; the remedy (a normalising UPDATE before the CHECK, under its own before-note) is decided
before the send or the apply, not at it.

**Not for the staged sitting:** `race-4275f2-a-holds.sql` and `race-4275f2-b-waits.sql` (needs its own before-note,
migration 20261221110000 applied). A takes the settings row lock of one committed `@example.test` person through
`cloud_register_blob` and holds it 12 s (`pg_sleep`); B, sent 2 to 4 s later in a second session with lock_timeout 3 s,
must answer `serialized: true`. Register is refused at the gate or the install check, so nothing is written; both end
in RAISE.

## The erase job's live indicator

`_cloud_erase_job_live()` reads `cloud_blob_erase_runs` (a recent `live` run with `ok`/`partial` and `scope_step_at`).
The harness inserts one row of its own (id from `gen_random_uuid()`) to open the gate and deletes it to close it, inside
the rolled-back call. The erase job is never invoked (static rule: no `cloud_blob_erase_claim/scrub/finish/invoke`, no
`cloud_off_purge`). The fixture refuses if a live run is already recent (then "not live" could not be shown).

## Tables written (every write rolled back by the final RAISE)

By the call's own text: `auth.users`, `users`, `organizations`, `organization_members`, `organization_plans` (fixture
rows; brokerage O's quota override inside a unit), `cloud_deals`, `cloud_messages`, `cloud_message_links`,
`cloud_message_files`, `cloud_blobs` (fixture rows, triggers off), `cloud_autosave_settings` (U's `files_enabled`),
`cloud_release_switches` (the one switch row, inside units only), `cloud_blob_erase_runs` (this call's live-indicator
row, inside units only). No `mcp_settings`, connection or token row.

Through product functions: `member_addons`, `cloud_autosave_settings`, `cloud_todo_feed_head` (assign, turn on, claim;
deal delete and purge), `cloud_todo_history`, `cloud_deals` (writer clock, delete, purge), `cloud_messages`,
`cloud_message_links`, `cloud_message_files`, `cloud_blobs` (register, writer, tombstone, purge, fence), and through
Keepr Cloud off: `cloud_todo_ops`, `cloud_removed_installs`, `cloud_off_purges`, `mcp_connections`,
`mcp_authorization_requests` (fixture-keyed DELETEs, 0 rows), `mcp_call_log` (one INSERT); the rollback under test's
ledger DELETE (0 rows). The judge fails on any other table `pg_stat_xact_user_tables` shows.

Locks: per unit ACCESS EXCLUSIVE on `cloud_message_files` (the CHECK) and SHARE ROW EXCLUSIVE (the trigger) until the
unit is undone (about 1 s); the switch row and the settings row of the fixture person. Survivors of the rollback:
`cloud_todo_seq` and the `mcp_call_log` identity advance (gaps only).

## Checks (30 per unit) and mutants

`T_applied`, `T_live`, `C_acl_exact`, `C_owner_mode`, `C_gate_register` and `C_gate_write` (open, then the setting, the
files switch, the erase indicator and the messages switch each closed alone), `C_idempotent` (one batch sent twice:
second all `unchanged`, versions and row count unchanged), `C_writer_blob` (the blob attached; the row's size is the
blob's, not the client's 1234), `C_no_partial` (a pending blob is `blob_unavailable`, no row), `C_no_fenced_blob` (the
person's own uploaded-then-fenced blob is `blob_unavailable`, no row), `C_writer_dead` (a soft-deleted deal:
`not_found`; a removed link: `parent_missing`; no row either way), `C_writer_own_blob` (another person's blob),
`C_quota_default` (50 MB under the 5120 MB default), `C_quota_total` (1 MB limit: 400 kB new, 600 kB refused, 500 kB
new), `C_quota_same` (the 400 kB content again over the limit: `pending`, nothing added), `C_quota_edge` (exactly the
room left: new; one byte more: `quota_exceeded`), `C_quota_pending_cap` (pending filled to 40: each new; the 41st
`too_many_pending`; a content already held still `pending`), `C_quota_keeps` (0 MB limit: refused, every blob and file
row kept, state `over_quota`),
`C_state_quota`, `C_inner_refused` (both inner functions called as authenticated: 42501), `C_meta_check` (triggers off:
a removed row holding type and size, a live row removed without clearing them, and one removed row per column holding
only that column (filename, mime_type, size_bytes, blob_id): every write refused by the CHECK), `C_meta_cleared` (a
remover's UPDATE with and without text, and the orphan rule: no name, type, size or text left), `C_tomb_file` (every
input closed; ids: U's file, a real file row of U2 on the same computer id, an unknown id: removed, not_found,
not_found, then unchanged; U's blob fenced; U2's row and blob untouched; the deal's `last_synced_at` moved),
`C_purge_files` (delete: 3 files live, 3 blobs live; purge: 0 rows, 3 fenced), `C_cloud_off` (0 rows, 0 unfenced),
`C_read_path`, `C_no_caller` (see "Design fact" above), `C_rerun_refused`, `C_rb_runs`, `C_rb_restored`.

| Mutant | Must red |
|---|---|
| M_grant_authenticated | C_acl_exact |
| M_no_files_enabled, M_no_files_switch, M_no_erase_live, M_no_messages_upload | C_gate_register, C_gate_write |
| M_register_ungated | C_gate_register |
| M_writer_ungated | C_gate_write |
| M_quota_per_file, M_quota_uploaded_only | C_quota_total |
| M_quota_strict (`<` for `<=`) | C_quota_edge |
| M_quota_no_pending_cap | C_quota_pending_cap |
| M_quota_same_content_counted | C_quota_same |
| M_quota_int4 | C_quota_default |
| M_quota_removes | C_quota_keeps |
| M_state_quota_null | C_state_quota |
| M_writer_resend_applied | C_idempotent |
| M_writer_pending_blob | C_no_partial |
| M_writer_fenced_blob | C_no_fenced_blob |
| M_writer_removed_deal, M_writer_removed_link | C_writer_dead |
| M_writer_client_size | C_writer_blob |
| M_writer_foreign_blob | C_writer_own_blob |
| M_inner_granted (quota rule SECURITY DEFINER + GRANT) | C_inner_refused, C_acl_exact |
| M_tomb_file_off, M_tomb_file_no_owner, M_tomb_file_no_clock | C_tomb_file |
| M_meta_when_narrow, M_meta_fn_text_only | C_meta_cleared |
| M_meta_check_omitted, M_meta_ck_no_filename, M_meta_ck_no_mime_type, M_meta_ck_no_size_bytes, M_meta_ck_no_blob_id | C_meta_check |
| M_purge_no_fence | C_purge_files |
| M_rb_one_char | C_rb_restored |
| M_reader_names_write | C_read_path |
| M_tomb_no_caller | C_no_caller |

Static only (a single session cannot show it): register locks the settings row `FOR NO KEY UPDATE` before the gate,
quota and insert, with no `FOR SHARE` (planted red); the quota in bigint (planted red); the quota rule writes nothing
(planted red). The two-session pair above is the behavioural control for the lock.

## ACID (sync writes)

- **Atomic per batch.** Each RPC is one transaction: a writer batch is written whole or not at all (a raised error
  undoes every row of it); a register is one blob row or none.
- **Idempotent re-send.** File rows are keyed by (message, attachment id); a row whose `content_hash` is stored answers
  `unchanged` and writes nothing (C_idempotent). A re-registered content returns the existing blob (`pending` or
  `uploaded`) and adds nothing to the quota (C_quota_same).
- **No file row without its bytes.** A row names a blob only when the blob is the person's own, uploaded (confirmed by
  `cloud_confirm_blob` against the stored object's size) and unfenced (C_no_partial); readers see rows only through
  the PR-1 gate. A row with no blob carries `not_saved_reason`.
- **Concurrent registers for the same person** serialize on the settings row (`FOR NO KEY UPDATE`); the second one's
  quota reads the first one's committed blob (READ COMMITTED, the quota runs in a later statement than the lock). Two
  registers of the same content: the unique (owner, sha256) index for unfenced blobs keeps one row, both get it.
- **Crash between register and upload-confirm:** the blob stays pending (no row can name it), counts in the quota at
  its declared size and in the pending cap, and the erase job fences it after 24 h when no row holds it
  (`cloud_blob_erase_claim` step d) and erases it. Bytes uploaded beyond a pending blob's declared size are not counted
  until then (bounded by the cap: 40 x 50 MB); `cloud_confirm_blob` fences a blob whose stored size differs.
- **Lock order:** settings (register `FOR NO KEY UPDATE`, writer `FOR SHARE`), the deal, the blobs (id order), the
  file rows (id order). Tombstone kind file: settings, deals (id order), file rows (id order); it never locks messages.
- **Durability:** PostgreSQL commit; Storage durability is the provider's (not measured).
- **No email or notice** is sent by any of this.

## Production card (check before apply)

1. Ledger: `20261221100000` present, nothing at or after `20261221110000` (the pre-check refuses otherwise).
2. The five functions at their pinned md5s (register `e93b0145`, writer `c582353b`, tombstone `61c12e91`, state
   `00f3f758`, trigger function `be7c8d3d`) and the purge at `68227813`.
3. `cloud_blobs` count and `sum(size_bytes)`, and bucket `cloud-deal-files` bytes, read just before the apply (row
   8a769402; existing unfenced blobs count toward the quota at once).
4. The pre-send read above (removed file rows still holding a name, type, size, blob or text) = 0. Not 0: the pre-check
   refuses and nothing is applied; decide the remedy first.
5. After: `files_upload` still false; the gate is closed while it is, and while the erase job is not live (production:
   dry only, row 4561b6f4).

## What is NOT proven without PostgreSQL

Everything that runs: the migration, its pre/post-check (the trigger WHEN is matched by pattern, its deparsed text is
not pinned), every check and mutant, the timings, the footprint list, `pg_get_triggerdef` text, whether the planner
and `pg_stat_xact` count as assumed, and the race pair.

## Rollback order

1. `rollback-20261221110000.sql` (refuses while a later version is in the ledger or a body differs from what
   20261221110000 wrote). It puts the five statements and the trigger back byte for byte and drops the CHECK and the
   two new functions; file rows and blobs written meanwhile stay (the readers stay gated by 20261221100000).
2. Then `rollback-20261221100000.sql`: its pre-check refuses while any later version is in the ledger, so it cannot run
   first.
3. The older rollbacks that restore a function this migration replaces read the bodies they wrote and refuse otherwise
   (read, not run): `backlog-4263-sync2-s2/rollback-20261123130000.sql` (register), `backlog-4271-m1/rollback-20261203100000.sql`
   (the writer), `backlog-4271-s3a/rollback-20261209100000.sql` (the state answer),
   `backlog-4271-s3a/rollback-20261209110000.sql` (the tombstone). Each therefore refuses while 20261221110000 is applied.
