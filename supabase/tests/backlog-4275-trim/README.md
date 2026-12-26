# BACKLOG-4275: migration 20270103100000, online file copies over a lowered attachment limit (APPLIED ON THE TEST DATABASE)

`gen_trim.py` (with `harness_trim.py`) writes every `.sql` here and the migration. The ten
staged calls and the apply ran on the hosted test database on 2026-12-25. The migration is frozen: `gen_trim.py` must keep writing
md5 `afd84818ba93c9fec65aa8091e658f3f`. The two-session files ran there on 2026-12-26, 06:01 UTC, green; the setup file was changed afterwards and that one (md5 `0f8d77ef…`) has not run: see *What ran*.

| File | What |
|---|---|
| `supabase/migrations/20270103100000_backlog_4275_quota_trim.sql` | the migration (one transaction) |
| `apply-20270103100000.sql` | the migration text unchanged, then its ledger row. Commits |
| `rollback-20270103100000.sql` | the claim byte for byte, the new functions and columns dropped. Commits |
| `postcheck-20270103100000.sql` | one read-only SELECT after the apply |
| `harness-4275trim-s0-structure.sql`, `harness-4275trim-controls-1..9.sql` | the staged rolled-back calls |
| `race-4275trim-*.sql` (from `race_trim.py`) | the two-session files, their committed fixture person, its removal, and a state read. Not for the staged sitting |

```
python3 -I gen_trim.py            write the files
python3 -I gen_trim.py check      files match, static rules, the scan of every body (sql_scan.py)
python3 -I sql_scan.py FILE...    the scan alone: variables that are also aliases or columns, records read too early, INTO and format() counts
python3 -I gen_trim.py files      the send list: md5, lock class, hold estimate, expected answer
python3 -I gen_trim.py footprint  what the calls write
python3 -I gen_trim.py judge ANSWERS [s0]
python3 -I gen_trim.py selftest [--control-green-ok]
```

## Renumbering

The day block 20270103 is reserved for this item. **If a migration with a later number (another block) reaches the test
database first, this file must be renumbered above every applied version before it is applied anywhere**, and the change
announced. Steps: set `V` in `gen_trim.py`, delete the old migration, apply, rollback and post-check files, write, and move
the version in `broker-portal/__tests__/migrations/apply-wrappers-4263.test.ts` and `.github/workflows/ci.yml` (comment). The
migration's own pre-check and the harness fixture refuse while any version from `V` on is in the ledger.

## The rule

- A person loses their oldest online copies, until they fit, only after live runs have seen them over the SAME limit for 24
  hours. The clock (`files_over_since`) starts at the first live run that finds them over the limit in force. It starts again
  when the limit is not the one it started at (`files_over_limit_mb`), lower or higher, and when no live run saw them over in
  the last 3 hours (`files_over_seen_at`). It is cleared when they fit.
- So a pause of the live runs never counts as waiting: after one, the 24 hours start over. The 3 hours leave room for two
  missed hourly runs. What the clock cannot see: a limit changed and changed back between two runs at most 3 hours apart.
- Oldest = the date of the newest message that holds the file (sent, else received, else created). Not the upload time.
- The unit is the blob. Every live row that holds it lets go of it; then it is fenced and the same run erases it.
- The row stays live with its name, type, size and text: no blob, reason `quota_exceeded`, `trimmed_at`, version + 1, a new
  `content_hash`. With the old hash a file sent again would answer `unchanged` and never come back.
- The limit is read strictly (`_cloud_file_trim_limit_mb`). It deletes nothing when: there is no licence, no plan or no plan
  value; the person's first assignment (not revoked, not ended) is suspended and another licence took over; an override is
  there but malformed or past its `paid_through` (the plan value does not stand in); the value is not a whole number, or is 0.
  Refusing an upload is not changed: it keeps `_cloud_file_quota_mb` with its fallbacks, and a limit of 0 refuses uploads.
- Only a live run of the erase job trims, first in its transaction, at most `p_limit` (500) blobs a run, and starts no further
  person after 3 seconds (`trim_out_of_time` 1 in the run's counts); the others wait for the next run.
- A person who fills up at an unchanged limit gets new uploads refused, as before; nothing is deleted.

## ACID

- **Atomic.** The claim is one transaction; the trim is a unit in it (an error undoes the trim only, `trim_errors`), and each
  person is a unit in the trim. A person's rows, blobs and clock change together or not at all.
  **A statement timeout is not a trim error**: PostgreSQL does not let `WHEN OTHERS` catch it, so it undoes the whole claim, the
  erase steps included, and the next run starts over. The API login role's limit is 8 s; hence the trim's own 3 s. Not cut
  short by it: the first read of who holds files, and one person's work (at most `p_limit` blobs).
- **Consistent.** A blob is fenced only when no row holds it. The limit and the bytes are read again under the lock.
- **Isolated.** The settings row `FOR UPDATE SKIP LOCKED`; every file and blob writer takes that row first. An upload that
  started first makes the run skip the person (`trim_busy`); one that starts after waits for the claim to commit. A settings
  row is locked only for people who are over the limit or marked. Order: settings, file rows, blobs.
- **Durable** at the claim's commit. The bytes go after it, in the job's existing steps.

## Send order

Needs 20261221115000 applied and nothing from 20270103100000 on. Pre-send read (one statement, read-only), must answer
`true|0|0|true|true`:

```sql
SELECT (SELECT max(version) < '20270103100000' FROM supabase_migrations.schema_migrations) || '|' ||
       (SELECT count(*) FROM public.cloud_blobs) || '|' ||
       (SELECT count(*) FROM storage.objects WHERE bucket_id = 'cloud-deal-files') || '|' ||
       (SELECT public._cloud_erase_job_live() IS NOT TRUE) || '|' ||
       (SELECT md5(prosrc) = '3ddf2b6857085524aca99bbc2ee5a7b6' FROM pg_proc WHERE oid = 'public.cloud_blob_erase_claim(boolean,integer,integer)'::regprocedure);
```

The blob counts must be 0 because the calls run the erase job's claim: with blobs of other people present the fixture refuses.

1. `s0`. Stop unless `judge ANSWERS s0` prints `s0: structure OK`.
2. `c1` to `c9`, in order. Save every answer in one file; `judge ANSWERS` must print `TRIM controls: OK`.
3. The apply, then the post-check, then the two-session files with their own before-note ("Two sessions" below).

Outside minutes 20 to 26 (the erase job runs at 23). Limits in every call: statement 25 s, transaction 30 s, lock 3 s; no new
unit after 20 s. If a call skips a unit for time, split it (a new file, a new md5).

## Locks

| File | Table-level lock |
|---|---|
| `harness-*` (all ten), `apply-*`, `rollback-*` | **yes**: ACCESS EXCLUSIVE on `cloud_message_files` and `cloud_autosave_settings` (ALTER TABLE). In a harness call each unit holds both until it is undone, and the units run back to back |
| `postcheck-*` | no |
| `race-*` | no: the fixture person's own rows; one settings row for up to 12 s in 1a and 2a. 1b and 2a run the whole claim, undone at the end: they also lock its rows (old run rows and leases, one removed message with its files and links, one removed link, one removed file row, two blobs) and the settings row of EVERY person who is marked or over the limit, for 12 s in 2a |

`cloud_autosave_settings` is read by every Keepr Cloud call: the desktop's state read and saves wait while a harness call
runs. Estimates are reasoned from the 4275 kits' measured units, not measured here. Each unit reports the modes held (`I_locks`).

Cost to watch as people are added: each live run resolves the limit of every person who has a file, one by one.

## New mechanisms (for the before-note)

1. **The erase job's claim called live**, as service_role, about 39 times a unit with `p_row_limit` 1, inside units only and
   undone. No byte is removed: the Storage step belongs to the Edge Function, which is never called.
2. `storage.objects` rows inserted as authenticated through the INSERT policies (no bytes), as in the 4275 f3 calls.
3. The default of the attachment-limit key (`feature_definitions.default_value`) set to 1 inside one check, undone: without it
   the forgiving reader's 5120 MB would hide a trim that uses it.
4. Two product functions replaced by raising copies inside two checks, and the trim's time budget set to 0 inside one, undone.
5. The attachment-limit row of the team plan (`plan_features.value`, a shared row) changed inside two checks, undone.
   Both fixture brokerages are on that plan, so the change reaches both.
6. The fixture person U is a member of both brokerages in every unit, licensed in O only. Inside one check U gets a second
   assignment in O2 and U's membership in O is suspended with triggers off, undone.

## Checks (31 per unit) and mutants

`T_applied`, `T_live`, `C_acl_exact`, `C_columns`, `C_caller`, `C_seed`, `C_wait` (first run marks; 23:59:59 waits; 24:00:00
trims), `C_restart`, `C_clock`, `C_pause` (marked, 47 hours without a live run, the limit raised and lowered again: the clock
starts over; last seen exactly 3 hours ago: it does not), `C_plan_value` (the plan's own value, as the plan editor writes it),
`C_override_ended`, `C_second_licence`, `C_zero`, `C_budget`, `C_oldest`, `C_row_state`, `C_fenced_same_run`, `C_owner`, `C_second_run`, `C_shared`, `C_edge`
(exactly at the limit; one byte over), `C_cap`, `C_dry`, `C_error`, `C_person_error`, `C_strict` (six uncertain limits, then a
certain one that does trim), `C_resend`, `C_rerun_refused`, `C_rb_runs`, `C_rb_restored`.

| Mutant | Must red |
|---|---|
| M_count_fenced (blobs on their way out still counted) | C_second_run |
| M_limit_fallback (the forgiving limit) | C_strict |
| M_hash_kept | C_resend, C_row_state |
| M_by_upload_time | C_oldest |
| M_one_row (one row of a shared blob) | C_shared |
| M_no_wait / M_no_restart | C_wait / C_restart, C_clock |
| M_no_gap (a pause counts as waiting) | C_pause |
| M_old_restart (only a lower limit restarts the clock) | C_clock |
| M_plan_null (the plan's value never counts) | C_plan_value, C_override_ended |
| M_override_fallback / M_second_licence / M_zero_counts | C_override_ended / C_second_licence / C_zero |
| M_no_budget | C_budget |
| M_no_owner | C_owner, C_oldest |
| M_edge_strict (`<` for `<=`) | C_edge |
| M_dry_writes | C_dry |
| M_error_escapes / M_person_error_escapes | C_error / C_person_error |
| M_no_cap | C_cap |
| M_row_scrubbed (name and text deleted too) | C_row_state |
| M_no_fence | C_fenced_same_run, C_shared |
| M_clock_kept | C_clock, C_strict |
| M_grant_trim, M_trim_no_caller | C_acl_exact and C_caller, C_caller |
| M_column_granted | C_columns |
| M_rb_one_char | C_rb_runs, C_rb_restored |

Offline, `selftest` runs the pick query and the stored-bytes query, their own text, in SQLite against a brute-force "oldest
until it fits", with the limit at every partial sum and one byte either side; five wrong queries must differ. It also runs
the clock's own conditions over 8 stories and 32000 random runs against the rule written out separately, and the limit reader's
own conditions over 23 cases; five mutants of each must differ. SQLite, not PostgreSQL: no syntax, locks, time budget or grants.

## Two sessions

They show what one session cannot: an upload that started first makes the erase job SKIP the person (1a, 1b); a trim that started
first makes an upload WAIT (2a, 2b). They do not show a trim deleting anything: the staged calls do.

**The person** is invented: one fixed id, `00000000-0000-4275-8103-000000000001`, <!-- pii-allow-uuid: invented fixture id -->
and two rows, `auth.users` and a marked
`cloud_autosave_settings` row. No profile, brokerage, licence, plan or file. The setup writes them with the triggers off
(`SET LOCAL session_replication_role = replica`, before anything else, so a role that may not do that fails with nothing written).
With the triggers on, the account would also get a `public.users` row, which has no foreign key to `auth.users`; that is why the
count below reads `public.users` by its own id.

**The count** finds every row that names the id: every foreign key to `auth.users` and `public.users`, cascading ones included, and
every uuid column of `public` named `user_id` or `owner_user_id`. The setup refuses unless it is empty before and exactly the two rows
after; the teardown refuses unless it is exactly those two, deletes them by id and address, and refuses if anything is left.

| # | Session | File | Must answer |
|---|---|---|---|
| 1 | A | `race-4275trim-state-read.sql` | HTTP 400, `RACE-STATE-ANSWER`: `clean` true, `rows` {}, `live_run_2_days` false. Note `auth_users` = N |
| 2 | A | `race-4275trim-0-setup-COMMITS.sql`, minute 0 to 10 | HTTP 200, one row: `rows` 2, `marked` 1, `auth_users` N + 1 |
| 3 | A | `race-4275trim-1a-upload-holds.sql` | HTTP 400 after about 12 s: `RACE-A1-ANSWER`, answer `not_entitled`, `held_s` about 12 |
| 4 | B, 2 to 4 s after 3 started | `race-4275trim-1b-trim-skips.sql` | HTTP 400, before 3 answers: `RACE-B1-ANSWER`, `trim_busy` 1, `trim_errors` 0, `waited_s` under 1 |
| 5 | A, after 3 and 4 answered | `race-4275trim-2a-trim-holds.sql` | HTTP 400 after about 12 s: `RACE-A2-ANSWER`, `trim_busy` 0, `trim_errors` 0, `held_s` about 12 |
| 6 | B, 2 to 4 s after 5 started | `race-4275trim-2b-upload-waits.sql` | HTTP 400: `RACE-B2-ANSWER`, answer `blocked`, `waited_s` about 3 |
| 7 | A, after 5 and 6 answered, before minute 18 | `race-4275trim-9-teardown-COMMITS.sql` | HTTP 200, one row: `rows` 0, `marked` 0, `auth_users` N |
| 8 | A | `race-4275trim-state-read.sql` | as in 1, with `auth_users` = N |

The state read may also be sent between the steps: with the fixture there it answers `clean` false, the two rows, `marked` 1.

One race sitting at a time. Every two-session kit makes its account as `race-<kit>@example.test` (here `race-4275trim`), and the setup
refuses while any `race-…@example.test` account exists, its own included, and names it. Standing test accounts without the prefix do
not count. Two setups sent at the same moment do not see each other: one caller.

Stop rules. The setup refuses after minute 10, the race steps after minute 16; the teardown never refuses for the time. After any
stop, the teardown is the only next send, then the state read. A lost answer of 2 or 7: send the state read, never the file again.
If the teardown refuses, stop and report the rows it names; no delete by hand.

**The hourly erase job (minute 23) and the marked person.** In practice mode the claim takes its dry branch, which never calls the trim
(migration :332 and :358-366): the person is not read. If the job were live, the limit reader answers NULL without a licence (:95-96),
and NULL clears the mark and goes on to the next person (:227-230): nothing is deleted, no row is added. The setup refuses when a live
run was recorded in the last two days.

**What ran.** The pair of sessions ran green and clean on the hosted test database on 2026-12-26, 06:01 UTC, with these files:

| File (`race-4275trim-...`) | md5 that ran | md5 now |
|---|---|---|
| `state-read` | e7dd5b3fb9544d4288a823a37d19ad72 | the same |
| `0-setup-COMMITS` | b935ece6606a9624e4451584c0342e09 | 0f8d77ef60706782448c22b130a5423d: **has not run on a hosted database** |
| `1a-upload-holds` | 3e4369d936d270b231586e851e0fbf2f | the same |
| `1b-trim-skips` | 6549f773a9437a7a655cdee07b60ea61 | the same |
| `2a-trim-holds` | 7722a921695dc0b7d3bef4479fbf6599 | the same |
| `2b-upload-waits` | ad7ff0141e791456a81ca585264cddee | the same |
| `9-teardown-COMMITS` | b7fff0a0a07b7b25bc2bba304a126354 | the same |

The setup was changed after that sitting: the account's four token columns are now written as empty text (they were NULL). Nothing else in
it moved. The next sitting is the first run of the present setup. The sitting is evidence for the test database only.

Offline, `selftest` runs the setup's and the teardown's own conditions and statements in SQLite: 17 cases, 14 mutations, each red on
the cases it must break. It does not test triggers, rights, locks or the catalogue query of the count.

## Apply card notes

- The trim does nothing while the erase job runs dry, and nothing useful before the desktop release that sends trimmed files
  again after the limit is raised: that release goes first.
- Rollback order: this one BEFORE any rollback of 20261221115000, 20261221110000 or 20261221100000. Those look only for later
  versions below 20261222000000 and do not notice this one.
- The plan editor's note ("... lose their oldest online copies after 24 hours ...") is true on a database only when BOTH hold:
  this migration is applied there, AND the erase job runs live there. In practice mode nothing is trimmed. The note goes to
  production only then.
- A rollback does not bring back bytes; rows trimmed meanwhile keep reason `quota_exceeded`.
- After the apply and this folder's post-check: `../backlog-4263-prod/postcheck-20270103100000.sql`, then
  `../backlog-4263-prod/postcheck-final-4275trim.sql` (the state through this version). After a rollback of this version alone
  the matching final is `postcheck-final-4293p2b.sql`.

## Not proven without PostgreSQL

The present setup file (see *What ran*): its changed INSERT.
