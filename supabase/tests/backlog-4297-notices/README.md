# BACKLOG-4297 kit: an e-mail for every change of the AI app connections switch

`gen.py` writes `supabase/migrations/20270109100000_backlog_4297_ai_connections_notices.sql` and every `.sql` file here, from
`migration.py` (texts) and `harness.py` (calls, mutations). Do not hand-edit them. Phase 1 is `../backlog-4297/`.

| Date (UTC) | What ran on the hosted test database, all rolled back | Result |
|---|---|---|
| 2026-12-26 03:02 to 03:11 | sitting 4: the pre-check and the 42 files as they are here (7c1f5a04b), migration 0f002e58; ledger ending 20270106100000 | every file OK, all calls together OK |

Sitting 4: 101 units, 40 clean, 12 repeated runs, each of the 49 mutations once and red on the checks that catch it. The order of the claim's own answer was right
in all 52 clean units and runs (12 of 12 repeated runs on every order check). Slowest unit `M_one_hour_window` 2811 ms; clean units at most 1467 ms; `M_to_any_brokerage`
2430 ms; the other mutations with the 30 cases that had not been measured before 951 to 1165 ms, those without 251 to 303 ms. The ledger and the history table were the same
after every call. The red check of sitting 1 was the kit's own reader, not the claim. The four sittings are on the tracker (BACKLOG-4297).

**The calls are sent BEFORE the apply, never after, on any database.** Once 20270109100000 is in a ledger, the fixture and the pre-check refuse.

**Not run:** the apply, the post-check and the rollback as files of their own, a real lock wait, a click on the switch during a call, a real e-mail.

Offline, `gen.py selftest` runs the recipients statement and the claim's choice of rows as they are written through SQLite (`model.py`), with 26 of the 49
mutations. The other 23, and everything about the trigger, the grants, the leases and the rollback, are decided only on the database.

**A ledger that ends later than the one of sitting 4.** 20270108100000 replaces `_mcp_r_list_deal_messages`, `_mcp_r_get_message` and `cloud_blob_erase_scrub`, and
makes no table, column or trigger; its grants are on those three, and a right on the
schema for `mcp_reader` that it gives and takes back. Neither this migration nor a call of the kit names, calls or reads any of the three, directly or through
`set_org_ai_connections`, and the kit asks the ledger only for 20270101100000, 20270105100000 and "nothing from 20270109100000 on". So nothing a unit answers can differ on
a ledger ending 20270108100000; by reading, not run. (20270106100000 was in the ledger of sitting 4.) The pre-check reports the last version; that value differs.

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

Send in this order. The tables below are written by `gen.py tables`; `gen.py check` fails when they differ from the kit.

- s0, c1, c2 and w1 hold every mutation that is measured as it is now; w1 is the slow one, alone.
- r1 and r2 run the clean unit 12 times.
- **Every mutation that is not measured as it is now has a file of its own, u01 to u36, after everything else**, with the clean unit the judge compares it
  with. A surprise there stops nothing measured. The one that queues for every admin of the test database is the very last.

| Order | Call | File | Units | Clean | Runs | Mutations | Needs, with the times known today |
|---|---|---|---|---|---|---|---|
| 1 | s0 | `harness-4297n-s0-structure.sql` | 2 | 1 | - | M_no_trigger | 1 clean x 1432 + 1 mutation with the 30 cases x 1040 = 2473 ms |
| 2 | c1 | `harness-4297n-controls-1.sql` | 7 | 1 | - | M_to_every_role, M_to_admins_only, M_to_brokers_too, M_to_any_status, M_to_not_deactivated, M_not_the_changer | 1 clean x 1432 + 1 mutation with the 30 cases x 1040 + 5 mutation without them x 811 = 6528 ms |
| 3 | c2 | `harness-4297n-controls-2.sql` | 6 | 1 | - | M_every_call, M_never_set_is_unknown, M_first_change_missed, M_off_only, M_error_stops_change | 1 clean x 1432 + 5 mutation without them x 811 = 5487 ms |
| 4 | r1 | `harness-4297n-repeat-1.sql` | 6 | - | 6 | - | 6 repeated run x 1961 = 11765 ms |
| 5 | r2 | `harness-4297n-repeat-2.sql` | 6 | - | 6 | - | 6 repeated run x 1961 = 11765 ms |
| 6 | w1 | `harness-4297n-window.sql` | 2 | 1 | - | M_one_hour_window | 1 clean x 1432 + 1 mutation with the 30 cases x 3951 = 5384 ms |
| 7 | u01 | `harness-4297n-one-01.sql` | 2 | 1 | - | M_no_lock_limit | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 8 | u02 | `harness-4297n-one-02.sql` | 2 | 1 | - | M_no_backstop | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 9 | u03 | `harness-4297n-one-03.sql` | 2 | 1 | - | M_old_attempt_accepted | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 10 | u04 | `harness-4297n-one-04.sql` | 2 | 1 | - | M_one_more_key | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 11 | u05 | `harness-4297n-one-05.sql` | 2 | 1 | - | M_ack_any_status | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 12 | u06 | `harness-4297n-one-06.sql` | 2 | 1 | - | M_name_read_later | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 13 | u07 | `harness-4297n-one-07.sql` | 2 | 1 | - | M_address_from_profile | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 14 | u08 | `harness-4297n-one-08.sql` | 2 | 1 | - | M_gap_hidden | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 15 | u09 | `harness-4297n-one-09.sql` | 2 | 1 | - | M_gap_every_call | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 16 | u10 | `harness-4297n-one-10.sql` | 2 | 1 | - | M_gap_late_uncounted | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 17 | u11 | `harness-4297n-one-11.sql` | 2 | 1 | - | M_deleted_alerted | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 18 | u12 | `harness-4297n-one-12.sql` | 2 | 1 | - | M_copy_outlives_send | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 19 | u13 | `harness-4297n-one-13.sql` | 2 | 1 | - | M_copy_cleared_on_retry | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 20 | u14 | `harness-4297n-one-14.sql` | 2 | 1 | - | M_copy_outlives_ack | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 21 | u15 | `harness-4297n-one-15.sql` | 2 | 1 | - | M_copy_outlives_skip | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 22 | u16 | `harness-4297n-one-16.sql` | 2 | 1 | - | M_enforcement_not_required | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 23 | u17 | `harness-4297n-one-17.sql` | 2 | 1 | - | M_claim_any_caller | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 24 | u18 | `harness-4297n-one-18.sql` | 2 | 1 | - | M_done_any_caller | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 25 | u19 | `harness-4297n-one-19.sql` | 2 | 1 | - | M_list_any_caller | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 26 | u20 | `harness-4297n-one-20.sql` | 2 | 1 | - | M_ack_any_caller | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 27 | u21 | `harness-4297n-one-21.sql` | 2 | 1 | - | M_claim_granted | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 28 | u22 | `harness-4297n-one-22.sql` | 2 | 1 | - | M_queue_granted | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 29 | u23 | `harness-4297n-one-23.sql` | 2 | 1 | - | M_table_writable | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 30 | u24 | `harness-4297n-one-24.sql` | 2 | 1 | - | M_table_readable | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 31 | u25 | `harness-4297n-one-25.sql` | 2 | 1 | - | M_table_truncate | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 32 | u26 | `harness-4297n-one-26.sql` | 2 | 1 | - | M_rb_unsent_ignored | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 33 | u27 | `harness-4297n-one-27.sql` | 2 | 1 | - | M_rb_any_count | 1 clean x 1432 + 1 mutation without them x 811 = 2243 ms |
| 34 | u28 | `harness-4297n-one-28.sql` | 2 | 1 | - | M_no_lease | 1 clean x 1432 + 1 mutation with the 30 cases x 7377 = 8809 ms |
| 35 | u29 | `harness-4297n-one-29.sql` | 2 | 1 | - | M_sent_again | 1 clean x 1432 + 1 mutation with the 30 cases x 7117 = 8549 ms |
| 36 | u30 | `harness-4297n-one-30.sql` | 2 | 1 | - | M_oldest_first | 1 clean x 1432 + 1 mutation with the 30 cases x 7191 = 8623 ms |
| 37 | u31 | `harness-4297n-one-31.sql` | 2 | 1 | - | M_fair_but_sent_last | 1 clean x 1432 + 1 mutation with the 30 cases x 7218 = 8650 ms |
| 38 | u32 | `harness-4297n-one-32.sql` | 2 | 1 | - | M_order_by_random_id | 1 clean x 1432 + 1 mutation with the 30 cases x 7218 = 8650 ms |
| 39 | u33 | `harness-4297n-one-33.sql` | 2 | 1 | - | M_one_per_brokerage | 1 clean x 1432 + 1 mutation with the 30 cases x 7153 = 8585 ms |
| 40 | u34 | `harness-4297n-one-34.sql` | 2 | 1 | - | M_rest_skipped | 1 clean x 1432 + 1 mutation with the 30 cases x 7159 = 8591 ms |
| 41 | u35 | `harness-4297n-one-35.sql` | 2 | 1 | - | M_deleted_handed_out | 1 clean x 1432 + 1 mutation with the 30 cases x 7202 = 8634 ms |
| 42 | u36 | `harness-4297n-one-36.sql` | 2 | 1 | - | M_to_any_brokerage | 1 clean x 1432 + 1 mutation with the 30 cases x 7995 = 9427 ms |

Hosted test database only, with 20270101100000 and 20270105100000 applied and nothing at or above 20270109100000. Each is one call that ends in
`RAISE EXCEPTION 'CONTROLS-ANSWER <json>'`: HTTP 400 is expected, HTTP 200 means something was committed: stop. Limits: statement 25 s,
transaction 30 s, lock wait 3 s; no unit starts after 20 s.

1. `gen.py check`, then `gen.py sends` for the md5 of every file.
2. Send the pre-check. **Stop unless it says `ok`.** `changes_last_7_days` may be any number: other brokerages' changes do not disturb the kit (below).
3. Send one file at a time, append its answer to one file and judge it before the next: `gen.py judge answers.txt <call>`. Anything but OK is a
   stop. The judge also applies the time rule below and names the next call.
4. At the end `gen.py judge answers.txt` must exit 0: it also wants all 12 repeated runs together, on 12 different fixtures.

**Time rule.** A call must fit in 25 s (its statement limit), so the next call is sent only when what it needs is at most 18000 ms: each of its units as
slow as the slowest unit OF ITS KIND that has answered in this sitting. Kinds: the clean unit, a mutation with the 30 cases, a mutation without them. A
repeated run also counts the building of its fixture (528 ms at most so far); a mutation alone in its file counts at least its bound below. The judge
computes this from the answers and prints the line for the next call with "send" or "STOP". A slow mutation therefore stops the next file only when that
file holds enough units of the same kind not to fit.

### The time of every unit

Milliseconds. **Sitting 1** (25 December, 48268d5ca) ran units without the 30 cases, without settling other brokerages and without two checks: not the
units of today. **Sitting 2** (0a143f9ce) had the 30 cases, not the settling: s0 only. **Sitting 3** (591c29232) ran s0, c1 and c2 with the units exactly
as they are now; a pinned md5 of what a unit runs keeps it so (`UNIT_PIN`).

"Unmeasured" means: not measured as it is now. Its bound is twice (its time in sitting 1 plus the most that any measured mutation of its kind grew from
sitting 1 to sitting 3: 90 ms without the 30 cases, 3359 ms with them). Twice, because the clean unit varied by a factor of 1.7 within sitting 1. The 3359 ms
are those of `M_one_hour_window`, the worst that is known. `M_order_by_random_id` never ran; it takes the time of `M_fair_but_sent_last`, from which it
differs in one ORDER BY.

**Why `M_one_hour_window` takes 4 s:** 67 changes of the fixture never get a notice in it, so every claim tries them again, one by one, up to 100 per claim, and
the 30 cases make 30 claims. That is about 3000 attempts in place of 500 in sitting 1. The answer has no times inside a unit, so this is reckoned, not
measured; the time of each claim, taken in the unit, would show it.

| Unit | Sitting 1 | Sitting 2 | Sitting 3 | As it is now | Counted with |
|---|---|---|---|---|---|
| clean | 262 to 442 | 1566 | 1039 to 1432 | measured | 1432 |
| a repeated run | - | - | - | unmeasured: the clean unit plus a fixture of its own | at most 2094 |
| `M_error_stops_change` | 240 | - | 270 | measured | 270 |
| `M_every_call` | 248 | - | 270 | measured | 270 |
| `M_first_change_missed` | 257 | - | 275 | measured | 275 |
| `M_never_set_is_unknown` | 247 | - | 271 | measured | 271 |
| `M_no_trigger` (30 cases) | 264 | 1086 | 1040 | measured | 1040 |
| `M_not_the_changer` | 222 | - | 246 | measured | 246 |
| `M_off_only` | 252 | - | 300 | measured | 300 |
| `M_one_hour_window` (30 cases) | 592 | - | 3951 | measured | 3951 |
| `M_to_admins_only` (30 cases) | 211 | - | 888 | measured | 888 |
| `M_to_any_status` | 772 | - | 811 | measured | 811 |
| `M_to_brokers_too` | 307 | - | 398 | measured | 398 |
| `M_to_every_role` | 324 | - | 344 | measured | 344 |
| `M_to_not_deactivated` | 382 | - | 417 | measured | 417 |
| `M_ack_any_caller` | 241 | - | - | unmeasured | at most 662 |
| `M_ack_any_status` | 273 | - | - | unmeasured | at most 727 |
| `M_address_from_profile` | 257 | - | - | unmeasured | at most 695 |
| `M_claim_any_caller` | 243 | - | - | unmeasured | at most 667 |
| `M_claim_granted` | 251 | - | - | unmeasured | at most 682 |
| `M_copy_cleared_on_retry` | 242 | - | - | unmeasured | at most 664 |
| `M_copy_outlives_ack` | 242 | - | - | unmeasured | at most 664 |
| `M_copy_outlives_send` | 251 | - | - | unmeasured | at most 683 |
| `M_copy_outlives_skip` | 245 | - | - | unmeasured | at most 671 |
| `M_deleted_alerted` | 247 | - | - | unmeasured | at most 675 |
| `M_deleted_handed_out` (30 cases) | 242 | - | - | unmeasured | at most 7202 |
| `M_done_any_caller` | 244 | - | - | unmeasured | at most 668 |
| `M_enforcement_not_required` | 264 | - | - | unmeasured | at most 709 |
| `M_fair_but_sent_last` (30 cases) | 250 | - | - | unmeasured | at most 7218 |
| `M_gap_every_call` | 245 | - | - | unmeasured | at most 671 |
| `M_gap_hidden` | 239 | - | - | unmeasured | at most 658 |
| `M_gap_late_uncounted` | 251 | - | - | unmeasured | at most 682 |
| `M_list_any_caller` | 240 | - | - | unmeasured | at most 660 |
| `M_name_read_later` | 261 | - | - | unmeasured | at most 702 |
| `M_no_backstop` | 246 | - | - | unmeasured | at most 672 |
| `M_no_lease` (30 cases) | 329 | - | - | unmeasured | at most 7377 |
| `M_no_lock_limit` | 250 | - | - | unmeasured | at most 680 |
| `M_old_attempt_accepted` | 238 | - | - | unmeasured | at most 657 |
| `M_oldest_first` (30 cases) | 236 | - | - | unmeasured | at most 7191 |
| `M_one_more_key` | 273 | - | - | unmeasured | at most 726 |
| `M_one_per_brokerage` (30 cases) | 217 | - | - | unmeasured | at most 7153 |
| `M_order_by_random_id` (30 cases) | never ran | - | - | unmeasured | at most 7218 |
| `M_queue_granted` | 256 | - | - | unmeasured | at most 693 |
| `M_rb_any_count` | 256 | - | - | unmeasured | at most 693 |
| `M_rb_unsent_ignored` | 261 | - | - | unmeasured | at most 702 |
| `M_rest_skipped` (30 cases) | 220 | - | - | unmeasured | at most 7159 |
| `M_sent_again` (30 cases) | 199 | - | - | unmeasured | at most 7117 |
| `M_table_readable` | 244 | - | - | unmeasured | at most 669 |
| `M_table_truncate` | 249 | - | - | unmeasured | at most 679 |
| `M_table_writable` | 245 | - | - | unmeasured | at most 670 |
| `M_to_any_brokerage` (30 cases) | 638 | - | - | unmeasured | at most 7995 |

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

Each mutation is caught by the checks in the second column: the judge fails when one of them stays green. The third column is what else may be red as a
consequence; it proves nothing and is not required. The judge prints it ("also red") and reports any other red as a problem. A changed function body also
makes `C_rb_runs` red: the rollback refuses a body the migration did not write. Mutations not listed have no other red.

| Mutation | Caught by | May also be red | Why |
|---|---|---|---|
| `M_to_every_role` | C_off_one_each, C_nobody_else | C_deleted_skipped, C_fair_drops_none, C_fixed_at_change, C_on_says, C_same_value_none, C_two_changes_two_sets | agents and brokers get OT's notices too, so the counts of OT's recipients differ |
| `M_to_admins_only` | C_off_one_each | C_changer_gone_null, C_copy_cleared_skipped, C_deleted_skipped, C_error_queued_later, C_fair, C_fair_drops_none, C_fair_sent_early, C_fair_sweep, C_fixed_at_change, C_gap_closed, C_on_says, C_same_value_none, C_two_changes_two_sets | IT and XI get no notice at all; the order checks look for XI |
| `M_to_brokers_too` | C_off_one_each, C_nobody_else | C_deleted_skipped, C_fair_drops_none, C_fixed_at_change, C_on_says, C_same_value_none, C_two_changes_two_sets | brokers get OT's notices too, so the counts of OT's recipients differ |
| `M_to_any_status` | C_off_one_each, C_nobody_else | C_copy_cleared_skipped, C_deleted_changer_named, C_deleted_skipped, C_fair_drops_none, C_fixed_at_change, C_on_says, C_same_value_none, C_two_changes_two_sets | suspended, expired, unassigned and pending admins get OT's notices too; more rows than one claim of 50 can be due, so IT's last change may wait |
| `M_to_not_deactivated` | C_off_one_each, C_nobody_else | C_copy_cleared_skipped, C_deleted_changer_named, C_deleted_skipped, C_fair_drops_none, C_fixed_at_change, C_on_says, C_same_value_none, C_two_changes_two_sets | unassigned and pending admins get OT's notices too; IT's last change may wait |
| `M_to_any_brokerage` | C_off_one_each, C_nobody_else | C_changer_gone_null, C_copy_cleared_skipped, C_deleted_changer_named, C_deleted_skipped, C_earlier_changes_told, C_error_queued_later, C_fair, C_fair_drops_none, C_fair_sent_early, C_fair_sweep, C_fixed_at_change, C_gap_closed, C_on_says, C_same_value_none, C_two_changes_two_sets | every admin of the database gets every notice: other counts, other people among a claim's 20, and more rows due than the claims of the unit take, so IT's last change waits; FA is told of FN's change too |
| `M_not_the_changer` | C_off_one_each, C_changer_included | C_changer_gone_null, C_copy_cleared_skipped, C_deleted_skipped, C_error_queued_later, C_fair, C_fair_drops_none, C_fair_sent_early, C_fixed_at_change, C_gap_closed, C_on_says, C_same_value_none, C_two_changes_two_sets | AD, IT, XA and XI make changes, so each misses the own one, and a change whose maker the history has forgotten is told to nobody (OX's in the error case); the order checks look for XI |
| `M_every_call` | C_same_value_none, C_first_on_none | C_changer_gone_null, C_error_keeps_change, C_error_queued_later, C_fixed_at_change, C_identity_at_change, C_two_changes_two_sets | calls that set the value in force queue too: OT's second call names IT, XA's first call queues OX's three before the error case |
| `M_never_set_is_unknown` | C_first_on_none | C_changer_gone_null, C_error_keeps_change, C_error_queued_later | XA's first call, on where nothing was set, queues OX's three before the error case |
| `M_first_change_missed` | C_off_one_each | C_changer_included, C_claim_keys, C_claim_says, C_copy_cleared_acked, C_copy_cleared_sent, C_copy_kept, C_copy_kept_unacked, C_done_answers, C_failed_retried, C_fixed_at_change, C_gap_closed, C_gap_reported, C_gave_up_acked, C_gave_up_listed, C_identity_at_change, C_late_done_ignored, C_same_value_none, C_sent_never_again, C_two_changes_two_sets | nothing is ever queued for the first change: no first notice to claim, send, retry or give up, and the gap count goes on reporting that change |
| `M_off_only` | C_two_changes_two_sets | C_earlier_changes_told, C_fair, C_fair_drops_none, C_fair_sent_early, C_gap_closed, C_gap_reported, C_on_says | turning on queues nothing: XI's change is an "on", so the order checks find no notice of OX; the gap count goes on reporting every "on"; FA is told of one change, not two |
| `M_one_hour_window` | C_two_changes_two_sets | C_copy_cleared_skipped, C_deleted_changer_named, C_deleted_skipped, C_fair, C_fair_drops_none, C_fair_sent_early, C_fair_sweep, C_gap_closed, C_gap_reported, C_on_says, C_order_exact | nobody who has a notice gets another whose change is less than an hour older OR ANY TIME OLDER THAN IT IS NOW: the window has no upper end. The fixture's 67 changes are two hours old and A2, AD and IT already have notices of now, XI as well: nothing is queued, the claim hands out nothing, and an empty list has no order. The gap count reports OT's "on" |
| `M_no_trigger` | C_off_one_each | C_changer_included, C_claim_keys, C_copy_kept, C_deleted_changer_named, C_fair_drops_none, C_fair_sent_early, C_fair_sweep, C_fixed_at_change, C_identity_at_change, C_rb_runs, C_same_value_none, C_two_changes_two_sets | nothing is queued with the change; the claim queues it later, for the admins of that moment and without the changer; the rollback finds no trigger to drop |
| `M_error_stops_change` | C_error_keeps_change | C_changer_gone_null, C_error_queued_later, C_fair, C_fair_drops_none, C_fair_sent_early, C_gap_closed, C_gap_reported | the error undoes OX's "off", so OX never went off and XI's later "on" is no change: no notice of OX |
| `M_no_backstop` | C_error_queued_later | C_changer_gone_null, C_earlier_changes_told, C_gap_closed | what the error case missed is never queued; nor are the earlier changes of other brokerages |
| `M_no_lease` | C_leased | C_copy_cleared_sent, C_copy_cleared_skipped, C_deleted_changer_named, C_deleted_skipped, C_done_answers, C_failed_retried, C_fair, C_fair_drops_none, C_fair_sent_early, C_late_done_ignored, C_retry_waits, C_sent_never_again | notices come out again in the next claim, with more attempts than the check expects, and take places |
| `M_sent_again` | C_sent_never_again | C_failed_retried | the sent notice comes out beside the failed one |
| `M_order_by_random_id` | C_order_exact, C_fair_sweep | C_fair_sent_early | OX's notice stands anywhere among the 20 |
| `M_one_per_brokerage` | C_fair | C_changer_gone_null, C_copy_cleared_acked, C_copy_cleared_skipped, C_copy_kept, C_copy_kept_unacked, C_deleted_changer_named, C_deleted_skipped, C_done_answers, C_failed_retried, C_fair_drops_none, C_fair_sweep, C_fixed_at_change, C_gave_up_acked, C_gave_up_listed, C_late_done_ignored, C_leased, C_on_says, C_retry_waits | a claim hands out one notice of OT, so the checks that need two or three do not find them, and the next claim still has some |
| `M_rest_skipped` | C_fair_drops_none | C_changer_gone_null | every claim ends by skipping what it did not hand out |
| `M_name_read_later` | C_identity_at_change | C_deleted_changer_named, C_on_says | every name in the answer is the renamed one |
| `M_address_from_profile` | C_identity_at_change | C_deleted_changer_named | every address in the answer is that of the profile |
| `M_gap_every_call` | C_gap_closed | C_gap_reported | calls that set the value in force count as missed: OT's second call, OX's first |
| `M_deleted_handed_out` | C_deleted_skipped | C_copy_cleared_skipped | the notice of the deleted account is not skipped, so its copy is not cleared |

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
   On the test database these e-mails are queued only when something calls the claim (next section).
4. The portal may go live before or after. Before: the job sends nothing and raises one error signal a day (`claim_missing_function`).
   After: notices wait and are sent with the late sentence.

5. The cumulative files, `../backlog-4263-prod/postcheck-20270109100000.sql`, then `postcheck-final-4297n.sql` (the state through this version).

From the apply on, the frozen checks that pin an empty trigger list for `org_ai_connection_settings_audit` are red on that line:
`../backlog-4263-prod/postcheck-20270101100000.sql` and the named finals `final-4297p1`, `-4293p2b`, `-4275trim`, `-4297p2`, `-4294p1` and
`-4294p2`. They stay as they are: each is run at its own place in the apply order, before this migration. After a rollback of this version
alone the matching final is `postcheck-final-4294p2.sql`.

### After an apply on a database that no sender visits

The trigger queues a notice for every real change from the apply on. Everything else is done by the claim, and only the sender calls it: queuing the earlier
changes of the last 7 days, retries, giving up, deleting old rows.

- The sender is the cron route `/api/cron/ai-connection-notices`. A preview deployment has the route, but Vercel does not call it there: "Cron jobs run
  only on production deployments" (vercel.com/docs/schedules/cron-jobs/manage-cron-jobs, Troubleshooting, read 2026-12-26). So nothing visits the test database by itself,
  as long as the production deployment is set to the production database (its settings were not read for this).
- Somebody who calls the route of a preview by hand with its `CRON_SECRET` does start a run: it claims, and it sends real e-mails if that deployment can send
  mail. Without `CRON_SECRET` the route refuses every call.
- Notices then stay `due` for good, with 0 attempts. They are never given up and raise no alert: giving up needs a first claim 24 hours ago and 8 claims, and the
  claim itself decides it; the alert goes out at the start of a later run. Nor are they deleted.
- Changes made before the apply get no notice unless a claim comes within 7 days of them.
- There is no age limit on a queued notice: the first run that ever comes sends all of them, 20 per run, with the late sentence.
- The rollback counts them: it refuses until the exact number of unsent notices is acknowledged.

## Rollback

`rollback-20270109100000.sql` drops everything above. It refuses while notices are not sent yet and their exact number is not acknowledged in
the same call (`SET LOCAL keepr.rollback_4297n_ack_due_count = '<n>';`). Phase 1's rollback refuses while this migration is applied. Applied
again within 7 days, the first claim sends an e-mail about each change of those days once more.
