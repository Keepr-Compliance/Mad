# BACKLOG-4275: migration 20270103100000, online file copies over a lowered attachment limit (WRITTEN, NOT SENT)

`gen_trim.py` (with `harness_trim.py`) writes every `.sql` here and the migration. Nothing here has run on PostgreSQL.

| File | What |
|---|---|
| `supabase/migrations/20270103100000_backlog_4275_quota_trim.sql` | the migration (one transaction) |
| `apply-20270103100000.sql` | the migration text unchanged, then its ledger row. Commits |
| `rollback-20270103100000.sql` | the claim byte for byte, the new functions and columns dropped. Commits |
| `postcheck-20270103100000.sql` | one read-only SELECT after the apply |
| `harness-4275trim-s0-structure.sql`, `harness-4275trim-controls-1..5.sql` | the staged rolled-back calls |
| `race-4275trim-*.sql` | the two-session files. Not for the staged sitting |

```
python3 -I gen_trim.py            write the files
python3 -I gen_trim.py check      files match, static rules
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

- A person over their limit for 24 hours loses their oldest online copies until they fit. The clock starts at the first
  hourly run that finds them over, restarts when the limit drops again, keeps running when it is raised but they are still
  over, and is cleared when they fit.
- Oldest = the date of the newest message that holds the file (sent, else received, else created). Not the upload time.
- The unit is the blob. Every live row that holds it lets go of it; then it is fenced and the same run erases it.
- The row stays live with its name, type, size and text: no blob, reason `quota_exceeded`, `trimmed_at`, version + 1, a new
  `content_hash`. With the old hash a file sent again would answer `unchanged` and never come back.
- The limit is read strictly (`_cloud_file_trim_limit_mb`): no licence, no plan, or a malformed value deletes nothing.
- Only a live run of the erase job trims, first in its transaction, at most `p_limit` (500) blobs a run.
- A person who fills up at an unchanged limit gets new uploads refused, as before; nothing is deleted.

## ACID

- **Atomic.** The claim is one transaction; the trim is a unit in it (an error undoes the trim only, `trim_errors`), and each
  person is a unit in the trim. A person's rows, blobs and clock change together or not at all.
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
2. `c1` to `c5`, in order. Save every answer in one file; `judge ANSWERS` must print `TRIM controls: OK`.
3. The apply, then the post-check, then the two-session files with their own before-note.

Outside minutes 20 to 26 (the erase job runs at 23). Limits in every call: statement 25 s, transaction 30 s, lock 3 s; no new
unit after 20 s. If a call skips a unit for time, split it (a new file, a new md5).

## Locks

| File | Table-level lock |
|---|---|
| `harness-*` (all six), `apply-*`, `rollback-*` | **yes**: ACCESS EXCLUSIVE on `cloud_message_files` and `cloud_autosave_settings` (ALTER TABLE). In a harness call each unit holds both until it is undone, and the units run back to back |
| `postcheck-*` | no |
| `race-*` | no: one settings row, for up to 12 s in 1a and 2a |

`cloud_autosave_settings` is read by every Keepr Cloud call: the desktop's state read and saves wait while a harness call
runs. Estimates are reasoned from the 4275 kits' measured units, not measured here. Each unit reports the modes held (`I_locks`).

Cost to watch as people are added: each live run resolves the limit of every person who has a file, one by one.

## New mechanisms (for the before-note)

1. **The erase job's claim called live**, as service_role, about 20 times a unit with `p_row_limit` 1, inside units only and
   undone. No byte is removed: the Storage step belongs to the Edge Function, which is never called.
2. `storage.objects` rows inserted as authenticated through the INSERT policies (no bytes), as in the 4275 f3 calls.
3. The default of the attachment-limit key (`feature_definitions.default_value`) set to 1 inside one check, undone: without it
   the forgiving reader's 5120 MB would hide a trim that uses it.
4. Two product functions replaced by raising copies inside two checks, undone.

## Checks (25 per unit) and mutants

`T_applied`, `T_live`, `C_acl_exact`, `C_columns`, `C_caller`, `C_seed`, `C_wait` (first run marks; 23:59:59 waits; 24:00:00
trims), `C_restart`, `C_clock`, `C_oldest`, `C_row_state`, `C_fenced_same_run`, `C_owner`, `C_second_run`, `C_shared`, `C_edge`
(exactly at the limit; one byte over), `C_cap`, `C_dry`, `C_error`, `C_person_error`, `C_strict` (six uncertain limits, then a
certain one that does trim), `C_resend`, `C_rerun_refused`, `C_rb_runs`, `C_rb_restored`.

| Mutant | Must red |
|---|---|
| M_count_fenced (blobs on their way out still counted) | C_second_run |
| M_limit_fallback (the forgiving limit) | C_strict |
| M_hash_kept | C_resend, C_row_state |
| M_by_upload_time | C_oldest |
| M_one_row (one row of a shared blob) | C_shared |
| M_no_wait / M_no_restart | C_wait / C_restart |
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
until it fits", with the limit at every partial sum and one byte either side; five wrong queries must differ. It does not test
PostgreSQL syntax, locks, the clock or the grants.

## Apply card notes

- The trim does nothing while the erase job runs dry, and nothing useful before the desktop release that sends trimmed files
  again after the limit is raised: that release goes first.
- Rollback order: this one BEFORE any rollback of 20261221115000, 20261221110000 or 20261221100000. Those look only for later
  versions below 20261222000000 and do not notice this one.
- A rollback does not bring back bytes; rows trimmed meanwhile keep reason `quota_exceeded`.
- After the apply and this folder's post-check: `../backlog-4263-prod/postcheck-20270103100000.sql`, then
  `../backlog-4263-prod/postcheck-final-4275trim.sql` (the state through this version). After a rollback of this version alone
  the matching final is `postcheck-final-4293p2b.sql`.

## Not proven without PostgreSQL

Everything that runs: the syntax, the pre- and post-check, every check and mutant, the locks and the timings.
