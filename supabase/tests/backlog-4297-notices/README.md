# BACKLOG-4297 kit: an e-mail for every change of the AI app connections switch

`gen.py` writes `supabase/migrations/20270109100000_backlog_4297_ai_connections_notices.sql` and every `.sql` file here, from
`migration.py` (texts) and `harness.py` (calls, mutations). Do not hand-edit them. Phase 1 is `../backlog-4297/`.

**No PostgreSQL has parsed any of these files.** Offline, `gen.py selftest` runs the recipients statement and the claim's choice of
rows as they are written through SQLite (`model.py`), with 26 of the 49 mutations. The other 23, and everything about the trigger, the
grants, the leases and the rollback, are decided only on the database.

## What it adds

| Object | |
|---|---|
| table `org_ai_connection_notices` | one row per change and recipient, with its sending state |
| trigger `org_ai_connection_notice_on_change` on `org_ai_connection_settings_audit` | queues the rows in the transaction of the change |
| `_org_ai_connection_notice_queue(uuid)`, `_org_ai_connection_notice_on_change()` | no API role |
| `org_ai_connection_notice_claim`, `_done`, `_gave_up_list`, `_gave_up_ack` | the e-mail job, `service_role` only, each checks its caller |

No existing function is replaced. The sender is `broker-portal/lib/aiApps/switchNotices.ts` (cron `/api/cron/ai-connection-notices`).

- **Recipients are fixed when the change is made** (as the connect e-mail fixes its person): active admins and IT admins, the changer
  included. The address is looked up when the e-mail is sent. An admin added later gets none; one removed before the send still gets it.
- **Who made the change is copied into the row when it is queued**: the account e-mail (`auth.users`) and the name (`users`: display name, else
  first and last name, 200 characters). For a row queued by a later claim (below) that is the identity at that time, not at the time of the
  change. A later rename, a new address or a deleted account does not change a waiting notice. The copy is
  cleared when the notice is finished: sent, skipped, or given up and its alert acknowledged. The row itself goes 30 days after the change, or 90
  for a given-up row.
- **The claim takes turns between brokerages**: each one's oldest due notice first, then each one's second. Many changes in one brokerage
  delay only its own notices. None is dropped or merged. The answer and the backstop use the same order.
- **A change is a change of the value.** Never set means on. Setting the value already in force writes a history row and sends nothing.
- **An error while queuing never stops the change.** It is a WARNING in the database log, and the next claim (every 5 minutes) queues the
  missing rows, for changes of the last 7 days, to those who are admins at that moment. The connect e-mail does the opposite since 20261123170000 (no notice, no connection).
  A lock wait in the trigger ends after 1 second (`lock_timeout` on the trigger function) and is such an error. A statement that is cancelled
  by its own timeout still cancels the change: a handler of OTHERS does not catch that.
- **The claim reports gaps**: `backstop_queued`, the notices it had to queue itself, and `changes_without_notices`, the changes of the last 7
  days that still have no notice although the brokerage has an active admin or IT admin. The sender logs both, answers both and raises an
  error signal when the second is above 0. An admin added after a change that has notices is not a gap.
- **No foreign key to `auth.users`.** A notice whose recipient's account was deleted is `skipped` with `account_deleted`, without an alert; its
  row stays up to 30 days. A deleted changer is still named from the copy in the row.
- Lease, retry times and give-up (24 hours and 8 claims, then an alert) are the texts of the computer-move notices.

## Calls

Send in this order. `gen.py plan` prints the units and the expected seconds from the files. Assumed: 1.6 s for a unit with the 30 boundary cases
(measured 1.57 s for the first unit of s0 on 26 December), 0.8 s for one without (the slowest measured without them: 0.77 s), 3.6 s for
`M_to_any_brokerage`, which queues for every admin of the test database (estimated).

| Order | Call | File `harness-4297n-` | Units | Expected |
|---|---|---|---|---|
| 1 | s0 | `s0-structure.sql` | clean, 1 mutation | 3.2 s |
| 2 | c1 | `controls-1.sql` | clean, 6 mutations (who gets one) | 7.2 s |
| 3 | c2 | `controls-2.sql` | clean, 6 mutations (which changes, an error) | 7.2 s |
| 4 | c3 | `controls-3.sql` | clean, 6 mutations (the lock limit, the backstop, lease, attempts, keys) | 8.0 s |
| 5 | c4 | `controls-4.sql` | clean, 6 mutations (the order and the choice of rows) | 10.4 s |
| 6 | c5 | `controls-5.sql` | clean, 6 mutations (who made the change, gaps, the ledger rule) | 6.4 s |
| 7 | c6 | `controls-6.sql` | clean, 6 mutations (deleted accounts, the copy) | 7.2 s |
| 8 | c7 | `controls-7.sql` | clean, 6 mutations (callers, grants) | 6.4 s |
| 9 | c8 | `controls-8.sql` | clean, 5 mutations (table grants, rollback) | 5.6 s |
| 10 | r1 | `repeat-1.sql` | the clean unit 6 times, each with a fixture built anew | 9.6 s |
| 11 | r2 | `repeat-2.sql` | the same, 6 more | 9.6 s |
| 12 | c9 | `controls-9.sql` | clean, `M_to_any_brokerage` | 5.2 s |

Hosted test database only, with 20270101100000 and 20270105100000 applied and nothing at or above 20270109100000. Each is one call that ends in
`RAISE EXCEPTION 'CONTROLS-ANSWER <json>'`: HTTP 400 is expected, HTTP 200 means something was committed: stop. Limits: statement 25 s,
transaction 30 s, lock wait 3 s; no unit starts after 20 s.

1. `gen.py check`, then `gen.py sends` for the md5 of every file.
2. Send the pre-check. **Stop unless it says `ok`.** `changes_last_7_days` may be any number: other brokerages' changes do not disturb the kit (below).
3. Send one file at a time, append its answer to one file and judge it before the next: `gen.py judge answers.txt <call>`. Anything but OK is a
   stop. The judge also applies the time rule below and names the next call.
4. At the end `gen.py judge answers.txt` must exit 0: it also wants all 12 repeated runs together, on 12 different fixtures.

**Time rule** (the next call's units, each as slow as the slowest seen, within 18 s; the statement limit is 25 s):

- after `s0`: stop if its slowest unit is over **2550 ms** (next: `c1`, 7 units)
- after `c1`: stop if its slowest unit is over **2550 ms** (next: `c2`, 7 units)
- after `c2`: stop if its slowest unit is over **2550 ms** (next: `c3`, 7 units)
- after `c3`: stop if its slowest unit is over **2550 ms** (next: `c4`, 7 units)
- after `c4`: stop if its slowest unit is over **2550 ms** (next: `c5`, 7 units)
- after `c5`: stop if its slowest unit is over **2550 ms** (next: `c6`, 7 units)
- after `c6`: stop if its slowest unit is over **2550 ms** (next: `c7`, 7 units)
- after `c7`: stop if its slowest unit is over **3000 ms** (next: `c8`, 6 units)
- after `c8`: stop if its slowest unit is over **3000 ms** (next: `r1`, 6 units)
- after `r1`: stop if its slowest unit is over **3000 ms** (next: `r2`, 6 units)
- after `r2`: stop if its slowest unit is over **9000 ms** (next: `c9`, 2 units)

### Other brokerages in the same database

The test database holds real rows of the switch and its history, and somebody may be using the switch. The kit needs none of that to stop.

- Each unit first lets the claim queue notices for changes made before (`pg_temp.settle`) and sets those of any brokerage but its own two (OT, OX) aside,
  in the unit's own copy of the notice table. No row that was there before the call is written.
- The claim's gap report is for the whole database by design. `C_gap_reported` and `C_gap_closed` measure the difference from where the unit started.
  Nothing can change under them: a unit holds the history table against writers from its apply until it is undone.
- Every fixture plants two brokerages that are not the kit's own: FO, with two changes and one call that changed nothing, and one admin; FN, with one
  change and nobody to tell. `C_earlier_changes_told` wants FO's admin told twice and nobody told about FN's.
- Each unit answers `others`: how many changes were there, how many notices were set aside, and the gap it started from.

**A click on the switch during a call waits** until the unit that is running is undone (about 1.6 s). **A unit waits for a click too, at most 3 s:** then it
fails with `55P03` (`C_applies FAIL: ERR 55P03 ... lock timeout`), or the whole call does. That is not a fault of the kit. Stop, and send that file
again only after a new note.

### The order of the claim, and how the kit reads it

The claim's answer is ordered by turn, time of the change, notice id. The turn is the notice's number within its brokerage (by time, then id), so each
brokerage's first goes before any second. The id is the primary key, so the order is fully determined by the rows. The random id decides only
between notices of the same turn and the very same time: which person of one change comes first, or which of two brokerages that changed at the same
instant.

On 26 December `C_fair_sent_early` was red in the clean unit of four calls out of seven. The claim was not the cause. The kit read its answer through
`pg_temp.mine`, which built its list with `jsonb_agg` and no ORDER BY, so the list came back in the order of a join on the people's ids. Those ids are
new per call and the same for all units of a call: in c3, c4 and c5 every unit's list began with the same person, although every unit had new
notice ids. `mine` now keeps the order, the order checks read the claim's own answer, and a text rule refuses any list built without an order.

- `C_fair_sent_early`, `C_order_exact`: one notice of a brokerage against 201 older ones of another.
- `C_fair_sweep`: one against 1, 2, 3, 20 and 21; older, at the same time, newer; the others at one time or a second apart (30 cases).
- These three run in every clean unit and in every repeated run. r1 and r2 run the clean unit 12 times, each with new random ids. The judge wants every
  order-dependent check in all of them and prints each run's position.
- A mutation unit leaves out the 30 cases (`C_fair_sweep`) unless it is in `SWEPT` (`harness.py`): the mutations of the order or of the choice of rows, and
  the others that turn the cases red. `gen.py selftest` runs the 30 cases offline for every mutation of the claim and of the recipients
  statement and fails when one that turns them red leaves them out. The rest change no text the cases run.
- Each unit answers `order` (the whole hand-out: brokerage, turn, seconds before now, person, notice), `place` and `sweep` (positions).

**Limits of the offline model.** It runs the recipients statement and the claim's choice and order of rows. It does not run the kit's own helpers, so it
could not see the fault above; the text rule does. It runs the order with random ids and equal times (`model.order_sweep`), but SQLite is not
PostgreSQL: what another session does to the rows between ranking and locking is not shown anywhere in this kit.

**Time.** `now()` is the start of the transaction, so everything written in one call carries the same time unless the kit sets it. No check relies on two
such rows being apart: times that must differ are written by hand, as offsets from `now()`.

### Other checks that go red with a mutation

`ALSO` in `harness.py` lists, per mutation, which other checks may be red and why. The judge prints them ("also red") and reports any other red as a problem.

### How to see that a mutation was in place

Each unit answers what it ran on, read from the catalogue after the mutation and before the checks:

- `units.<unit>.live`: per function the md5 of its body, its settings (md5), owner and mode, and grants; `table grants`; `triggers`;
  `migration text` and `rollback text`, the md5 of the texts the unit ran.
- `units.<unit>.differs`: the keys of `live` that are not as in the clean unit of the same call. For a mutation it must name exactly what the
  mutation changes, for instance `["body org_ai_connection_notice_claim"]` or `["table grants"]`. An empty list means the mutation was not there.
- `units.<unit>.ran_as`: `current_user/auth.role()` for each kind of call the checks make.

The judge prints `differs` with the live values for every mutation, and refuses a unit whose `live` is not exactly the committed state plus the
generated mutant ("NOT IN EFFECT"), or that ran as another role. `T_applied` only says that the statement ran without an error.

### People the calls remove

One helper, `pg_temp.gone`, deletes one account and its profile from `auth.users` and `public.users`, with triggers off. The person (IT) is one of
13 the call's fixture inserted in the same transaction, which the final RAISE undoes. It refuses, and removes nothing, unless the id is in the list
that INSERT returned (`t_made`), its address is one of this call's invented ones, and each DELETE finds exactly one row. A check asks it to remove an id
that is not a person of the call and wants the refusal.

**Not exercised by the kit: a real lock wait.** It needs two sessions. The kit and the post-check only pin that the trigger function carries
`lock_timeout=1s`; that the wait then ends as a caught error, and the change stays, is read from PostgreSQL's rules, not shown.

## Locks and tables written

- **No lock on `auth.users` that anybody waits for**, in the apply, the calls and the rollback. The recipients function and the claim read it, and
  the calls write rows of their own invented people (row locks on those rows only).
- `org_ai_connection_settings_audit`: SHARE ROW EXCLUSIVE in the apply until commit, and in every unit of the calls until it is undone (foreign key
  and trigger); ACCESS EXCLUSIVE in the rollback until commit, which every unit runs too. Changes of the switch wait, and so
  do deletions of a brokerage or a person (their foreign keys write that table).
- `org_ai_connection_notices`: ACCESS EXCLUSIVE in the rollback; the e-mail job waits. A wait of ours ends after 3 s and nothing changes.
- Written by the calls and undone: auth.users, users, organizations, organization_plans, organization_members, org_ai_connection_settings,
  org_ai_connection_settings_audit, org_ai_connection_notices, supabase_migrations.schema_migrations (one DELETE of the 20270105100000 row, undone at
  once: the pre-check must refuse without it; the rollback's DELETE finds 0 rows).

## Apply

1. After 20270105100000 (this pre-check requires it: before it "AI apps have stopped working" is not true) and after every other lower version
   (their pre-checks refuse while a later one is in the ledger).
2. `precheck-20270109100000.sql`: one row, `ok`; it raises when a term is red. **Read three numbers in `reported` and write them into the note:** the
   first claim after a committed apply sends e-mails about real changes of the last 7 days: `changes_last_7_days` changes, `first_claim_emails`
   e-mails to `first_claim_people` people, each with the late sentence when the change is over 30 minutes old. Not 0: the owner is told before the
   apply.
3. `apply-20270109100000.sql` as one call, then `postcheck-20270109100000.sql`: one row, `ok`.
4. The portal may go live before or after. Before: the job sends nothing and raises one error signal a day (`claim_missing_function`).
   After: notices wait and are sent with the late sentence.

From the apply on, three frozen checks that pin an empty trigger list for `org_ai_connection_settings_audit` are red:
`../backlog-4263-prod/postcheck-20270101100000.sql`, `postcheck-final-4297p1.sql` and `postcheck-final-4293p2b.sql`. They stay as they are; the
generator stage adds a new named final.

## Rollback

`rollback-20270109100000.sql` drops everything above. It refuses while notices are not sent yet and their exact number is not acknowledged in
the same call (`SET LOCAL keepr.rollback_4297n_ack_due_count = '<n>';`). Phase 1's rollback refuses while this migration is applied. Applied
again within 7 days, the first claim sends an e-mail about each change of those days once more.
