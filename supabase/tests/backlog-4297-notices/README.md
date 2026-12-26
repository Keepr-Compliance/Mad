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

| Order | File | Units |
|---|---|---|
| 1 | `harness-4297n-s0-structure.sql` | clean, 1 mutation |
| 2 | `harness-4297n-controls-1.sql` | clean, 7 mutations (who gets one) |
| 3 | `harness-4297n-controls-2.sql` | clean, 8 mutations (which changes, an error, the lock limit, the backstop) |
| 4 | `harness-4297n-controls-3.sql` | clean, 5 mutations (the e-mail job) |
| 5 | `harness-4297n-controls-4.sql` | clean, 7 mutations (turns between brokerages, who made the change) |
| 6 | `harness-4297n-controls-5.sql` | clean, 11 mutations (callers, grants, rollback) |
| 7 | `harness-4297n-controls-6.sql` | clean, 10 mutations (gaps, deleted accounts, the copy, the ledger rule) |
| 8 | `harness-4297n-repeat.sql` (c7) | the clean unit 12 times, each with a fixture built anew |

Hosted test database only, with 20270101100000 and 20270105100000 applied and nothing at or above 20270109100000. Each is one call that ends in
`RAISE EXCEPTION 'CONTROLS-ANSWER <json>'`: HTTP 400 is expected, HTTP 200 means something was committed: stop. Limits: statement 25 s,
transaction 30 s, lock wait 3 s; no unit starts after 20 s.

1. `gen.py check`, then `gen.py sends` for the md5 of every file.
2. Send the pre-check. **Stop rule: send nothing more unless it says `ok` and `changes_last_7_days` is 0.** Two checks count the whole
   database. The calls refuse too: a change of the last 7 days ends them with `FIXTURE no change of the switch ... failed`.
3. Send s0, save the answer; `gen.py judge answers.txt s0` must say OK. If 12 times its slowest unit (`unit_ms`) is over 18 s, stop.
4. Send c1 into the same file. Read `unit_ms` again: if 12 times c1's slowest unit is over 18 s, stop before c5 and c6 and split them.
5. Send c2 to c7 one at a time. Judge after every file, `gen.py judge answers.txt <call>`: anything but OK is a stop. At the end `gen.py judge
   answers.txt` must exit 0.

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
- c7 runs the clean unit 12 times, each with new random ids. The judge wants every order-dependent check in 12 of 12 and prints each run's position.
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
2. `precheck-20270109100000.sql`: one row, `ok`; it raises when a term is red. `changes_last_7_days` in its answer is the number of
   earlier changes the first claim will send e-mails about.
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
