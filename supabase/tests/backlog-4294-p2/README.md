# BACKLOG-4294 phase 2 kit: a move keeps the messages

`gen.py` writes the migration `supabase/migrations/20270108100000_backlog_4294_move_keeps_messages.sql` and every `.sql` file
here, from `migration.py` (the texts) and `harness.py` (the calls and mutations). Do not hand-edit them.

**State.** Tracker rows are in pm_comments on BACKLOG-4294.

| When (UTC) | On the hosted test database | Result |
|---|---|---|
| 2026-12-26 00:42 | the five calls, rolled back; ledger ending 20270105100000 | `BACKLOG-4294 phase 2 controls: OK` (6e1a5d24) |
| 2026-12-26 03:32 | the same five files; ledger ending 20270106100000 | OK; 43 units, 1,553 fields, no difference from the first (3754c041) |
| 2026-12-26 03:37 | `apply-20270108100000.sql`, one send | applied; the four reads under "After an apply" as expected (c2d8ba4c) |

The migration text is **frozen** at md5 480d00dc0b1474153d6ae469cbc210ad: no byte of it changes any more. It is not applied in production.

**The calls are sent BEFORE the apply, never after.** Once 20270108100000 is in a ledger, the fixture and the migration's pre-check
refuse, on any database. On the test database they can no longer be sent.

A first version of the calls (e9cd7b325, 2026-12-25) had four control lines that did not prove what they named; see "Two barriers".

## What the migration does

After "Use this computer instead", the emails and texts saved from the earlier computer stay online and stay readable. A move
changes which computer saves, and nothing else.

| Function | Before | After |
|---|---|---|
| `_mcp_r_list_deal_messages` | leaves out messages of a computer that is not the active one, `messages_hidden` true | answers them; `messages_hidden` stays in the answer and is always false |
| `_mcp_r_get_message` | answers not_found for them | answers them |
| `cloud_blob_erase_scrub` | clears and removes them, one batch per call | reads and writes nothing; always answers `not_applicable` |

Same signatures, owners, settings and grants (the two readers: owner `mcp_reader`, EXECUTE `postgres`; the erase step: owner
`postgres`, EXECUTE `service_role`). No table, column, switch or data change, and no switch to turn this off: for the erase
step, "off" would mean "removes messages".

Not changed: which computer may save; `cloud_blob_erase_claim` (it still lists people, and each listed person is now one call
that does nothing; its present body is that of 20270103100000, which lists people the same way); the removal
of rows removed for another reason; turning Keepr Cloud off. No edge function is deployed: the job already ends a person's
round on `not_applicable` (`supabase/functions/cloud-blob-erase/handler.ts:260-267`, checked by `gen.py check`).

## Order of versions

The pre-check needs 20270102100000 in the ledger and refuses when 20270108100000 **or any later version** is there. The version is
applied on the test database, so it is not renumbered: on any other database it goes in before every later version, and after
20270103100000, 20270105100000 and 20270106100000, whose own pre-checks refuse once it is there.

The read-only post-check and the calls hold the exact list of functions that name the active computer (`NAMES_ACTIVE`). If a
migration that lands earlier adds one more, they go red: read the new function, then add its name. The migration itself checks
only that no reader and not the erase step names it.

## If the erase claim changes again

`harness-4294p2-controls-3-job.sql` carries the text of `cloud_blob_erase_claim`, taken from the last migration that writes it. A merge
that brings a newer one makes `gen.py check` say that this file differs: run `gen.py`, read what the new claim does, and take the new
md5. The migration itself does not depend on the claim.

## Controls

| Order | File | Units |
|---|---|---|
| 1 | `harness-4294p2-s0-structure.sql` | clean, 1 mutation |
| 2 | `harness-4294p2-controls-1.sql` | clean, 9 mutations (the filters, the flag, the web pages) |
| 3 | `harness-4294p2-controls-2.sql` | clean, 13 mutations (the two barriers between people, removed rows, no licence) |
| 4 | `harness-4294p2-controls-4.sql` | clean, 12 mutations (the erase step, grants, who may save, refusals) |
| 5 | `harness-4294p2-controls-3-job.sql` | clean, 3 mutations (whole live runs of the erase job, rolled back) |

For the hosted test database only: every file refuses elsewhere. Each is one call ending in `RAISE EXCEPTION 'CONTROLS-ANSWER
<json>'`, so nothing persists. Limits: statement_timeout 25 s, transaction_timeout 30 s, lock_timeout 3 s; no new unit starts
after 20 s (it is recorded as skipped, and the judge fails it).

1. `python3 -I supabase/tests/backlog-4294-p2/gen.py check`, then `gen.py sends` for md5, size and lock class of every file.
2. Send s0 and save the answer as received. `gen.py judge answers.txt s0` must print `s0: structure OK`. Otherwise stop.
3. s0 prints `unit_ms`. If 14 times its slowest unit is over 18 s, do not send the others as they are: split the calls.
4. s0 also prints how many live erase runs are on record there. If any has scrubbed rows, the apply will refuse; if there is any
   at all, the rollback will refuse. The calls themselves set those rows aside (rolled back).
5. Send the other four, one at a time, outside minutes 20 to 26 of the hour (the erase job starts at minute 23), all answers in
   one file. `gen.py judge answers.txt` must exit 0.

Every call is expected to answer with an error (HTTP 400). HTTP 200 means something was committed: stop and report.

### Before sending file 5 (`harness-4294p2-controls-3-job.sql`)

Count the removed rows older than 24 hours on the test database, in one read:

```sql
SELECT (SELECT count(*) FROM public.cloud_messages WHERE removed_at < now() - interval '24 hours') AS messages,
       (SELECT count(*) FROM public.cloud_message_links WHERE removed_at < now() - interval '24 hours') AS links,
       (SELECT count(*) FROM public.cloud_message_files WHERE removed_at < now() - interval '24 hours') AS files;
```

**Stop if any of the three is above 2,000.** Since 20270103100000 the claim first trims people over a lowered attachment limit, so
one more read:

```sql
SELECT (SELECT count(DISTINCT owner_user_id) FROM public.cloud_blobs WHERE uploaded_at IS NOT NULL AND purge_requested_at IS NULL) AS people_with_files,
       (SELECT count(*) FROM public.cloud_autosave_settings WHERE files_over_since IS NOT NULL) AS people_over_limit;
```

**Stop if either is above 0.** The trim looks at each of those people, may lock their settings row until the call ends, and may use
up to 3 s per claim: 12 claims would be 36 s in a call that has 25. The fixture's two people hold 10 bytes each and are not over.

The file checks all of this itself before its first claim, and also that the claim's body is the one its mutations are built from; it
then stops with `FIXTURE ... failed` and has changed nothing. Reading first saves the send.

Why 2,000:

- The file runs the live claim 12 times: 3 per unit, 4 units. Each claim takes up to 20,000 rows of each kind, in id order. Near
  20,000 of one kind the fixture's own row can fall outside the claim, and the call goes red although nothing is wrong. 2,000 is a
  tenth of that.
- Every unit is undone, so every unit locks and deletes the same rows again: at 2,000 of each kind that is up to 4 x 6,000 = 24,000
  row deletes, all rolled back, inside one 25 s statement, with other lanes' rows locked meanwhile. At 20,000 it would be 240,000.
  How long 24,000 take there has not been measured.

Above 2,000: do not raise the limits. Wait until the rows are gone, or run the file's checks on a database with fewer.

### The fixture

Two invented people, each with Keepr Cloud, built with the real writers: claim a computer, save deals and messages, move with
`cloud_claim_install(..., true)`. Both first computers have the same id, as two accounts on one machine do. Written directly,
because nothing can write them today: two file rows with their stored-file rows (uploads are closed), and "a day passes" for rows
that are already removed. In checks only: Keepr Cloud off with rows still there (the state of a large turn-off in progress),
and no computer chosen.

### What was run offline

`gen.py model` cuts the lookups and row picks out of the functions' own text, committed or mutated, and runs them in SQLite on a
copy of the fixture. The steps around them are a port in Python by the author of the SQL, and can share a misunderstanding.
`selftest` fails unless the committed text is green and each mutation turns every check it names red.

**It predicts, it does not prove.** Until 2026-12-25 it had no row security and counted a GRANT by a role that may not grant, and so
showed four reds that the database did not. Both are modelled now; against the saved answers of that day it predicts the exact set of
red checks of all 32 units that kept their mutation.

| Checks | Mutation run offline |
|---|---|
| all `C_list_*`, `C_get_*`, `C_web_*`, `C_ai_*`, `C_owner_*`, `C_row_security`, `C_reader_bound`, `C_removed_*`, `C_off`, `C_no_licence`, `C_no_computer`, `C_rule_off`, `C_scrub_*`, `C_freeze_*`, `C_new_computer_other_deal`, `C_names_active`, `C_grants`, `C_job_keeps`, `C_job_erases_*`, `C_pre_refuses_scrubbed`, `C_rb_refuses_live` | yes, red |
| `T_applied`, `C_rerun_refused`, `C_rb_runs`, `C_job_ran`, `C_delete_copy` | no: decided only on the database |

`C_ai_*` and `C_web_get` offline are the reader's result only; the tool and page functions around it run only on the database.

### Two barriers keep one person's messages from another

1. **The readers' own conditions**: `owner_user_id = v_uid` on the deal, link, message and file.
2. **Row security on the role the readers run as.** Both readers are SECURITY DEFINER and owned by `mcp_reader`, which may not skip row
   security (`20261112170000:32`) and is not the owner of the tables. Each table has one policy that shows this role only the rows of
   `auth.uid()`: `cloud_deals` (`20261112190000:302`, `:337`, TO authenticated, which `mcp_reader` is a member of,
   `20261112170000:33`), `cloud_messages`, `cloud_message_links`, `cloud_message_files` (`20261203100000:167-169`, `:179-186`).
   `20261203110000:986-994` checked exactly these policies when it was applied.

Both take the person from `auth.uid()`: they are two checks of the same identity, not two identities. This migration changes neither
the policies, the role nor the readers' owner.

| Unit | Barrier 1 | Barrier 2 | Must happen |
|---|---|---|---|
| clean | on | on | nothing of the other person is read |
| `M_owner_list`, `M_owner_get` | off | on | still nothing: barrier 2 alone holds |
| `M_no_row_security` | on | off | still nothing: barrier 1 alone holds; `C_row_security` and `C_reader_bound` red |
| `M_owner_list_both`, `M_owner_list_deal_both`, `M_owner_get_both` | off | off | `C_owner_list` / `C_owner_get` red: the other person's deal or message is answered |
| `M_reader_owned_by_postgres` | on | not applied to the reader | `C_reader_bound` red, and the page function refuses to use the reader |

Barrier 2 is taken away with `ALTER ROLE mcp_reader BYPASSRLS` inside the unit, which is undone; it takes no table lock and no other
session sees it. `../backlog-4244/harness.py` did the same on this database. `C_row_security` asks the tables directly as `mcp_reader`,
without any function.

**What the run of 2026-12-26 answered** (other person's rows that exist: 1 deal, 2 messages, 2 links, 1 file):

| Unit | Reader's body md5 | Role skips row security | Other person's messages the role sees | What the readers gave |
|---|---|---|---|---|
| clean | list 2a9eb470, get 3546b576 | false | 0 | not_found, not_found |
| `M_owner_list` | list 24140a1a | false | 0 | not_found |
| `M_owner_get` | get 78d12709 | false | 0 | not_found |
| `M_no_row_security` | as clean | true | 2 | not_found, not_found |
| `M_owner_list_both` | list 24140a1a | true | 2 | the 2 messages |
| `M_owner_list_deal_both` | list 4ab6f1f1 | true | 2 | a page of 0 messages instead of not_found |
| `M_owner_get_both` | get 78d12709 | true | 2 | the body |

So each barrier is enough alone, and the controls go red exactly when both are gone. The fourth line of the first sitting,
`M_reader_callable`, had granted nothing (a GRANT by a role that may not grant is a warning); granted by the owner, EXECUTE on the get
reader reads `["authenticated"]` (clean: `[]`) and `C_grants` is red. The role was read before, after and at the end: it does not skip
row security.

Later option: a mutated reader created by `postgres` already runs outside row security, because that role owns the tables
(`M_reader_owned_by_postgres`). "Both barriers off" could be shown with such a reader and a direct call, without altering a role. Not
done now: it would change call files that have a green run.

One owner condition dropped alone, with barrier 2 off, still does not go red, except the deal lookup of the list: the keys of the
tables make the owner of a message, its link and its deal the same person, so the conditions back each other up. A static rule
compares every marked condition of both readers with the body they replace, so losing any single one fails `gen.py check`.

### What a unit must show

- `_state`: the body md5, owner and API grants of the seven functions a mutation can touch, the one-computer switch, whether the
  readers' role skips row security, and the md5 of the migration and rollback statements the unit ran. The judge computes the same
  from the texts and requires equality. A unit that finds what the clean unit finds is `THE MUTATION DID NOT APPLY`.
- A reason: each named check carries a piece of the FAIL text that shows it went red for the named reason. Any other text is a problem.
- What must stay green, where the point is that something still holds.
- `_cross` (all calls but the job call): what the two readers gave for the other person's deal and message, how many rows that person
  has, and how many the readers' role sees. The judge computes each field for each unit from the unit's own statements and the
  fixture (`model.py`, `expected_cross`) and requires equality.

A mutation that would change nothing but its own text is refused by `gen.py check` before it is ever sent.

`C_freeze_file` shows less than its name: with the computer rule lifted, the next refusal answers (`feature_off`, uploads are closed).
It proves that the computer rule is what answers, not that the file would have been taken.

### Names that only a database resolves

In PL/pgSQL a variable replaces an SQL name spelled the same: with a variable `w`, `SELECT w.id FROM t w` fails at run time and still
parses. `gen.py check` therefore refuses any variable or parameter that is also a table alias, or a bare column, of a statement in
the same body (`collide.py`; every DO block and PL/pgSQL function of every file, and of the migration text the calls store).
Five planted collisions prove it red in `selftest`. It does not judge `LANGUAGE sql` bodies or columns of subqueries.

### Checks without their own mutation

`T_applied` and `C_job_ran` prove that the unit ran at all. `C_rerun_refused` and `C_rb_runs` go through the pre-checks and
post-checks written into the migration and the rollback. `C_delete_copy` states what still deletes messages after this change
("Delete them", then "delete for good"); none of the functions it runs is replaced here.

## Locks and tables written

- **The apply:** no table-level lock. It writes the `pg_proc` rows of three functions and the `pg_namespace` row of `public`.
- **The rollback:** SHARE on `cloud_blob_erase_runs` until commit, so that no run starts between its check and its commit.
- **The calls s0, c1, c2, c4** (rolled back): the same SHARE lock, from the rollback under test, for the rest of each unit: a run
  of the erase job that starts meanwhile waits. No other table-level lock.
- **The call c3** (rolled back): no table-level lock, but it runs the erase job's live claim, which is not limited to the fixture:
  it locks and deletes up to 20,000 removed message, link and file rows of every person, and leases up to 500 stored files, until
  the call ends. Rows somebody else holds are skipped. Its trim step can lock the settings row of a person over a lowered limit. No stored object is touched: the job's file step is not part of the call.
- c2 also changes the role `mcp_reader` in four units (undone): the `pg_authid` row, so another ALTER ROLE of it waits; nothing else does.
- Row locks for the whole call: the one row each of `cloud_release_switches`, `mcp_settings` and `mcp_write_settings`; live rows of
  `cloud_blob_erase_runs`; the shared `mcp_rate_counters` row of app registrations.
- Written by the calls themselves: `auth.users`, `users`, `organizations`, `organization_plans`, `organization_members`,
  `cloud_autosave_settings`, `cloud_blobs`, `cloud_messages`, `cloud_message_links`, `cloud_message_files`.
- Named in embedded function texts: `cloud_deals`, `cloud_blob_erase_leases`.
- Through other product functions: `member_addons`, `mcp_oauth_clients`, `mcp_authorization_requests`,
  `mcp_authorization_codes`, `mcp_connections`, `mcp_tokens`, `mcp_call_log`, `mcp_message_reads`, `cloud_computer_moves`,
  `cloud_computer_move_notices`, `cloud_removed_installs`, `cloud_todo_feed_head`, `cloud_todo_history`, `cloud_file_purges`.
- `supabase_migrations.schema_migrations`: a DELETE of 0 rows by the rollback.

## After an apply: what to read, in this order

One send of `apply-20270108100000.sql`; a second send is refused by the pre-check and changes nothing. If the answer is lost, read the
ledger once before anything else. Then, all read-only:

1. `postcheck-20270108100000.sql` in this folder: one row, `all_ok` true, 26 checks, `failed` {}. Bodies, owners, grants, the exact list
   of functions that name the active computer, the ledger row.
2. `../backlog-4263-prod/postcheck-20270108100000.sql`: `postcheck` ok, `report_only` empty. The same facts from a second, independent
   file, and who may call the AI functions.
3. `../backlog-4263-prod/postcheck-final-4294p2.sql`: `postcheck` ok, `report_only` equal to what `postcheck-final-4294p1.sql` printed on the
   same database before this version. (On the test database that is one line, about the grants of `submission_checklist_items` for
   service_role; production has to be compared with its own earlier output.) Nothing else moved, the policies and the readers' role
   included. A failure is an error that names the term, not a row.
4. Own reads:
   - the ledger ends at 20270108100000, `backlog_4294_move_keeps_messages`, with one row more than before;
   - the bodies read 2a9eb470 (`_mcp_r_list_deal_messages`), 3546b576 (`_mcp_r_get_message`), 677ecc55 (`cloud_blob_erase_scrub`);
   - `mcp_reader` does not skip row security;
   - 0 live runs in `cloud_blob_erase_runs`, and the job's mode, read as its setting, is a dry run;
   - `cloud_release_switches.deal_history` is what it was before;
   - 0 waiting locks.

A red in step 2 or 3 with step 1 all_ok is a stop, not a reason to roll back: read the term it names first.

## Rollback

`rollback-20270108100000.sql` puts the three functions back byte for byte. It deletes no message. Messages saved from a computer that
is not the active one are then not answered again.

**Only when all three hold:**

1. 20270108100000 is the highest version in the ledger. (The file refuses otherwise.)
2. The erase job's mode has been **read** and is a dry run. The file does not check this: it sees only runs on record, so with the job
   already set live and no live run yet it would pass. The mode is the edge function's setting `CLOUD_BLOB_ERASE_MODE` (live only when it
   is exactly `live`); the newest rows of `cloud_blob_erase_runs` show the mode it last ran in, which is not the same thing. If it is
   live: set it to a dry run, wait for a `dry_run` row newer than the change, then go on.
3. No live run is on record. (The file refuses otherwise.) Such rows are kept for 30 days, and setting the job to a dry run does not
   remove them: after the job has been live, this rollback stays closed for that time.

**After it, the job must stay a dry run for as long as the earlier bodies are in place.** A live run would erase the emails, texts and
files saved from every computer that is not the active one, with the earlier body of `cloud_blob_erase_scrub`.

Send it outside minutes 20 to 26 of the hour. A changed body refuses too.

## Not in this kit

The texts that describe a move (desktop confirm text, move e-mail, AI tool description).

The cumulative stage is in `../backlog-4263-prod/`: after the apply and this folder's post-check, `postcheck-20270108100000.sql`, then
`postcheck-final-4294p2.sql` (the state through this version). After a rollback of this version alone the matching final is
`postcheck-final-4294p1.sql`.
