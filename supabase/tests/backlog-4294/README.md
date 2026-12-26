# BACKLOG-4294 phase 1 kit: history of deal details and people (off by default)

`gen.py` writes the migration `supabase/migrations/20270106100000_backlog_4294_deal_history.sql` and every `.sql` file here
from `migration.py` (the texts) and `harness.py` (the calls and mutations). Do not hand-edit them.

**No PostgreSQL has parsed any of these files yet.** What has run is offline: `gen.py check`, `selftest` and `model`, and the
jest suite below. The first send of s0 is the first time a database reads them.

| File | What it is |
|---|---|
| `payloads.json` | what the desktop's real projection sends; written with `UPDATE_4294_PAYLOADS=1` and checked by `electron/services/cloudSync/__tests__/cloudSyncDealParts-4294.test.ts` |
| `../../contracts/cloud-deal-parts-v1.json` | which stored fields change together (a part) |
| `harness-4294-*.sql` | the six rolled-back calls |
| `race-4294-*.sql` | the two-session files (not part of the sitting) |
| `apply-`, `postcheck-`, `rollback-20270106100000.sql` | apply, read-only check after it, undo |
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
`broker-portal/__tests__/migrations/apply-wrappers-4263.test.ts`, delete the old files, run `gen.py`, and send s0 to c5 again.

## If the answer to question 3 is no

Question 3: may a removed person's details stay online for 30 days, so that a removal can be undone? This is built as yes, in
one piece marked `REMOVED-PERSON` in the migration. There are two different noes. Both are changes to make before the migration
is applied anywhere; the steps are written from reading and have not been run as a whole.

**What is kept as built, with the switch on:** the copy made at the removal, and the earlier values of that person (an old phone
number, an old note); both go 30 days after the removal.

### "No copy": the copy goes, earlier values stay up to 30 days

1. `migration.py`: delete `REMOVED_BLOCK` and the lines that build `NEW_TOMB`, and take `cloud_tombstone` out of `REPLACED`,
   `OLD_MD5` and `NEW`. The function then keeps the body it has today: the block is the only change to it.
2. `migration.py`: delete `PURGE_COPY`, its use in `PURGE`, and `n_copies`.
3. `harness.py`: delete the checks `C_removed_copy`, `C_removed_row_cleared`, `C_removed_repeat_none`, `C_purge_copy` and
   `C_withheld_then_removed`, and the mutations `M_switch_ignored_removed`, `M_copy_after_clear`, `M_no_copy`,
   `M_copy_on_repeat`, `M_removed_not_cleared`, `M_withheld_copy_kept`, `M_withheld_copy_this_deal`,
   `M_withheld_elsewhere_ignored`, `M_restore_from_copy`, `M_purge_no_copy_rule`, `M_purge_no_age` and `M_removal_not_counted`.
   `C_purge_keeps_fresh` then expects 0 copies and needs a mutation of its own (no age in `PURGE:gone`). `C_restored_one_row`
   then expects revision 4: the removal is a save that was not counted, so the next one raises every revision of that person.
   `C_gap_removed` stays.
4. `migration.py`: `ADD_PLUS` (a removal counts one version more) has no use any more.
5. `gen.py`: the static rules that count the marks and the purge's three deletes, and the model's `copy_*` fields.

### "No trace": neither the copy nor any earlier value of a removed person

Steps 2 to 5 as above, but **`cloud_tombstone` stays in the migration**: today's body does not touch the history, so step 1 would
leave the earlier values online for 30 days. Instead the content of `REMOVED_BLOCK` becomes, run whatever the switch says:

`DELETE FROM public.cloud_deal_history h WHERE h.owner_user_id = v_uid AND h.entity = 'party' AND h.entity_id = v_row_id;`

`PURGE:gone` can stay as a safety net. A new check is needed: a person with an earlier value is removed, and no row of that person
is left; its mutation takes the DELETE out. The same contact's values on deals it is still on are not affected.

## Controls

| Order | File | Units |
|---|---|---|
| 1 | `harness-4294-s0-structure.sql` | clean, 1 mutation |
| 2 | `harness-4294-controls-1.sql` | clean, 10 mutations (deals, answers) |
| 3 | `harness-4294-controls-2.sql` | clean, 9 mutations (people, erasure) |
| 4 | `harness-4294-controls-3.sql` | clean, 10 mutations (purge, access, rollback) |
| 5 | `harness-4294-controls-4.sql` | clean, 12 mutations (parts of a person, revisions, outcomes, the id sequence) |
| 6 | `harness-4294-controls-5.sql` | clean, 10 mutations (one contact on several deals, restore) |

For the hosted test database only: every file refuses elsewhere. Each is one call ending in `RAISE EXCEPTION 'CONTROLS-ANSWER
<json>'`, so nothing persists. Limits: 25 s per statement (all units of a call are one statement), lock_timeout 3 s.

1. `python3 -I supabase/tests/backlog-4294/gen.py check`, then `gen.py sends` for the md5 of every file.
2. Send s0 and save the answer as received. `gen.py judge answers.txt s0` must print `s0: structure OK`. Otherwise stop.
3. s0 prints `unit_ms`. If 13 times its slowest unit (c4 has 13 units, the others at most 11) is over 20 s, do not send c1 to c5 as they are.
   s0 has only 2 units: read `unit_ms` of c1 as well, and send c4 only if 13 times the slowest unit seen so far is under 20 s.
4. Send c1, c2, c3, c4, c5 one at a time, all answers in one file. `gen.py judge answers.txt` must exit 0.

Every call is expected to answer with an error (HTTP 400). HTTP 200 means something was committed: stop and report.

### What was run offline

`gen.py model` ports the five functions to Python, taking its behaviour from the SQL text, so a mutated statement gives a mutated
model. It is not PostgreSQL. `selftest` fails unless the committed text is green and each mutation turns its named checks red.

| Checks | Mutation run offline |
|---|---|
| `C_off_same`, `C_off_no_history`, `C_on_same`, all `C_deal_*`, `C_people_*`, `C_removed_*`, `C_restored_*`, `C_withheld_*`, `C_purge_*`, `C_owner_guard`, `C_phone_alone`, `C_no_false_gap`, `C_gap_*`, `C_never_added`, `C_restore_withheld`, `C_null_contact` | yes, red |
| `C_outcomes`, `C_no_api_role`, `C_turn_off_erases`, `C_delete_for_good_erases`, `C_rb_refuses_on`, `C_rb_refuses_rows` | no: **decided only on the database** |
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

`T_applied` and `T_script_ran` prove the unit ran at all. `C_rerun_refused` and `C_rb_runs` go through the pre-checks and
post-checks written into the migration and the rollback.

## Locks and tables written

Everything below is rolled back.

- **Table locks, per unit:** the migration's ALTER TABLEs take ACCESS EXCLUSIVE on `cloud_release_switches`, `cloud_deals` and
  `cloud_deal_parties` until the unit is undone. During that time every Keepr Cloud save and every AI-app or web read of deals on
  that database waits. Nothing is rewritten or scanned. Estimate, not measured: under 1 s per unit, so up to 13 s in one call with
  short gaps between units. `unit_ms` in the answer is the upper bound.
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

## Two sessions

`race-4294-a-people.sql` and `race-4294-b-todo.sql` show that saving a person and sending a todo change for the same deal do not
deadlock. They need the migration committed on the test database, a deal with a person there, and their own before-note.

## Rollback

`rollback-20270106100000.sql` puts the three functions back byte for byte and drops the rest. It refuses while the switch is on,
and while history rows exist unless their exact number is acknowledged in the same call:
`SET LOCAL keepr.rollback_4294_ack_history_rows = '<n>';`. The rows are lost, on purpose: a copy set aside would keep people's
details where turning Keepr Cloud off could not erase them.

## Not in this kit

The release list, any desktop change, and the production stage in `../backlog-4263-prod/`. That stage must be added before this
branch can be green: until then its `gen.py check`, the two kits that load it (`../backlog-4272-rehearsal/`) and
`broker-portal/__tests__/migrations/mcp-prod-postchecks-4263.test.ts` are red, because they list every cloud migration. It needs at
least: the DO tags `$pre4294$`, `$cron4294$`, `$post4294$`; the version in `apply-order.txt`; a new named final, with
`final-4297p2` frozen; and the CHECK texts of `cloud_deal_history`.
