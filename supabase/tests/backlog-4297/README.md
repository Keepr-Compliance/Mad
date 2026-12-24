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
`answers/s0-20261224.raw`, a selftest case of `judge`. The four files as they stand now ran on 2026-12-24 (rolled
back): s0 structure OK, clean units all PASS, all 22 mutation units red. `gen.py check` refuses a file that calls a
`pg_temp` function it does not define with that many arguments; argument types are not checked. It also refuses files
that disagree on the version (file names, pre-check, ledger INSERT, rollback DELETE, the constant in `gen.py`).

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
forged off row for a personal organization ignored, a second run refusing, the rollback refusing while a brokerage is
off and then running.

| Order | File | Units | Expected |
|---|---|---|---|
| 1 | `harness-4297-s0-structure.sql` | structure: clean, M_pred_always_true | measured 0.7 s |
| 2 | `harness-4297-controls-1.sql` | clean + 7 mutations | measured 1.2 s |
| 3 | `harness-4297-controls-2.sql` | clean + 7 mutations | measured 1.1 s |
| 4 | `harness-4297-controls-3.sql` | clean + 7 mutations (incl. M_set_any_org_it_admin, SR review S1) | measured 1.2 s |

The answer's `meta` carries the timings, and `judge` prints them: `total_s` (from the start of the transaction),
`fixture_ms`, `unit_ms` per unit (undo included) and `exclusive_ms` per unit (see the lock section). Before c1, c2 and
c3: expected time = (s0 total_s - the sum of its unit_ms) + 8 x its slowest unit; over 30 s, do not send. Nothing else
bounds a whole call: statement_timeout restarts for every statement in it.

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
- in a unit whose rollback run succeeds, on the same two tables: ACCESS EXCLUSIVE from the DROP TABLEs (they drop those
  foreign keys) until the unit's subtransaction ends. It blocks reads too. `exclusive_ms` is its upper bound, from the start
  of that rollback run; null when no rollback ran. By the rollback's own pre-check (it refuses a function body it did not
  write) that is clean in every call, and M_pred_grant_authenticated, M_table_truncate and M_rb_off_ignored in c3; the
  other mutation units keep SHARE ROW EXCLUSIVE only. If a reader holds either table for 3 s, the DROP gives up (55P03) and
  C_rb_runs is red with that code: stop and report.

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
- `rollback-20270101100000.sql` refuses (nothing changed) while: any brokerage has the switch off; another public function
  names the predicate or the tables (a later wiring migration: roll that back first); a later version of the claimed range
  (to 20270101190000) is in the ledger; or a function body is not the one this migration wrote.

### Rolling back while a brokerage is switched off

Why it refuses (`rollback-20270101100000.sql:31-33`): no row means ON, so dropping the table would turn AI app connections
back on for a brokerage that turned them off, without telling anyone, and would delete the only record of that choice. As
long as nothing calls the predicate (this migration alone) only the record is at stake; once a later migration enforces the
switch, that migration's rollback is the one that turns connections back on, so it needs the same refusal.

What it blocks: 15 earlier rollbacks refuse while any later version is in the ledger, so they wait for this one, and one
switched-off brokerage holds them all: 20261217100000, 110000, 120000; 20261220110000, 120000, 130000, 160000, 170000,
180000, 190000; 20261229100000, 110000; 20261230100000, 110000; 20261231100000. Fixing forward avoids this.

What a rollback loses, for good: every row of org_ai_connection_settings (which brokerage is off, who set it, when) and of
org_ai_connection_settings_audit (every change). Applying the migration again starts with every brokerage on.

Procedure, in this order:
1. Operator, read-only: `SELECT organization_id, updated_by, updated_at FROM public.org_ai_connection_settings WHERE connections_enabled IS FALSE;`
   Save all rows of both tables outside the database, in a private place, never in this repository.
2. No row: go to 4. Otherwise the owner (not the operator) decides, with that list: fix forward instead, or roll back.
3. To roll back, each listed brokerage must be on again. Its own admin or IT admin does that, signed in, through
   set_org_ai_connections (audited), after being told that people there can connect AI apps again. The operator cannot call
   it: it refuses anyone else. If the brokerage does not answer, only the owner may approve a direct UPDATE of that one row,
   in writing on the tracker; it leaves no audit row, so record the brokerage, the time and the approval there.
4. Operator: before-note (ACCESS EXCLUSIVE on public.organizations and auth.users to COMMIT), repeat the read of step 1,
   roll back any later BACKLOG-4297 version first, then send this rollback as one call. It checks again by itself. A switch
   turned off in the moment between that check and the DROP would be lost: do it at a quiet time.
5. Then the earlier rollbacks, newest version first. To put a brokerage's choice back after a new apply, use the copy from
   step 1; it is not restored by itself.
