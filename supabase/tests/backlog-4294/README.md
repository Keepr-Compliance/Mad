# BACKLOG-4294 phase 1 kit: history of deal details and people (off by default)

`gen.py` writes the migration `supabase/migrations/20270106100000_backlog_4294_deal_history.sql` and every `.sql` file here
from `migration.py` (the texts) and `harness.py` (the calls and mutations). Do not hand-edit them.

**State.** The seven rolled-back calls ran on the hosted test database on 2026-12-26, from commit 0ab3a0af8: 59 units (7 clean, 52
mutations), every file judged on its own and all together, green on first contact; the database was as before afterwards. The
slowest unit took 1637 ms, in c2. 11 times that is 18.0 s against the 20 s rule below: there is room, but not much. So a re-send
after any change of a text measures again, and c2 is split if it is over. Not run there: the two-session files, `variant.py`.

| File | What it is |
|---|---|
| `payloads.json` | what the desktop's real projection sends; written with `UPDATE_4294_PAYLOADS=1` and checked by `electron/services/cloudSync/__tests__/cloudSyncDealParts-4294.test.ts` |
| `../../contracts/cloud-deal-parts-v1.json` | which stored fields change together (a part) |
| `harness-4294-*.sql` | the seven rolled-back calls |
| `race-4294-*.sql`, `race.py` | the two-session files with their committed fixture (not part of the sitting), and what writes and judges them |
| `race-answers-sample.txt` | the ten answers of a local PostgreSQL 18 |
| `apply-`, `postcheck-`, `rollback-20270106100000.sql` | apply, read-only check after it, undo |
| `scope.py` | the collision scan that `check` runs |
| `variant.py` | makes the change for a "no" to question 3 |
| `answers/` | the answers as the sender saves them |

## What the migration does

- A switch, `cloud_release_switches.deal_history`, false. While it is false, answers and stored rows are what they were.
- While it is true, saving a deal or person again keeps the earlier value of each changed part in `cloud_deal_history`, and
  `part_meta` on the row counts the revisions. Nothing is merged or refused, and the desktop's answers stay the same.
- Nothing reads the history yet. No screen, function or API role can see it.
- A person whose details become withheld loses the stored identity values at once, whatever the switch says: on this deal and on
  every other deal of the owner with the same contact (`local_contact_id`), deals the person was removed from included, because
  the desktop sends only people who are still on a deal.
- **Withheld rule:** a contact is withheld for the owner from a save that says so, on any deal, until a later save of the same
  contact says otherwise; removing a person changes nothing. A copy made while the contact is withheld is masked from the start.
  A removed row still counts as withheld, and never as the proof that it is over (a removal writes `updated_at` too), so in doubt
  the values stay hidden. People without a `local_contact_id` are never taken for one another; the desktop always sends one.
  Limit: when the contact is on no live deal at the moment the link to Google Contacts appears, nothing is sent, and the copy of
  the removal stays until its 30 days are over. The restore rule below covers that case.
- **Restore rule:** a removed person's name, company, emails and phones come back only from a save by the collecting computer that
  says the person is not withheld; never from the history alone. In this phase that save is the only way back. A later phase that
  lets someone restore a person elsewhere must bring the person back without those four until that save arrives.
- **Rule for later, `updated_at`:** "a later save" is read from `cloud_deal_parties.updated_at`. Today only the collecting
  computer's save and a removal write it. An edit made anywhere else must not write that column, or a column of its own must be
  added and read here first; otherwise the edit of a role or a note would end the hiding of a withheld contact.
- The history of a deal goes with the deal (ON DELETE CASCADE): turning Keepr Cloud off and "delete for good" erase it.
- Daily at 04:13 UTC (`cloud-deal-history-purge`): copies of removed people after 30 days; every row of a person removed more
  than 30 days ago; other rows after 30 days, except the last 50 of a deal or person (the todo history's rule: migration
  20261118110000, lines 1323 to 1326). So the last 50 changes of a deal or person that is still there never expire by age.
  Each delete takes its rows in id order and leaves a row another session holds for the next day.

## Parts of a person

`name`, `company`, `emails` and `phones` are four parts, each with its own revision and history rows, because the latest change
wins per field. `contact` is the fifth: what only the computer sets (contact id, source, deleted, reason, withheld). All five are
hidden and erased together when a person's details become withheld.

## This phase records, it does not arbitrate

Nothing here decides by time: only the collecting computer writes. The two clocks kept are named for what they are:
- `received_at` (in `part_meta` and in the history): the server's clock when the save arrived.
- `source_updated_at` (history only): the computer's clock for the last change of the whole row, any field; NULL for people,
  whose rows are sent without it.

Neither is the time a field was edited. A later phase that has to pick the latest of two edits must store that time itself.

## Revisions, and the switch turned off and on

While `deal_history` is off nothing is counted and no row differs from today. So that a revision given out earlier can never
pass as current afterwards, `part_meta._row` holds `version` (the row's own version up to which revisions were counted; it
rises on every save, switch on or off) and `floor`.

- Current revision of a part = the greater of its `rev` (absent: 1) and `floor`, **only while `_row.version` equals the row's
  version**. Otherwise, and when `_row` is absent, it is unknown: no base revision may be accepted as current.
- Saved while off: the versions differ, so every revision of that row is unknown. Not saved while off: the values did not
  change, and the revisions stay valid.
- The first save after it is on again raises `floor` above every revision that row ever had, for every part.

A row has no `_row` until its first save after `deal_history` is on (a new row: its second save). A later phase that hands out
revisions must write it first for such a row.

**Rule for later:** a switch that lets deals or people be edited elsewhere (`deal_edits`) must require `deal_history`, because
revisions are counted only while it is on.

`outcome` also allows `lost` (an edit that did not win) and `held` (a value sent back from a deal that may not change); nothing
writes them yet. `added` is allowed for later phases; phase 1 never writes it. They are allowed now because adding one later means replacing the CHECK (the whole table is read again under an
exclusive lock) whose value list the cumulative production post-check holds as a must. An operation id is NOT here: a nullable
column can be added later without rewriting the table.

## If this version is no longer the newest

The version comes from the block 20270106 reserved for this item. The pre-check refuses when 20270106100000 **or any later
version** is in the ledger. If another block's migration reaches the test database first, renumber this one above every applied
version before it is applied anywhere: change `V` and `RANGE_END` in `migration.py`, the path in the jest suite and in
`broker-portal/__tests__/migrations/apply-wrappers-4263.test.ts`, delete the old files, run `gen.py`, and send s0 to c6 again.

## Question 3, answered yes

**Decided by the owner on 2026-12-26 (decision 2 = A): the copy of a removed person stays 30 days. The migration stays as built.**
The two noes below were not taken; they are kept as written in case the question comes back before the migration is applied
anywhere. After that, a change needs a new migration.

Question 3: may a removed person's details stay online for 30 days, so that a removal can be undone? This is built as yes, in
one piece marked `REMOVED-PERSON` in the migration. **What is kept as built, with the switch on:** the copy made at the removal,
and the earlier values of that person (an old phone number, an old note); both go 30 days after the removal.

### If the answer to question 3 is no

There are two different noes. `variant.py` makes either change to the kit's sources; it stops when a place does not match exactly
once. Only before the migration is applied anywhere:

1. `python3 -I variant.py copy` or `python3 -I variant.py trace`, then `gen.py`, `gen.py check`, `gen.py selftest`. To try it
   first, give it a folder that holds a copy of the repository's `supabase` folder: `variant.py copy <folder>`.
2. By hand: this README (this section, the bullets that speak of the copy, the call table), and the md5s in the tracker.
3. The jest suites that read the kit, then send s0 to c6 again.

Both were run on a copy when this was written: files written, `check` and `selftest` green. Neither has run on PostgreSQL.

#### "No copy" (`copy`): no values are kept at the removal; earlier values stay up to 30 days after it

- `cloud_tombstone` stays replaced. The history says that the person was removed, and when, with no value (`old_value` NULL). The
  revisions go on being counted, so nothing else about them changes.
- The mask for a withheld contact and the erase of copies go: they had only copies to act on. The erase of changed values stays.
- Checks that go: `C_withheld_then_removed`, `C_withheld_gone`, `C_withheld_third_deal`, `C_withheld_lifted`, `C_null_contact`.
  `C_removed_copy` then asks for a row without values. `C_removed_row_cleared` with `M_removed_not_cleared` stays.
- Mutations that go, because nothing is left for them to turn red: `M_copy_after_clear`, `M_withheld_copy_kept`,
  `M_withheld_copy_this_deal`, `M_withheld_elsewhere_ignored`, `M_withheld_live_only`, `M_withheld_never_lifts`,
  `M_lifted_by_removal`, `M_null_contact_masked`, `M_null_contact_erased`, `M_restore_from_copy`. `C_restore_withheld` is then
  turned red by `M_withheld_kept`.

#### "No trace" (`trace`): neither the copy nor any earlier value of a removed person

- All of the above, and the marked block first deletes the history of that person on that deal, whatever the switch says. With the
  switch on, what is left is one row that says a person was removed, and when; it names nobody, and goes after 30 days.
- The same contact's values on deals it is still on are not affected.
- New: `C_removed_no_trace` (it replaces `C_removed_copy`), turned red by `M_trace_kept` and `M_no_copy`. `C_restore_withheld` goes:
  nothing is kept that a restore could read. `C_withheld_other_deal` then uses a second deal the contact is still on.

## Controls

| Order | File | Units |
|---|---|---|
| 1 | `harness-4294-s0-structure.sql` | clean, 1 mutation |
| 2 | `harness-4294-controls-1.sql` | clean, 10 mutations (deals, answers) |
| 3 | `harness-4294-controls-2.sql` | clean, 9 mutations (people, erasure) |
| 4 | `harness-4294-controls-3.sql` | clean, 10 mutations (purge, access, rollback) |
| 5 | `harness-4294-controls-4.sql` | clean, 6 mutations (parts of a person, revisions) |
| 6 | `harness-4294-controls-5.sql` | clean, 6 mutations (removals counted, outcomes, the id sequence, first saves) |
| 7 | `harness-4294-controls-6.sql` | clean, 10 mutations (one contact on several deals, restore) |

For the hosted test database only: every file refuses elsewhere. Each is one call ending in `RAISE EXCEPTION 'CONTROLS-ANSWER
<json>'`, so nothing persists. Limits: 25 s per statement (all units of a call are one statement), lock_timeout 3 s.

1. `python3 -I supabase/tests/backlog-4294/gen.py check`, then `gen.py sends` for the md5 of every file.
2. Send s0 and save the answer as received. `gen.py judge answers.txt s0` must print `s0: structure OK`. Otherwise stop.
3. s0 prints `unit_ms`. If 11 times its slowest unit (no call has more than 11 units) is over 20 s, do not send c1 to c6 as they
   are. s0 has only 2 units: read `unit_ms` of c1 as well, and go on only if 11 times the slowest unit seen so far is under 20 s.
4. Send c1 to c6 one at a time, all answers in one file. After each, `gen.py judge answers.txt cN` for that call alone; after the
   last, `gen.py judge answers.txt` must exit 0. (Before all are in, that form prints `cN: no answer` for the missing ones.)

**Is each mutation in effect?** Every unit answers `units.<name>.live`, read from the database after its statements ran: the md5 of
the five live function bodies, what the API roles may do with the table (`table`), its id sequence (`sequence`) and the internal
functions (`execute`), the `delete_rule` of the link to the deal, the `outcomes` CHECK, and the md5 of the `rollback` the unit
runs. The judge computes from the mutation's own text what each of these must be, and refuses any other value; when it is the
committed one it says `THE MUTATION IS NOT IN EFFECT`. So a mutation that stays green is either not in effect (the judge says so)
or not seen by its check.

Every call is expected to answer with an error (HTTP 400). HTTP 200 means something was committed: stop and report.

### What was run offline

`gen.py model` ports the five functions to Python, taking its behaviour from the SQL text, so a mutated statement gives a mutated
model. It is not PostgreSQL. `selftest` fails unless the committed text is green and each mutation turns its named checks red.

| Checks | Mutation run offline |
|---|---|
| `C_off_same`, `C_off_no_history`, `C_on_same`, all `C_deal_*`, `C_people_*`, `C_removed_*`, `C_restored_*`, `C_withheld_*`, `C_purge_*`, `C_owner_guard`, `C_phone_alone`, `C_no_false_gap`, `C_gap_*`, `C_never_added`, `C_restore_withheld`, `C_null_contact` | yes, red |
| `C_outcomes`, `C_no_api_role`, `C_turn_off_erases`, `C_delete_for_good_erases`, `C_rb_refuses_on`, `C_rb_refuses_rows` | no: **decided only on the database** (run there on 2026-12-26: green, each mutation red) |
| the purge's id order with SKIP LOCKED, and the erase's id order | text rules only (one planted, red); that no deadlock is left is **database only**, no two-session file is written for it |
| the lock order | the text rule in `check` was run (red); the deadlock itself is decided only by the two-session files |

`check` also reads every PL/pgSQL body (`scope.py`): no variable or parameter may carry the name of a table alias, or of an
unqualified column of a table that its statement reads. Only a real run shows such a fault otherwise.

Two things the runs showed:
- A repeated save is kept quiet twice: by the `unchanged` branch and by the comparison. Removing either one alone leaves
  `C_deal_repeat_none` green, so `M_repeat_writes` removes both.
- The withheld erasure asks for the owner twice (the history row and the person's row). Either one alone keeps another owner's
  rows, so `M_withheld_any_owner` removes both.

### Checks without their own mutation

`T_applied` and `T_script_ran` prove the unit ran at all; `live` proves what it ran on. `C_rerun_refused` and `C_rb_runs` go through the pre-checks and
post-checks written into the migration and the rollback.

## Locks and tables written

Everything below is rolled back. The two-session files are listed on their own, under "Two sessions"; of the tables named there only
`mcp_call_log` is not in this list.

- **Table locks, per unit:** the migration's ALTER TABLEs take ACCESS EXCLUSIVE on `cloud_release_switches`, `cloud_deals` and
  `cloud_deal_parties` until the unit is undone. During that time every Keepr Cloud save and every AI-app or web read of deals on
  that database waits. Nothing is rewritten or scanned. Measured on 2026-12-26: whole units of up to
  1.6 s and calls of 2.6 to 11.7 s, with short gaps between units; the locks are held for less than the unit.
- `auth.users` gets only row writes (the fixture people). No table lock on it.
- Row locks for the whole call: the row of `mcp_settings`, and the shared `mcp_rate_counters` row of app registrations.
- Inserted, updated or deleted by the calls themselves: `auth.users`, `users`, `organizations`, `organization_plans`,
  `organization_members`, `mcp_settings`, `mcp_rate_counters`, `cloud_release_switches`, `cloud_deal_parties`, `cloud_deal_history`.
- Named in the embedded function texts (written only through those functions): `cloud_deals`, `cloud_messages`,
  `cloud_message_links`, `cloud_message_files`.
- Through other product functions: `mcp_oauth_clients`, `member_addons`, `cloud_autosave_settings`, `cloud_todo_feed_head`,
  `cloud_todo_history`, `cloud_todo_ops`, `cloud_removed_installs`, `cloud_off_purges`, `cloud_file_purges`, `cloud_blobs`.
- `cron.job` (one row per unit) and `supabase_migrations.schema_migrations` (a DELETE of 0 rows by the rollback).

A real apply holds the same three table locks once, until its commit.

## Apply

Read the ledger first: `apply-20270106100000.sql` refuses when 20270106100000 or any later version is in it. Send the file as ONE
call: it holds no BEGIN or COMMIT, so only one call makes it one transaction. Then, in this order:

1. `postcheck-20270106100000.sql` of this folder: `all_ok` true, `failed` empty.
2. The cumulative files (last section), before any other migration.
3. Read the live switch and the table; the post-check files read only the column and its default:
   `SELECT w.deal_history FROM public.cloud_release_switches w;` must be `false`, and
   `SELECT count(*) FROM public.cloud_deal_history;` must be 0.

## Two sessions

These files show that saving a person and sending a todo change for the same deal do not deadlock. **They must run before the switch
is turned on.** They need the migration applied, a committed deal, two sessions and their own before-note. The database holds no deal
of its own, so the setup brings one and the teardown takes it away.

**What each pair shows.** `a` with `b`: two saves of a person around a waiting todo change; `b` waits and goes on. That pair alone
cannot show a wrong lock order, whatever the note in its header says: a people function that takes the todo head after the deal takes
it in `a`'s first save already, `b` then waits holding nothing, and both answer as if all were well (seen on a local PostgreSQL 18).
`2a` with `b` can: it holds only the deal, as the people functions do first, until `b` holds the head and waits; then it saves.
`3a` with `b` is the proof: the same steps with a people function that takes the head after the deal must end in a deadlock.

### Send list

Session A and session B are two connections. One call per file. A waits for its own answer before its next file.

| Step | Session | File | Must answer |
|---|---|---|---|
| 1 | A | `race-4294-state-read.sql` | HTTP 400 `RACE-STATE-ANSWER`: `clean` true, `rows` {}, `deal_history` false, `race_accounts` [], `unread` [], `census_s` 3 or less. Keep `counts`. Anything else: stop here |
| 2 | A, minute 0 to 10 | `race-4294-0-setup-COMMITS.sql` | HTTP 200, `race: setup done`: nine tables one row more than in step 1 |
| 3 | A | `race-4294-a-people.sql` | HTTP 400 `RACE-A-ANSWER`: `t` ok, `first` and `second` applied, `history_rows` 2 |
| 4 | B, 2 s after 3 was sent | `race-4294-b-todo.sql` | HTTP 400 `RACE-B-ANSWER`: `t` ok, `status` not_found, `waited_s` about 4 |
| 5 | A, after 3 and 4 answered | `race-4294-2a-people-waited-for.sql` | HTTP 400 `RACE-2A-ANSWER`: `t` ok, `saved` applied, `someone_waited` true |
| 6 | B, 2 s after 5 was sent | `race-4294-b-todo.sql` | as step 4 |
| 7 | A, after 5 and 6 answered | `race-4294-3a-wrong-order.sql` | HTTP 400 `RACE-3A-ANSWER`: `t` **40P01**, `someone_waited` true |
| 8 | B, 2 s after 7 was sent | `race-4294-b-todo.sql` | `t` ok, not_found, `waited_s` about 5. Or `t` 40P01 here and ok in 7: which side is stopped is PostgreSQL's choice |
| 9 | A, always, before minute 18 | `race-4294-9-teardown-COMMITS.sql` | HTTP 200, `race: teardown done`: the `counts` of step 1 |
| 10 | A | `race-4294-state-read.sql` | as step 1, with the same `counts` (`census_s` may differ) |

`gen.py race` also compares the row totals of every table the setup writes: step 10 must equal step 1. Run `gen.py race <answers>` with the ten answers in one file, in this order, as the sender or the SQL tool wrote them. `race-answers-sample.txt` is what a local PostgreSQL 18
answered; the selftest plants every fault in it.

**What a deadlock looks like:** SQLSTATE `40P01` as the value of `t` in one of the two answers, about 1 s after `2a` or `3a` starts its
save. In steps 3 to 6 it means the real lock order is wrong: teardown, state read, report; the switch stays off. In steps 7 and 8 exactly
one is required: none means the pair is blind. `someone_waited` false: `b` came too late; send both files of that pair again.

**Stop rules.** The setup counts the fixed ids twice and the teardown three times, each file within 25 s; the setup therefore refuses when one
count takes more than 3 s. Step 1 says how long one takes (`census_s`); the judge refuses more than 3 as well. The setup also refuses after minute 10 and in the hour of 04:13 UTC; `2a` and `3a` refuse after minute 16; the teardown never
refuses for the time. After any stop once step 2 was sent: the teardown, the state read, nothing else. Lost answer of 2 or 9: the state
read, never the same file again. A teardown that refuses changes nothing: report what it names, delete nothing by hand. One sitting at a
time: the invented account of every two-session fixture is `race-<kit>@example.test`, and each setup refuses while any such account is
there, its own included, and names it. Other `@example.test` accounts are left alone and do not stop it.

**Nobody saves from a desktop during the sitting.** `a` and `b` take the first live deal of an active computer they find and, unlike `2a` and
`3a`, do not check that it is the fixture's. That is why the setup requires `cloud_deals` to be empty, and why no desktop may be signed in to
the test database from step 1 to step 10: a deal saved in between could be picked. Nothing of it would be stored, but it would be held for
about 6 s.

**What the pairs do not show.** They prove the lock order of `cloud_upsert_parties` only. `cloud_tombstone` (removing a person), replaced by
the same migration, is in no pair: that it takes the deal, then the person, and never the todo head is known from reading its text, not from
a run.

A pair sent again because `someone_waited` was false: leave its first try out of the answers file; the judge wants exactly ten answers.

### Sitting of 2026-12-26, hosted test database: green

Files at commit `e5c2a35af`, 05:01:19 to 05:01:44 UTC. `gen.py race`: `BACKLOG-4294 two sessions: OK`. No pair was sent twice.

| Step | Answer |
|---|---|
| 1 state read | clean true, `rows` {}, `deal_history` false, `race_accounts` [], `unread` [], `census_s` 0.07 |
| 2 setup | setup done; nine tables one row more |
| 3 `a` | ok, applied, applied, `history_rows` 2 |
| 4 `b` | ok, not_found, waited 4.1 s |
| 5 `2a` | ok, applied, `someone_waited` true, body 32b58461 (the function as applied) |
| 6 `b` | ok, not_found, waited 4.0 s |
| 7 `3a` | 40P01 after 1.0 s, `someone_waited` true, body 8440b8d2 (the wrong order) |
| 8 `b` | ok, not_found, waited 5.1 s |
| 9 teardown | teardown done; every count as in step 1 |
| 10 state read | as step 1, every count equal, `census_s` 0.07 |

The state read was sent once more, ten seconds before step 1; on that first call the count took 1.44 s.

**Follow-up for the next time the fixture is regenerated:** the setup leaves `confirmation_token`, `recovery_token`, `email_change_token_new` and
`email_change` of the invented account NULL; write empty strings, which the auth service's account list expects. Not changed now: it would
change the setup file after its green run.

### What the setup writes

Counted before and after, every table of `public` and `auth`, on a local PostgreSQL 18 replayed from the migrations with stubs for the
tables and helpers no migration creates: these nine tables, one row each, and no other. Not verified: what exists only on the hosted
database. Its own triggers on these tables would show as a refusal of the setup when they write one of the fixed ids, not otherwise.

| Table | Written by | Removed by |
|---|---|---|
| `auth.users`, `organizations`, `organization_plans`, `organization_members` | the setup, with triggers off | the teardown, by fixed id and by address, slug or owner |
| `member_addons` | `assign_member_addon` (the licence) | the teardown |
| `cloud_autosave_settings` | `set_my_cloud_autosave` and `cloud_claim_install` (Keepr Cloud on, the active computer) | the teardown, after the turn-off |
| `cloud_todo_feed_head`, `cloud_deals` | `cloud_upsert_deal` | the turn-off |
| `cloud_deal_parties` | `cloud_upsert_parties` | the turn-off, with its deal |

The teardown writes one row in `cloud_deal_history`, so that the turn-off has a history to erase, and checks that it is gone. The turn-off
itself writes one row in `mcp_call_log` (`cloud_off`), which the teardown removes. Before it deletes anything it counts the five fixed ids in
every uuid column of `public`, in `auth.users.id` and in every column of any other schema with a foreign key to `auth.users`, `users`,
`organizations`, `organization_members` or `organization_plans`, and refuses on any row it does not expect;
each delete must hit exactly one row. The person, organization, membership, plan row and computer have fixed ids; the deal, the person on
it and the add-on get theirs from the product's functions and are found by their owner. Sequences stay advanced.

### Locks

| File | Locks |
|---|---|
| state read | none beyond reading; reads every table of `public` that has a uuid column |
| setup, teardown | the rows they write; the same reading |
| `a`, `2a`, `3a` | for about 6 s the one row of `cloud_release_switches` (reading goes on, changing a switch waits) and the fixture's deal. `3a` also the catalog row of `cloud_upsert_parties`; its function is never committed |
| `b` | the fixture's todo head |

No table-level exclusive lock in any of them.

### Scheduled jobs while the fixture is there

Inside the window (minute 0 to 18):

- **Every five minutes:** expired support sessions (20260308_cleanup_expired_impersonation_sessions.sql:24, `impersonation_sessions`) and
  unclaimed expired token claims (20260412_create_token_claims.sql:89, `token_claims`): the fixture has no row in either.
- **Minute 17:** expired support attachments (20260802:262): the fixture has none.

Outside it, should the fixture stay longer:

- **Attachment erase, minute 23** (practice mode; 20270103100000:296): counts messages, files and blobs, of which the fixture has none, and
  lists people with messages from another computer (:457-462), so not this one; since 20270108100000 (:305) its step per person does nothing.
- **History purge, 04:13 UTC** (20270106100000:237, :244, :251): deletes history rows older than 30 days; the fixture never has a committed
  one. The setup refuses in that hour all the same.
- **Todo purge, 04:37 UTC** (20261118110000:2531, body from :1261): works on removed or old rows only.
- Minutes 23 and 41, 03:41, 03:53 and 04:17 UTC: old audit rows, submissions, message read marks, unused app registrations and pilot reports.
  The fixture has none of these except the audit row the teardown removes itself.

## Rollback

`rollback-20270106100000.sql` puts the three functions back byte for byte and drops the rest. It refuses while the switch is on,
and while history rows exist unless their exact number is acknowledged in the same call:
`SET LOCAL keepr.rollback_4294_ack_history_rows = '<n>';`. The rows are lost, on purpose: a copy set aside would keep people's
details where turning Keepr Cloud off could not erase them.

**Run it only while 20270106100000 is the highest version in the ledger: read the ledger first.** The file itself refuses later
versions only up to 20270106190000. A later migration would not stop it, and the apply file could then never fill the gap, because
it refuses any later version.

## Not in this kit

The release list and any desktop change.

The cumulative stage is in `../backlog-4263-prod/`: after the apply and this folder's post-check, `postcheck-20270106100000.sql`, then
`postcheck-final-4294p1.sql` (the state through this version). After a rollback of this version alone the matching final is
`postcheck-final-4297p2.sql`. If the migration text changes before its first apply (`variant.py`), run that folder's `gen.py`, then
`../backlog-4271-m2/gen.py`, then `../backlog-4263-sync2-t/gen.py`.
