# BACKLOG-4293 P1 kit: brokerage groups (tables, write functions, the group predicate)

Generated files in this folder are written by `gen.py` (SQL text in `sqltext.py`); do not hand-edit them. This README is
hand-written.

| Migration | Generator | Apply file | Rollback |
|---|---|---|---|
| 20261230100000 (groups: tables, functions, predicate) | `gen.py` | `apply-20261230100000.sql` | `rollback-20261230100000.sql` |

Checks: `python3 -I gen.py check`, `python3 -I gen.py selftest` and the negative control
`python3 -I gen.py selftest --control-green-ok` (must exit 1). All three run in CI (Harness Python Gates, part `rest`).
Text checks in jest: `broker-portal/__tests__/migrations/brokerage-groups-4293.test.ts`.

**Rehearsed once on the test database, rolled back (2026-12-24, pm_comments 399f8314): green.** Migration md5 8346b932:
every clean unit 300/300, all 27 mutation units red on their named checks. Nothing has been applied anywhere. The truth
table in `gen.py` (`TRUTH`) is the specification the calls compare against, built on the owner's rulings below.

## What the migration adds

- `public.organization_groups` (id, organization_id, name, archived_at, created/updated by and at). A live name is unique
  per brokerage, case-insensitive. Archived groups are kept and count for nothing.
- `public.organization_group_members` (organization_id, group_id, user_id, group_role agent / broker / admin). Composite
  foreign keys: to the group in the same brokerage, and to `organization_members (organization_id, user_id)` with
  ON DELETE CASCADE (removing a member removes their group rows; existing member deletes keep working).
- RLS on both. `authenticated` has SELECT only; `anon` and `service_role` nothing; no TRUNCATE for either. Reads: a brokerage admin or IT
  admin reads the brokerage's groups and member rows; anyone reads their own member rows and the groups they are in; a
  reviewer (group role broker / admin, active broker or admin of the brokerage) of a live group also reads every
  membership row of that group, and of no other. The policy gets the reviewer's groups from
  `my_reviewed_organization_groups()` (SECURITY DEFINER, no parameter, bound to `auth.uid()`, EXECUTE `authenticated`
  only): a subquery on `organization_group_members` inside its own policy would recurse. Same pattern as
  `support_my_requester_ids()` (20261108150000). The policy is created after the functions for that reason.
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
  redefined; the pre-check and post-check assert their pins: the first three at their 4276 pins (imported from
  `backlog-4276/gen_t2.py`), `broker_report_submissions_rows_multi` at the BACKLOG-4276 q30 body `c1dc3b9c`.
- Version 20261230100000 (range 20261230100000-190000, pm_comments 1237307f; was 20261224100000, released). The pre-check
  refuses unless 20261229100000 (BACKLOG-4276 q30) is in the ledger: q30 replaces `broker_report_submissions_rows_multi`
  (08ea5308 -> c1dc3b9c) and reaches every database first (decision pm_comments 5388b491).

The group clause is true when the submitter is the viewer himself, or the viewer is a brokerage admin or IT admin, or the
brokerage has no live group, or the viewer is a broker / admin of a live group the submitter is in (any role). The
predicate ANDs it with `can_review_submission(org)`, so the own-submission arm gives an agent nothing.

## Product rules (owner rulings, questions board q36, accepted 2026-12-24; pm_comments 9696b5e1)

1. A deal follows the agent's current group, including deals under review.
2. An agent in no group is seen only by brokerage admins (once the brokerage has a live group), with a warning on the
   People page (P5).
3. A broker in no group sees only their own deals; the AI team tools return nothing for them.
4. Brokerage admins and IT admins see every group (IT admin still cannot approve or reject); a group's broker / admin
   sees only that group.
5. An agent can be in more than one group, and the reviewers of each see that agent's deals. A broker can be in more
   than one group too (one membership row per person per group).
6. A support session shows exactly what the person being helped sees (P3).

Later rulings (q37 and q40, pm_comments d995d169): a group covers its submitters whatever their group role (q37.1); a
departed agent's deals are seen by admins only once a live group exists (q37.3); a group's reviewer sees who is in his own
group (q37.4); a broker or admin of the brokerage reviews his own submission as today, with or without groups (q40).
Still open (q37.2): only brokers or admins of the brokerage can be a group's broker / admin (a separate reviewer role is
an idea, not a ruling).

Who the truth table covers beyond the obvious: A's brokers who are admin or IT admin of another organization (a brokerage
and their own personal organization) get exactly A's cells, because the wide arm reads p_org only; a suspended group
broker and a suspended brokerage admin get nothing. That second result comes from the `can_review_submission` gate (its
`member_status_grants_access`): `_org_group_clause` has no licence check, and its wide arm alone would answer true for a
suspended admin. The predicate is correct because it ANDs the two; `M_gate_dropped` proves it.

Consequence to tell the owner: the first live group a brokerage creates hides every not-yet-grouped agent from its
brokers at once; archiving the last group restores today's behaviour.

## Hosted-test calls (rolled back; sent once on 2026-12-24)

**Precondition: BACKLOG-4276 q30 (20261229100000) is applied on the test database before any of these calls.** The kit
does not apply it; every call's fixture refuses first, with `precondition 20261229100000 (BACKLOG-4276 q30) in the
ledger`, when it is missing.

Each call file is many top-level statements sent as one call (one implicit transaction): statement_timeout 45 s,
lock_timeout 3 s, idle_in_transaction_session_timeout 60 s; a fixture that refuses unless 20261220190000 is in the ledger,
20261230100000 is not, no group object exists and the four pinned bodies are live; then exactly one main block that ends
in an unconditional `RAISE EXCEPTION 'GROUPS-ANSWER <json>'`: nothing persists.

Per unit, in a subtransaction that undoes itself: the migration as committed (its statements, in order, without the
ledger row), the unit's mutation on top, then the shared checks: group setup through the product functions, every
refusal, RLS reads (the `R_roster_*` cells: who reads a group's membership), the truth table (198 cells), the zero-group snapshot (predicate = `can_review_submission` for every
submitter in a brokerage with only an archived group and in one that never had a group), catalog facts, the four pins,
a second run refused, the rollback run and everything gone.

| Order | File | Units | Measured (whole call; a unit took 0.27 to 0.54 s) |
|---|---|---|---|
| 1 | `harness-4293p1-s0-structure.sql` | clean, M_clause_true | 0.9 s |
| 2 | `harness-4293p1-controls-1.sql` | clean + 10 predicate mutations | 3.6 s |
| 3 | `harness-4293p1-controls-2.sql` | clean + 10 write / grant / RLS / rollback mutations | 4.2 s |
| 4 | `harness-4293p1-controls-3.sql` | clean + 2 own-submission and 4 membership-read mutations | 2.5 s |

Send (hosted test database only; never production), from the repo root, one call at a time:

1. `python3 -I supabase/tests/backlog-4293/gen.py check`.
2. Send s0, append the answer to `answers.txt`, then `python3 -I supabase/tests/backlog-4293/gen.py judge answers.txt s0`.
   **Stop unless it prints `s0: structure OK`.** The judge reads the file as `kt-sql` saved it (no unwrapping by hand);
   `answers/p1-s0-2026-12-24.raw` is the real first answer and a selftest case.
3. Send c1, c2, then c3, appending; then `python3 -I supabase/tests/backlog-4293/gen.py judge answers.txt`.

Each call is expected to answer with an error (HTTP 400) carrying `GROUPS-ANSWER`. An HTTP 200 answer means something
committed: stop and report.

### Locks

- Each unit creates two tables with foreign keys to `public.organizations` and `public.organization_members`: SHARE ROW
  EXCLUSIVE on both from the unit's start (other sessions' writes to those tables wait, reads do not). At the unit's
  rollback step, DROP TABLE removes those foreign keys and takes **ACCESS EXCLUSIVE** on the same two tables until the
  unit ends: reads wait too. Measured: a whole unit is 0.27 to 0.54 s, so neither lock is held longer than that per unit.
- The real migration takes only SHARE ROW EXCLUSIVE on the two tables; a real run of the rollback file takes ACCESS
  EXCLUSIVE on them (lock_timeout 3 s in both).
- The fixture writes `auth.users`, `public.users`, `public.organizations`, `public.organization_members` (row locks on
  its own new rows only).

### Tables written (all rolled back; `python3 -I gen.py footprint`)

- fixture, triggers off (`SET LOCAL session_replication_role` in the fixture DO block): `auth.users`, `public.users`,
  `public.organizations`, `public.organization_members` (28 member rows in six organizations, two of them suspended; ids `00000000-0000-4293-8000-*`,
  emails `fx4293p1-*@example.test`);
- per unit: `public.organization_groups`, `public.organization_group_members` (created by the unit, through the product
  functions and one direct row), and the rollback's `DELETE` of its own ledger row (0 rows).
- The rollback under test refuses if any version later than 20261230100000 is in the ledger.

## Apply and rollback

- Apply: `apply-20261230100000.sql` (the migration text unchanged, then its ledger row), one call. Needs 20261220190000 and 20261229100000 (q30).
- After the commit: `postcheck-20261230100000.sql` (generated; read-only; one row; has NOT run yet). Pass: `all_ok` true,
  `failed` empty. It asserts every row of the migration's own post-check, the ledger row, and for the two tables the owner,
  RLS on and not forced, exact grants, columns, constraints and indexes, and for the eight functions volatility and exact
  EXECUTE grants. It names only this migration's objects and the four bodies it pins, so later migrations do not turn it red.
  A policy's text as the server prints it is not known offline: the file asserts the words of each arm and returns
  `policy_md5`. Record those values from the first committed apply in `POLICY_MD5` (`gen.py`); from then on they are
  asserted. Until then `policies_unpinned` names them.
- Rollback: `rollback-20261230100000.sql` drops both tables (every group and membership row is lost), the functions and
  the ledger row. It refuses while a later version is in the ledger (P2 will depend on the predicate) or if any function
  is not at this migration's body. No CASCADE: a later dependent object stops it.

## For P2 and P3 (from the SR review of PR 3816, pm_comments 449bbbc4)

- **UPDATE policy (P2):** `transaction_submissions_update_public` allows brokers and admins only today. P2 must AND
  `can_review_submission_of` into it and never replace its role list with the predicate, or IT admins gain approve /
  reject (ruling 4).
- **Anon reads (P2):** `transaction_submissions_select_public` is `TO authenticated` (since 20261008120000:89), so anon
  never evaluates it; P2 keeps that role list and its pre-check refuses on any other. See `README-p2.md`.
- **Cost (P2):** the predicate is SECURITY DEFINER with a search_path, so it is never inlined and runs per row with
  per-row arguments (about two extra function calls and three index probes per row). P2 runs EXPLAIN (ANALYZE, BUFFERS)
  of the submissions list as a group broker, a no-group broker and an admin, and the 4276 T5 cost check, and records
  the delta.
- **Support sessions (P3):** the service-role wrapper around `_org_group_clause` must be SECURITY DEFINER and must add
  the licence-status and billing checks itself (the clause has neither; only `can_review_submission` does).

## Production list

An entry of the production release list, sitting 4: `../backlog-4272-release/gen_4293s4.py`. The marker at the end of line 1 of
`apply-20261230100000.sql` was added for that list; without it the file is the one sent on the hosted test database. `postcheck-20261230100000.sql` of
this folder is not listed: it returns a row and does not raise. The list has a read that asks its terms and raises.
`DRAFT-ROLLBACK-LIST-20261230100000.txt` is made by the same generator. Its rollback drops every group row and does not look whether there are any; the read before it in the draft
rollback lists does and refuses.
