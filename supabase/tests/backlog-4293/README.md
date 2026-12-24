# BACKLOG-4293 P1 kit: brokerage groups (tables, write functions, the group predicate)

Generated files in this folder are written by `gen.py` (SQL text in `sqltext.py`); do not hand-edit them. This README is
hand-written.

| Migration | Generator | Apply file | Rollback |
|---|---|---|---|
| 20261224100000 (groups: tables, functions, predicate) | `gen.py` | `apply-20261224100000.sql` | `rollback-20261224100000.sql` |

Checks: `python3 -I gen.py check`, `python3 -I gen.py selftest` and the negative control
`python3 -I gen.py selftest --control-green-ok` (must exit 1). All three run in CI (Harness Python Gates, part `rest`).
Text checks in jest: `broker-portal/__tests__/migrations/brokerage-groups-4293.test.ts`.

**Nothing here has been sent to a database.** The truth table in `gen.py` (`TRUTH`) is the specification the calls
compare against, built on the assumed rules below; the predicate's behaviour is unverified until the calls are judged.

## What the migration adds

- `public.organization_groups` (id, organization_id, name, archived_at, created/updated by and at). A live name is unique
  per brokerage, case-insensitive. Archived groups are kept and count for nothing.
- `public.organization_group_members` (organization_id, group_id, user_id, group_role agent / broker / admin). Composite
  foreign keys: to the group in the same brokerage, and to `organization_members (organization_id, user_id)` with
  ON DELETE CASCADE (removing a member removes their group rows; existing member deletes keep working).
- RLS on both. `authenticated` has SELECT only; `anon` and `service_role` nothing; no TRUNCATE for either. Reads: a brokerage admin or IT
  admin reads the brokerage's groups and member rows; anyone reads their own member rows and the groups they are in.
- Writes only through four SECURITY DEFINER functions (EXECUTE `authenticated` only), each checking inside that the caller
  is an active admin or IT admin of the group's brokerage (not a personal organization):
  `create_organization_group(org, name)`, `rename_organization_group(group, name)`, `archive_organization_group(group)`,
  `set_organization_group_members(group, members jsonb)` (replaces the member set; a broker / admin row needs an org role
  of broker or admin). Refusals answer `{"ok": false, "error": "<code>"}`; another brokerage's group answers `not_found`.
- `can_review_submission_of(org, submitter)`: `can_review_submission(org)` AND the group clause for `auth.uid()`.
  SECURITY DEFINER, EXECUTE `authenticated` only. **Nothing calls it yet** (P2 wires the policies and functions).
- Internal, EXECUTE for nobody but the owner: `_org_group_clause(viewer, org, submitter)` (the clause, viewer as a
  parameter so P3's support-session path can reuse it through a service-role wrapper) and `_org_group_admin_ok`.
- `can_review_submission`, `broker_report_scope`, `org_report_scope`, `broker_report_submissions_rows_multi` are not
  redefined; the pre-check and post-check assert their 4276 pins (imported from `backlog-4276/gen_t2.py`).

The group clause is true when the viewer is a brokerage admin or IT admin, or the brokerage has no live group, or the
viewer is a broker / admin of a live group the submitter is in (any role).

## Assumed product rules (questions board q36 still open)

1. A deal follows the agent's current group.
2. An agent in no group is seen only by brokerage admins (once the brokerage has a live group).
3. A broker in no group sees only their own deals.
4. Brokerage admins and IT admins see every group (IT admin still cannot approve or reject).
5. An agent may be in several groups.
6. A support session shows what the impersonated person sees (P3).

Consequence to tell the owner: the first live group a brokerage creates hides every not-yet-grouped agent from its
brokers at once; archiving the last group restores today's behaviour.

## Hosted-test calls (WRITTEN, NOT SENT)

Each call file is many top-level statements sent as one call (one implicit transaction): statement_timeout 45 s,
lock_timeout 3 s, idle_in_transaction_session_timeout 60 s; a fixture that refuses unless 20261220190000 is in the ledger,
20261224100000 is not, no group object exists and the four pinned bodies are live; then exactly one main block that ends
in an unconditional `RAISE EXCEPTION 'GROUPS-ANSWER <json>'`: nothing persists.

Per unit, in a subtransaction that undoes itself: the migration as committed (its statements, in order, without the
ledger row), the unit's mutation on top, then the shared checks: group setup through the product functions, every
refusal, RLS reads, the truth table (102 cells), the zero-group snapshot (predicate = `can_review_submission` for every
submitter in a brokerage with only an archived group and in one that never had a group), catalog facts, the four pins,
a second run refused, the rollback run and everything gone.

| Order | File | Units | Expected |
|---|---|---|---|
| 1 | `harness-4293p1-s0-structure.sql` | clean, M_clause_true | 3 to 8 s |
| 2 | `harness-4293p1-controls-1.sql` | clean + 9 predicate mutations | 8 to 20 s |
| 3 | `harness-4293p1-controls-2.sql` | clean + 10 write / grant / RLS / rollback mutations | 8 to 20 s |

Send (hosted test database only; never production), from the repo root, one call at a time:

1. `python3 -I supabase/tests/backlog-4293/gen.py check`.
2. Send s0, append the answer to `answers.txt`, then `python3 -I supabase/tests/backlog-4293/gen.py judge answers.txt s0`.
   **Stop unless it prints `s0: structure OK`.**
3. Send c1, then c2, appending; then `python3 -I supabase/tests/backlog-4293/gen.py judge answers.txt`.

Each call is expected to answer with an error (HTTP 400) carrying `GROUPS-ANSWER`. An HTTP 200 answer means something
committed: stop and report.

### Locks

- Each unit creates two tables with foreign keys to `public.organizations` and `public.organization_members`: SHARE ROW
  EXCLUSIVE on both until the unit ends (well under a second per unit; the whole call at most 45 s). Writes to those two
  tables from other sessions wait for it.
- The fixture writes `auth.users`, `public.users`, `public.organizations`, `public.organization_members` (row locks on
  its own new rows only).

### Tables written (all rolled back; `python3 -I gen.py footprint`)

- fixture, triggers off (`SET LOCAL session_replication_role` in the fixture DO block): `auth.users`, `public.users`,
  `public.organizations`, `public.organization_members` (20 members in four brokerages; ids `00000000-0000-4293-8000-*`,
  emails `fx4293p1-*@example.test`);
- per unit: `public.organization_groups`, `public.organization_group_members` (created by the unit, through the product
  functions and one direct row), and the rollback's `DELETE` of its own ledger row (0 rows).
- The rollback under test refuses if any version later than 20261224100000 is in the ledger.

## Apply and rollback

- Apply: `apply-20261224100000.sql` (the migration text unchanged, then its ledger row), one call. Needs 20261220190000.
- Rollback: `rollback-20261224100000.sql` drops both tables (every group and membership row is lost), the functions and
  the ledger row. It refuses while a later version is in the ledger (P2 will depend on the predicate) or if any function
  is not at this migration's body. No CASCADE: a later dependent object stops it.
