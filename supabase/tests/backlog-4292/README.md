# BACKLOG-4292 PR-1: owner decisions, database layer

`gen.py` reads the two migrations and writes every call file in this folder. s0, c1 (69 units) and m1-m10 were run on the hosted test database and judged OK; the apply, rollback and re-apply sequence was run. Not shown: an answer through the admin portal itself, and ordering across two sessions.

```
python3 -I gen.py                         # write the files
python3 -I gen.py check                   # files equal the generator; static rules on calls and migrations
python3 -I gen.py footprint               # what each call writes and locks, and its units
python3 -I gen.py judge ANSWER <call>     # call = s0 | c1 | m1 .. m10; exit 1 on any problem
python3 -I gen.py judge-final S0 FINAL    # after the sitting: existing triggers, CHECKs and function bodies unchanged
python3 -I gen.py selftest [--control-green-ok]
```

## Production list

The four migrations are entries 466-476 of the production release list: `../backlog-4272-release/README.md`, the BACKLOG-4292 section (order,
stop conditions, locks, rollback lists, rehearsal), made by `../backlog-4272-release/gen_4292.py`. The line-1 marker of the four apply files
(`marker: pre4292d1` to `pre4292d4`) was added for that list; without it each file is the one sent on the hosted test database, and `gen_r.py`
and `gen_v.py` compare the sent files that way. The `final-check-4292*.sql` files are not in that list: they return facts for a script to judge.

## Rolled-back calls (hosted test database, before the committed sitting)

Every call: the three timeouts first (45 s, 3 s, 60 s), the test-database guard (refuses with more than 100
`pm_backlog_items` rows or without the hosted marker), then one main block ending in an unconditional
`RAISE EXCEPTION 'D4292-ANSWER <json>'`. c1 and m1-m10 carry both migrations inline, byte for byte, so they need a
database without the 4292 objects (the migration's pre-check refuses otherwise). Each records `one_txn`: the
migration and the units ran in one transaction.

| Call | Units (red ones in bold) | Expected |
|---|---|---|
| s0 `harness-4292-s0-structure.sql` | facts only | under 1 s |
| c1 `harness-4292-c1-controls.sql` | all 69 (see `footprint`) | 1 to 5 s |
| m1 guard triggers dropped | G5a, **G1, G2a, G2c** | under 2 s |
| m2 session test returns true | G5a, **G1c**, F1, **G1d**, F2, **G1d2** (F1, F2: a fresh open decision before each later red unit) | under 2 s |
| m3 internal check reduced to a signed-in user | G5a, **G4a, G4h** | under 2 s |
| m4 EXECUTE / SELECT granted to anon | G5a, **G6a, G6e** | under 2 s |
| m5 guard trigger not ENABLE ALWAYS | G5a, **G1e** (inconclusive if replica mode cannot be set) | under 2 s |
| m6 owner path without the RPC flag | G5a, B0, **G1n** | under 2 s |
| m7 events / holds accept direct writes | G5a, **G1l, G2c2** | under 2 s |
| m8 session test written with current_user | G5a, **G1q** | under 2 s |
| m9 owner list check reduced to the internal check | G5a, B0, **G3x** | under 2 s |
| m10 owner list trigger dropped | G5a, **G1r, G1r2** | under 2 s |

A mutant unit counts red only when the forged state is observed in its own record (rows touched and the row's state
after the write); every mutant answer must carry `mutation_applied`, `owner_found`, `one_txn`, G5a ok and every other
non-red unit of that call meeting its expectation. Where one red unit's forged write would use up the fixture the next
red unit needs, the mutant creates a fresh open decision between them (m2); in every other mutant the red units read or
write rows the earlier ones do not change.

Send s0 first; stop unless `judge ... s0` is OK. Then c1; then m1-m10 in any order.

Writes (all undone by the RAISE): the new tables, functions, triggers, policies; `pm_backlog_items` (4 fixture rows
`fx4292 item *`, status updates keyed by the fixture ids), `pm_comments` (1 row on a fixture item), `pm_events`
(status rows from the status link), the new tables; c1 and m9 one `internal_roles` row (unit G3x). Not undone: the
`pm_backlog_items.item_number` sequence advances (4 per call). The decisions identity and the thread sequence are
created inside the call and disappear with it. Mutants also run their DDL (under `-- MUTATION`).

Locks, held for the call: SHARE ROW EXCLUSIVE on `pm_backlog_items`, taken by the item foreign keys when the tables
are created (blocks other writers of that table until the call ends); ROW EXCLUSIVE on the tables the fixture
writes. No lock on `auth.users`: no new column references it.

## Committed sitting

1. `apply-20261222100000.sql` (migration + post-check + ledger row), 2. `apply-20261222110000.sql`,
3. `final-check-4292.sql` (read-only), then `judge-final <s0 answer> <final answer>`.
Rollback, newest first: `rollback-20261222110000.sql`, then `rollback-20261222100000.sql` (refuses while any
decision row exists).

`fixture-pages-4292.sql` is not generator output: it was sent once to the test database, rolled back, and is the source the admin-portal page test fixtures are transcribed from; its raw answer is not in the repo. `check` pins its md5 and applies the call-shape rules that fit it.

## Owner list

`pm_decision_owners` holds the `internal_roles` user ids present when 20261222100000 applies; every later write to it
is refused. Answer and reopen need a listed user who still has an `internal_roles` row. A user added to
`internal_roles` later can read and comment but not answer. Changing the list needs a migration. Out of scope for
this guard: changes to the schema, and a real signed-in session of a listed owner.

## Foreign keys

`item_id` references `pm_backlog_items` with ON DELETE RESTRICT, and decisions are never deleted: a backlog item
with a decision cannot be hard-deleted (no such path exists today). The user id columns (`answered_by`,
`created_by_id`, `author_id`, `actor_id`, the owner list) are plain uuids: deleting a user leaves them in place.

## What these calls cannot show

- The answer path through a real admin-portal session: shown by one answer through the admin portal preview after
  the sitting. Layer B (B0) replaces the session test inside the call; every other check stays real.
- The status-link race (two sessions closing or opening decisions on one item at once): both link functions lock the
  item row first, so the second waits and re-reads. These calls are single-session and do not exercise it.

## 20261222120000: answer revision and caller identity (`gen_r.py`)

The test database keeps 20261222100000 and 20261222110000. The c1 and m1-m10 files above carry those two migrations
inline and cannot run there any more; they stay as the record of the first sittings. The calls below apply only
20261222120000 inline, inside their rolled-back transaction.

`gen_r.py` writes the migration itself from the kept statements plus listed edits; `python3 -I gen_r.py diff` prints
every difference between a replaced kept function and its kept text.

```
python3 -I gen_r.py                  # write the migration, its apply / rollback, the calls and the fixture call
python3 -I gen_r.py check            # files equal the generator; rules on the migration and the calls
python3 -I gen_r.py diff             # kept statement -> 20261222120000 statement, for every replaced function
python3 -I gen_r.py footprint        # writes, locks, units per call, md5s
python3 -I gen_r.py judge ANSWER <s0|c1|n1|n2|n3|n4|n5|n6>
python3 -I gen_r.py selftest [--control-green-ok]
```

| Call | Units (red ones in bold; "stays" = must stay refused, by the layer named) |
|---|---|
| s0 `harness-4292r-s0-structure.sql` | reads only: kept functions and the md5 of each one this migration replaces, columns, triggers, rows, ledger, `added_columns_present` (must be []), `answer4_exists` (must be false), `answer3_authenticated` (must be true) |
| c1 `harness-4292r-c1-controls.sql` | RA RB RC R3 R3b A5 R4, then B0 R1 R5 R2 R2b R6 R7 R8 R10 A1 A2 A3 A7 A9 |
| n1 revision check does nothing (both layers) | RA, B0, **R2, R10** |
| n2 revision not bumped by an options edit | RA, **R3** |
| n3 caller_id taken from the written row | RA, **A5** |
| n4 caller-supplied label kept for a signed-in user | RA, B0, **A1** |
| n5 function-level revision check removed | RA, B0, R2t stays refused with PT409 by the trigger (`pm_decisions_rev`) |
| n6 trigger-level revision check removed | RA, B0, **R10**, R2t stays refused with PT409 by the function (`pm_answer_decision`) |

R2t (mutant-only): an agent edits an option after the owner's revision 1; the owner answers with revision 1; the unit
records which layer refused from the error context.

Kept objects each call alters or replaces inside its rolled-back transaction (c1, n1-n6; s0 alters nothing):
- ALTER TABLE ADD COLUMN: `pm_decisions` (content_rev, answered_content_rev, caller_id), `pm_decision_comments`
  (caller_id), `pm_decision_events` (content_rev, caller_id).
- CREATE TRIGGER on those three tables: pm_decisions_caller, pm_decisions_rev, pm_decision_comments_caller,
  pm_decision_events_attrib.
- CREATE OR REPLACE of five kept functions: pm_decision_link_open, pm_decision_link_close, pm_decision_json,
  pm_get_decision_detail, pm_withdraw_decision.
- DROP FUNCTION pm_answer_decision(uuid, text, text), then CREATE pm_answer_decision(uuid, text, text, bigint).
- CREATE OR REPLACE of the kept pm_decision_portal_session() (B0): c1, n1, n4, n5, n6 (not n2, n3).
- Each mutant's own replacement: n1 pm_decision_check_rev; n2 pm_decisions_rev; n3 and n4
  pm_decision_comments_caller; n5 pm_answer_decision(uuid, text, text, bigint); n6 pm_decisions_rev (all created by
  this migration inside the same transaction).
- `fixture-pages-4292r-post.sql` alters only pm_decision_portal_session() (B0) and adds rows; it does not apply the
  migration.

Before and after every rolled-back call, the answer of `final-check-4292.sql` (read-only) is compared, and s0's
`added_columns_present` / `answer4_exists` read again.

Writes (undone by the RAISE): the columns, functions and triggers of 20261222120000; 3 fixture items, decisions,
comments, events, holds, `pm_events` status rows; in c1 and n4 one `internal_roles` row. Not undone: the
`pm_backlog_items.item_number`, decisions identity and thread sequence advances. Locks held for the call: ACCESS
EXCLUSIVE on `pm_decisions`, `pm_decision_comments`, `pm_decision_events` (ADD COLUMN, CREATE TRIGGER); ROW
EXCLUSIVE on the tables the fixture writes.

Committed sitting: `apply-20261222120000.sql` (the migration, whose first statement sets lock_timeout, its post-check,
its ledger row), then `final-check-4292r.sql`. Rollback: `rollback-20261222120000.sql` (restores the kept bodies and
the 3-argument answer; refuses while any row holds a revision or a caller id).

`fixture-pages-4292r-post.sql` runs after the committed sitting: it refuses unless 20261222120000 is in the ledger
and the 4-argument answer exists, replaces the portal-session test inside its transaction, and ends in
`RAISE EXCEPTION 'D4292-FIXTURE len=% md5=% %'`. It captures every read and write return with content_rev,
answered_content_rev and caller_id, the PT409 and 22004 refusal objects, an agent edit bumping the revision as seen
through detail, a comment that does not change it, the internal user's comment and create with the fixed label, and
the internal user's withdraw and answer refusals.

### 20261222120000: what was run

- s0r, c1r and n1-n6 were run on the hosted test database and judged OK.
- The committed sequence was run there: `apply-20261222120000.sql`, `final-check-4292r.sql`,
  `rollback-20261222120000.sql`, then the apply again. 20261222120000 is applied and kept there.
- `fixture-pages-4292r-post.sql` was sent once, after the committed sitting, and rolled back.
- Every file sent is pinned by md5 in `gen_r.py` (`SENT_MD5`): `check` fails if the generator's text or the file on
  disk differs from its pin.

Not shown by these calls: the HTTP status the browser receives for the stale-revision refusal; an answer through the
admin portal itself; ordering across two concurrent sessions.

## QA rows for the first admin-portal answer (`qa-rows-4292.sql`, `qa-read-4292.sql`)

Hand-written, not generator output; `gen_r.py check` applies static rules to both and its selftest plants faults
(refusal block removed, an UPDATE added, a RAISE at the end, a write to another table, a ledger version dropped, the
read file not read only). Both were sent to the test database and are pinned by md5 in `gen_r.py` (`HAND_SENT_MD5`); `check` fails if either changes by one byte.

**These rows are PERMANENT on the hosted test database.** Decisions are never deleted by design (guard and ON DELETE
RESTRICT), and a backlog item with a decision cannot be hard-deleted. `qa-rows-4292.sql` was sent once to the test database and its rows are permanent there.

`qa-rows-4292.sql` is COMMITTING (no raise at the end; one request, one transaction). Order: the three timeouts, the
test-database guard, a refusal block (refuses unless ledger rows 20261222100000, 20261222110000 and 20261222120000 are all
present, and refuses when any backlog item or decision with a title starting `QA 4292:` exists, so a second send changes
nothing), one block with the inserts, one SELECT.

| Writes | Rows |
|---|---|
| `pm_backlog_items` | 1: `QA 4292: decisions preview item`, status `in_progress` (insert shape as in `fixture-pages-4292r-post.sql`) |
| `pm_decisions` | 2 open decisions, agent path, label `QA 4292`: `QA 4292: pick a colour` (options A Blue with detail, B Green, C Red; recommended A) and `QA 4292: free text` (options A Yes, B No; no recommended option) |

Written by the triggers that fire, not by the file: `pm_decisions_guard`, `pm_decisions_caller` and `pm_decisions_rev`
(kind, label, caller id and revision columns), `pm_decisions_after` (one `created` row per decision in
`pm_decision_events`, with `pm_decision_events_attrib` setting its revision and caller id), the status link (one
`pm_decision_item_holds` row holding the item's replaced status, the item changing to `waiting_for_user`, and the
`pm_events` status row that change writes), plus whatever triggers `pm_backlog_items` already has on insert.
Expected result: 1 item, 2 decisions, 2 `created` events, 1 hold row, item status `waiting_for_user`. No comments, no answers.

Advanced and not undone: the `pm_backlog_items.item_number` sequence (1), the decisions identity (2; numbers do not
start at 1), `pm_decision_thread_seq` (about 4: the column default and the trigger each draw once per `created` event).

`qa-read-4292.sql` is read-only (`SET TRANSACTION READ ONLY;` first): one jsonb value with the item status and hold row
count and, per decision, status, chosen option, whether free text is present, answer source, `content_rev` against
`answered_content_rev`, whether `answered_by` is on the owner list (boolean only), whether `caller_id` is set, the events
in seq order (type, actor kind, caller id set, revision) and the comments in seq order (author kind, label, caller id
set). No user ids, no emails.

## 20261222130000: viewer is a listed owner (`gen_v.py`)

`pm_decision_viewer_is_owner()` returns true when the signed-in caller is a listed owner with an internal_roles row
(it calls `pm_decision_caller_is_owner()` of 20261222100000), else false. No parameters; EXECUTE for authenticated
only. No kept object is altered or replaced.

```
python3 -I gen_v.py [write|check|footprint|selftest [--control-green-ok]]
python3 -I gen_v.py judge ANSWER <s0|c1|ma|mb>
python3 -I gen_v.py compare-r FINAL_R_BEFORE FINAL_R_AFTER   # final-check-4292r.sql answers around the committed apply
```

| Call | Units (red one in bold) |
|---|---|
| s0 `harness-4292v-s0-structure.sql` | reads only: the function absent, the 4292 ledger rows, the owner list, an available non-internal user, row counts, the owner-list trigger mode |
| c1 `harness-4292v-c1-controls.sql` | V0 function facts; V1 owner true; V2 internal non-owner false; V3 signed-in non-internal false; V4 anon refused; V5 service_role refused; V6 database session without claims false; V7 claims of the owner then of another user in one session; V8 the answer still refuses an internal non-owner |
| ma the function calls the internal check only | V0, **V2** (true observed) |
| mb EXECUTE granted to anon | V0, **V4** (anon gets a result) |

Each call applies only 20261222130000 inline on the database that keeps 100000-120000 and its existing rows, and ends
in RAISE. No call contains ALTER TABLE or DISABLE TRIGGER or writes `pm_decision_owners` (a `check` rule). A copied
rule (owner list only) is covered by the static rules on the function body: exactly one call of
`pm_decision_caller_is_owner()`, no read of `pm_decision_owners` or `internal_roles`.

What each call writes and locks, all undone by the RAISE:
- s0: nothing; reads only.
- c1: the inline CREATE FUNCTION with its REVOKE / GRANT (catalog rows only); 1 `pm_backlog_items` fixture row,
  1 `pm_decisions` fixture row (V8), 1 `internal_roles` row (V2). Row locks on those fixture rows only.
- ma: the inline function and its mutation (catalog rows only); 1 `pm_backlog_items` fixture row, 1 `internal_roles`
  row (V2). Row locks on those rows only.
- mb: the inline function and the mutation's GRANT (catalog rows only); 1 `pm_backlog_items` fixture row. Row locks on
  that row only.
Not undone: the `pm_backlog_items.item_number` advance.

Committed sitting: `apply-20261222130000.sql`, then `final-check-4292v.sql`, and `compare-r` on the
`final-check-4292r.sql` answers taken before and after. Rollback: `rollback-20261222130000.sql`.

### 20261222130000: what was run

- s0v, c1v (V0-V8), ma and mb were run on the hosted test database and judged OK.
- The committed sequence was run there: `apply-20261222130000.sql`, `compare-r`, `final-check-4292v.sql`,
  `rollback-20261222130000.sql`, then the apply again. 20261222130000 is applied and kept there.
- Every file sent is pinned by md5 in `gen_v.py` (`SENT_MD5`): `check` fails if the generator's text or the file on
  disk differs from its pin.

Not shown by these calls: that a real admin-portal session gets the same answer as the simulated one.
