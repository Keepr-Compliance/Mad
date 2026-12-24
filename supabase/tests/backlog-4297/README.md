# BACKLOG-4297 P1 kit: the AI app connections switch (foundation)

Every `.sql` file in this folder and the migration `supabase/migrations/20261228100000_backlog_4297_ai_connections_switch.sql`
are written by `gen.py`; do not hand-edit them. This README is hand-written.

| Migration | Generator | Apply file | Rollback |
|---|---|---|---|
| 20261228100000 (switch table, audit table, predicate, setter, reader) | `gen.py` | `apply-20261228100000.sql` | `rollback-20261228100000.sql` |

Checks (both run in CI, job "Harness Python Gates", part `rest`):
`python3 -I gen.py check`, `python3 -I gen.py selftest`, and the negative control
`python3 -I gen.py selftest --control-green-ok` (must exit 1).

## What it adds, and what it does not change

ADDS only: two tables (`org_ai_connection_settings`, `org_ai_connection_settings_audit`) and three functions
(`ai_connections_allowed(uuid)`, `set_org_ai_connections(uuid, boolean)`, `get_org_ai_connections(uuid)`). No existing
function, policy or table is changed (a static rule in `gen.py` fails otherwise). Nothing calls the predicate yet, so
**no connection path behaves differently after this migration**. Wiring it into the connection paths is a later
migration; its design is on the tracker (BACKLOG-4297 comments).

## Controls (`gen.py` writes four staged calls; WRITTEN, NOT SENT)

For the hosted test database only, never production. Valid while 20261228100000 is NOT applied (the fixture refuses
otherwise). Each call file is many top-level statements sent as one call (one implicit transaction): statement_timeout
120 s, lock_timeout 3 s, idle_in_transaction_session_timeout 60 s; exactly one main block, ending in an unconditional
`RAISE EXCEPTION 'CONTROLS-ANSWER <json>'`: nothing persists.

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
| 1 | `harness-4297-s0-structure.sql` | structure: clean, M_pred_always_true | not measured (T1-sized units took under 0.5 s each) |
| 2 | `harness-4297-controls-1.sql` | clean + 7 mutations | not measured |
| 3 | `harness-4297-controls-2.sql` | clean + 7 mutations | not measured |
| 4 | `harness-4297-controls-3.sql` | clean + 7 mutations (incl. M_set_any_org_it_admin, SR review S1) | not measured |

Send one call at a time from the repo root, appending each answer to `answers.txt`:
1. `python3 -I supabase/tests/backlog-4297/gen.py check`.
2. Send s0; `python3 -I supabase/tests/backlog-4297/gen.py judge answers.txt s0`. **Stop unless it prints `s0: structure OK`.**
3. Send c1, c2, c3; then `python3 -I supabase/tests/backlog-4297/gen.py judge answers.txt` (exit 0 only when every clean
   unit is all PASS and every mutation unit is red on its named checks).

Each call is expected to answer with an error (HTTP 400) carrying `CONTROLS-ANSWER`. An HTTP 200 answer means something
committed: stop and report.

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
- per unit: the migration takes SHARE ROW EXCLUSIVE on public.organizations and auth.users (the foreign keys) and holds
  it until the unit is undone; the rollback takes ACCESS EXCLUSIVE on the two new tables.

On a real apply the same foreign-key locks are held until the migration's transaction COMMITs, not only while the
CREATE TABLE statements run (the migration's header says the latter; the header is left as is so that the reviewed
migration stays byte-identical, md5 9ba3c53eb3a0dd67b91172760d87ff82). lock_timeout 3 s bounds the wait.

## Known behaviour (not changed)

- Setting the same value twice writes a second audit row with enabled_before = enabled_after and overwrites
  updated_by / updated_at.
- org_ai_connection_settings_audit.changed_by is ON DELETE SET NULL: deleting the person's auth user erases who changed
  the switch on their audit rows (the change itself stays).

## Apply and rollback

- `apply-20261228100000.sql`: the migration text unchanged, then its ledger row; one call. Needs its own before-note.
- `rollback-20261228100000.sql` refuses (nothing changed) while: any brokerage has the switch off (rolling back would
  turn it on); another public function names the predicate or the tables (a later wiring migration: roll that back
  first); a later version of the claimed range (to 20261228190000) is in the ledger. It drops the switch rows and the
  audit rows with the tables.
