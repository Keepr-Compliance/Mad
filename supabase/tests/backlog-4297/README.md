# BACKLOG-4297 P1 kit: the AI app connections switch (foundation)

Every `.sql` file in this folder and the migration `supabase/migrations/20270101100000_backlog_4297_ai_connections_switch.sql`
are written by `gen.py`; do not hand-edit them. This README is hand-written.

| Migration | Generator | Apply file | Rollback |
|---|---|---|---|
| 20270101100000 (switch table, audit table, predicate, setter, reader) | `gen.py` | `apply-20270101100000.sql` | `rollback-20270101100000.sql` |

Checks (both run in CI, job "Harness Python Gates", part `rest`):
`python3 -I gen.py check`, `python3 -I gen.py selftest`, and the negative control
`python3 -I gen.py selftest --control-green-ok` (must exit 1).

## What it adds, and what it does not change

ADDS only: two tables (`org_ai_connection_settings`, `org_ai_connection_settings_audit`) and three functions
(`ai_connections_allowed(uuid)`, `set_org_ai_connections(uuid, boolean)`, `get_org_ai_connections(uuid)`). No existing
function, policy or table is changed (a static rule in `gen.py` fails otherwise). Nothing calls the predicate yet, so
**no connection path behaves differently after this migration**. Wiring it into the connection paths is a later
migration; its design is on the tracker (BACKLOG-4297 comments).

## Controls (`gen.py` writes four staged calls)

An earlier s0 was sent once, on 2026-12-24 (rolled back), when this migration still had version 20261228100000: both
units stopped at a helper the file never defined (`pg_temp.keys`, 42883). The answer as the sender saved it is
`answers/s0-20261224.raw`, a selftest case of `judge`. Fixed files ran green on 2026-12-24 (rolled back). Since then
the rollback inside all four files changed, so the files as they stand now have NOT been sent. `gen.py check` refuses
a file that calls a `pg_temp` function it does not define with that many arguments; argument types are not checked. It
also refuses files that disagree on the version (file names, pre-check, ledger INSERT, rollback DELETE, the constant
in `gen.py`).

For the hosted test database only, never production. Valid while 20270101100000 is NOT applied (the fixture refuses
otherwise). Each call file is many top-level statements sent as one call (one implicit transaction): statement_timeout
120 s in s0 and 25 s in c1, c2 and c3, lock_timeout 3 s, idle_in_transaction_session_timeout 60 s; exactly one main
block, ending in an unconditional `RAISE EXCEPTION 'CONTROLS-ANSWER <json>'`: nothing persists. statement_timeout counts
per statement, and the main block (every unit) is one statement: the few others (helpers, fixtures) come on top of it.

The helpers and the first fixture block are BACKLOG-4276 T1's (`../backlog-4276/harness_t1.py`, pinned by md5 in
`gen.py`): invented `@example.test` users, brokerages OT, OX, ON, OQ, the personal organization OP, members, plans,
one fixture app, Keepr Cloud for AG and BC. A second block adds TW (agent of OT and of OX), NB (no membership), UA
(unassigned in OT), EX (expired in OT) and IX (IT admin of OX).

Per unit, in a subtransaction that undoes itself: the migration as committed (plus the unit's mutated statement on top
for a mutation unit); AG connects through the real chain (begin, view, approve, exchange); then the truth table
(every role, every license status, outsiders, one and two brokerages, never set / off / on), the setter's and the
reader's refusals (broker, agent, admin of another brokerage, IT admin of another brokerage, suspended admin, outsider,
personal organization, no user, missing input, support session), API-role grants, AG's connection kept while off and allowed again when on, a
forged off row for a personal organization ignored, a second run refusing. Then the rollback: with a brokerage off it
refuses without an acknowledgement and with a wrong number, and runs with the exact one; with none off it refuses a number
left over from before and runs without one; each run keeps every row in private holding tables; after a second apply, a second
rollback appends to them.

| Order | File | Units | Expected |
|---|---|---|---|
| 1 | `harness-4297-s0-structure.sql` | structure: clean, M_pred_always_true | measured 0.7 s with the earlier rollback |
| 2 | `harness-4297-controls-1.sql` | clean + 7 mutations | measured 1.2 s with the earlier rollback |
| 3 | `harness-4297-controls-2.sql` | clean + 7 mutations | measured 1.1 s with the earlier rollback |
| 4 | `harness-4297-controls-3.sql` | clean + 13 mutations (7 of them on the rollback) | not measured |

The answer's `meta` carries the timings, and `judge` prints them: `total_s` (from the start of the transaction),
`fixture_ms`, `unit_ms` per unit (undo included) and `exclusive_ms` per unit (see the lock section). Before c1, c2 and
c3: expected time = (s0 total_s - the sum of its unit_ms) + the number of units (8, 8 and 14) x its slowest unit; over
30 s, do not send. Nothing else bounds a whole call: statement_timeout restarts for every statement in it.

Send one call at a time from the repo root, appending each answer, exactly as the sender saved it, to a new `answers.txt`
(`judge` reads the raw file; the same call twice in one file is refused):
1. `python3 -I supabase/tests/backlog-4297/gen.py check`.
2. Send s0; `python3 -I supabase/tests/backlog-4297/gen.py judge answers.txt s0`. **Stop unless it prints `s0: structure OK`.**
3. Send c1, c2, c3; then `python3 -I supabase/tests/backlog-4297/gen.py judge answers.txt` (exit 0 only when every clean
   unit is all PASS and every mutation unit is red on its named checks).

Each call is expected to answer with an error (HTTP 400) carrying `CONTROLS-ANSWER`. An HTTP 200 answer means something
committed: stop and report. `judge` refuses a file that holds an HTTP 200 line, a good answer beside it or not.

## Locks and tables written (all rolled back)

`python3 -I gen.py footprint` prints the list; `gen.py check` fails if this section does not name every table a call
file writes (its own statements and the embedded migration and rollback).
- direct writes: auth.users, public.users, organizations, organization_plans, organization_members (fixtures, triggers
  off), the mcp_settings row (UPDATE, row lock for the length of the call), impersonation_sessions, mcp_rate_counters,
  and one forged org_ai_connection_settings row (OP) that the check deletes again;
- through product functions: mcp_oauth_clients, member_addons, cloud_autosave_settings, mcp_authorization_requests,
  mcp_authorization_codes, mcp_connections, mcp_tokens, and the two new tables org_ai_connection_settings and
  org_ai_connection_settings_audit;
- by the rollback run inside every unit: DROP of the two new tables and the three functions, and DELETE FROM
  supabase_migrations.schema_migrations (0 rows: the units apply the migration without its ledger row; a RowExclusive
  lock on the ledger per unit);
- for the whole call: the row lock on the mcp_settings row, and the row lock on the shared mcp_rate_counters row `reg_all`
  (the fixture registers its app through mcp_register_client, which counts there): another app registration on the same
  database waits until the call ends;
- per unit, on public.organizations and auth.users: SHARE ROW EXCLUSIVE from the migration's CREATE TABLEs (their foreign
  keys) until the unit's subtransaction ends. It blocks writes to both tables, sign-ins included. `unit_ms` is its upper
  bound: the migration is the unit's first step;
- every rollback run starts with ACCESS EXCLUSIVE on public.organizations, auth.users and the two switch tables. It blocks
  reads too, sign-ins included. A refused run gives it back at once; a run that succeeds holds it until it is undone, at the
  latest until the unit's subtransaction ends. Every unit makes these runs. `exclusive_ms` bounds only the time from the start
  of the first run that succeeds; it is null when none does (the rollback refuses a function body it did not write), so
  `unit_ms` is the bound for the refused ones. Runs succeed in clean in every call, and in c3 in M_pred_grant_authenticated,
  M_table_truncate and the seven M_rb_ units. If someone holds one of the tables for 3 s, the run gives up (55P03) and the
  C_rb_ checks are red with that code: stop and report;
- the rollback also creates and fills public._rollback_4297_ai_connection_settings and
  public._rollback_4297_ai_connection_settings_audit (undone with the unit).

On a real apply the same foreign-key locks are held until the migration's transaction COMMITs, not only while the
CREATE TABLE statements run (the migration's header says the latter; the header is not corrected: a comment is
part of the file's md5, and the file is pinned as it ran). lock_timeout 3 s bounds the wait.

## Known behaviour (not changed)

- Setting the same value twice writes a second audit row with enabled_before = enabled_after and overwrites
  updated_by / updated_at.
- org_ai_connection_settings_audit.changed_by is ON DELETE SET NULL: deleting the person's auth user erases who changed
  the switch on their audit rows (the change itself stays).

## Apply, post-check and rollback

- `apply-20270101100000.sql`: the migration text unchanged, then its ledger row; one call. Needs its own before-note.
- `postcheck-20270101100000.sql`: read-only, one row; run it after the apply commits. Pass: `all_ok` true and `failed`
  empty. An error instead of a row is a failure too. It asserts the migration's own post-check, the exact grants (any
  grantee), columns, constraints and indexes of the two tables, the ledger row, and default-on: the predicate's body md5,
  the column default true, and two calls of the predicate (it is a single SELECT and changes nothing): a person in no
  brokerage is allowed, no person is not. That a MEMBER of a brokerage without a row is allowed follows from the body md5
  and from the harness check C_never_set_all; the post-check does not read members. `gen.py check` compares the file with
  the migration's text. Also run `../backlog-4263-prod/postcheck-20270101100000.sql`.
- `rollback-20270101100000.sql`: takes its locks, checks, copies every row of both into two holding tables, drops what the
  migration added, deletes the ledger row. It refuses (nothing changed) while: a brokerage has the switch off and their exact
  number is not acknowledged; a number is acknowledged that is not the number found; another public function names the
  predicate or the tables (a later wiring migration: roll that back first); a later version of the claimed range
  (to 20270101190000) is in the ledger; or a function body is not the one this migration wrote.

### What a rollback does to a brokerage that had the switch off

AI app connections are allowed for it again from the moment the rollback commits: the predicate is gone, and no row means
on. (Until a later migration enforces the switch, they were never blocked in the first place.) Its choice is not lost: it is
in the holding tables. The operator must tell the owner which brokerages were off.

Holding tables: public._rollback_4297_ai_connection_settings and public._rollback_4297_ai_connection_settings_audit, the
rows of the two tables plus `rolled_back_at`. Owner postgres, row security on, no policy, no privilege for PUBLIC, anon,
authenticated or service_role (TRUNCATE included): only the owner role reads them. A later rollback appends, it never
replaces. They have no foreign keys: deleting a person or a brokerage does not remove their ids there, so drop the tables
by hand once the owner no longer needs them.

### Rolling back

It blocks others: 15 earlier rollbacks refuse while any later version is in the ledger, so they wait for this one:
20261217100000, 110000, 120000; 20261220110000, 120000, 130000, 160000, 170000, 180000, 190000; 20261229100000, 110000;
20261230100000, 110000; 20261231100000. Fixing forward avoids all of this.

1. Operator, read-only: `SELECT organization_id, updated_by, updated_at FROM public.org_ai_connection_settings WHERE connections_enabled IS FALSE;`
   Give the owner the list. The owner decides, on the tracker: fix forward, or roll back although these brokerages are off.
2. Before-note, with the locks below. Roll back any later BACKLOG-4297 version first.
3. None off: send the rollback file as one call. Some off: put this line before the file, in the same call, with the number
   of brokerages the owner decided on: `SET LOCAL keepr.rollback_4297_ack_off_count = '<n>';`
   If the number has changed since, it refuses and names both numbers: go back to step 1, do not just raise the number.
   Never turn a switch on by hand to get past it: that falsifies the record.
4. Read the holding tables (rows with the new `rolled_back_at`) and tell the owner which brokerages were off and are now
   allowed again.
5. Then the earlier rollbacks, newest version first.

Locks, from the first statement to COMMIT: ACCESS EXCLUSIVE on public.organizations, auth.users and the two switch tables, in
that order. So for the whole length of the rollback, not only from the DROP on, every sign-in and every read of
public.organizations or auth.users waits, and with them nearly every request; set_org_ai_connections,
get_org_ai_connections and everything that calls ai_connections_allowed wait too. In return no switch can change between the
check and the drop, and there is no deadlock with those three: they reach public.organizations before the switch tables, so
they wait there, holding nothing the rollback needs. lock_timeout 3 s bounds each wait of the rollback itself.

Not proven: that the postgres role may LOCK auth.users. If the rehearsal answers 42501 on that statement, the fix is to lock
public.organizations and the two switch tables there and leave auth.users to the DROP (which needs no such right). Not built.

The rollback also refuses when a switch table has a column that the copy does not name (one added by hand, say): it would be
lost without a word. Add it to the copy first.

A race between two sessions cannot be shown inside one harness call (a session never waits for its own lock), so
`gen.py check` proves the order of the statements instead: lock, check, copy, drop.

### Applying again after a rollback

The holding tables do not stop it: the migration's pre-check looks only for its own ledger row, its two tables and its three
functions (C_rb_reapply_appends runs it that way). They can stay. Every brokerage starts on: nothing is restored by itself.
To put a choice back, use the holding tables and the owner's decision.

## P2 (the wiring, not built)

Its rollback is the one that really lets people connect again: it needs the same lock, acknowledgement and copy.

## Production list

An entry of the production release list, sitting 4: `../backlog-4272-release/gen_4293s4.py`. The marker at the end of line 1 of
`apply-20270101100000.sql` was added for that list; without it the file is the one sent on the hosted test database. `postcheck-20270101100000.sql` of
this folder is not listed: it returns a row and does not raise. The list has a read that asks its terms and raises.
`DRAFT-ROLLBACK-LIST-20270101100000.txt` is made by the same generator. When a brokerage is off, `../backlog-4272-release/rollback-ack-20270101100000.sql` is the rollback with
the acknowledged number in front.
