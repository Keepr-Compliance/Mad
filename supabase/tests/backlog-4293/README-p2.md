# BACKLOG-4293 P2 kit: the group predicate in the submission readers

Generated files are written by `gen_p2.py` (it imports P1's `gen.py` and never writes P1's files); do not hand-edit
them. This README is hand-written. P1's `README.md` is unchanged on purpose; its "For P2 and P3" note that the SELECT
policy is `TO public` is out of date (see "Anon" below).

| Migration | Generator | Apply file | Rollback |
|---|---|---|---|
| 20261230110000 (the readers) | `gen_p2.py` | `apply-20261230110000.sql` | `rollback-20261230110000.sql` |

Checks: `python3 -I gen_p2.py check`, `python3 -I gen_p2.py selftest` and the negative control
`python3 -I gen_p2.py selftest --control-green-ok` (must exit 1). All three run in CI (Harness Python Gates, part `rest`).
Text checks in jest: `broker-portal/__tests__/migrations/brokerage-groups-4293-p2.test.ts`.

**s0 was sent once to the test database, rolled back (2026-12-24, pm_comments 399f8314): red, 71 of 2,081 checks, and too
slow (two units, 22.1 s).** The red was a defect of this kit, not of the migration (md5 96d77ec8, unchanged): the fixture
wrote the `submission_attempts` rows under random ids, so the `ATT_` probes could not map any row back to its key and
answered `[]`. The files below are the corrected, cheaper kit and have NOT been sent. The truth tables come from a model of the predicate (`pred` in
`gen_p2.py`) that the generator checks cell by cell against P1's specification (`gen.TRUTH`) before writing anything.

## What the migration changes

Each reader's reviewer check becomes `can_review_submission_of(organization_id, submitter)` (P1) instead of the
brokerage-wide `can_review_submission(organization_id)`. Each text is taken from the migration that last defined it:

| Reader | Taken from | Change |
|---|---|---|
| policy `transaction_submissions_select_public` | `20260925073000_backlog_3477:136-139` (roles `authenticated` since `20261008120000_backlog_3759:89`) | USING: own, or the predicate. Roles unchanged. |
| policy `transaction_submissions_update_public` | ALTER `20261020220000_backlog_4019:235-257` (created `20261004213050_backlog_3725:97`, `TO public`) | the predicate ANDed into the reviewer arm of USING and of WITH CHECK; the broker / admin role list stays, so IT admins still cannot approve or reject. Roles unchanged. |
| policy `submission_attempts_select` | ALTER `20261105110000_backlog_4144:80-85` | own, or the predicate on the attempt's `user_id`, or the report-access arm (a separate OR, outside the predicate). |
| `guard_status_history_append_only` (trigger, INVOKER) | `20260929130000_backlog_3608:33-122`, gate `:63` | gate on `OLD.submitted_by` |
| `set_submission_checklist_reviewer_check` | `20260929120000_backlog_3607:144-237`, read `:165`, gate `:175` | read selects `ts.submitted_by`; gate |
| `add_submission_checklist_at_review` | `20261001054306_backlog_3618:331-449`, read `:356`, gate `:362` | read selects `ts.submitted_by`; gate |
| `remove_submission_checklist_at_review` | `20261031230000_backlog_3968:294-395`, read `:327`, gate `:333` | read selects `ts.submitted_by`; gate |
| `restore_submission_checklist_at_review` | `20260929120000_backlog_3607:818-954`, read `:846` (already has it), gate `:853` | gate |

The function headers (arguments, mode, search_path), owner and grants are unchanged (CREATE OR REPLACE keeps the ACL;
the pre- and post-check assert it). No grant, revoke, drop, new policy or row write. The pre-check refuses unless
20261230100000 is in the ledger, every P1 body and every reader is at the body above, the SELECT / UPDATE / ALL
policies on both tables are exactly the three named here plus `service_role_full_access_submissions`, and the 4276 pins
hold. Policy expressions cannot be pinned offline (Postgres deparses them), so those pre-checks are structural; s0's
baseline records the live fingerprints.

A brokerage with no live group: the predicate equals `can_review_submission(org)`. Every term of that gate (role in
broker / admin / it_admin, licence active, billing on) is already in the UPDATE policy's reviewer arm or wider, so ANDing
it in narrows nothing there.

A person's own submission (owner ruling q40, pm_comments d995d169): the predicate also equals `can_review_submission(org)`
there, with or without groups (P1's own-submission arm, inside the role gate). So a broker or admin approves and reviews
his own deal exactly as today in all eight readers; an agent does not (the gate is false for him, and an agent's own row
is updatable only while it is uploading, as today); an IT admin still cannot approve his own deal (the role list). P2's
SQL text does not change for this: the case is in one place, P1's `_org_group_clause`.

## Anon

- `transaction_submissions_select_public` is `TO authenticated` (3759:89), not `TO public`: anon never evaluates it. The
  migration keeps it so; the pre-check refuses on any other role list. Dropping that (re-targeting it `TO public`) makes
  anon evaluate a function it cannot execute: control `M_select_to_public`, cell `A_anon_select`.
- `transaction_submissions_update_public` is `TO public` and already calls `org_billing_service_off`, which anon cannot
  execute (4019:99-100): an anon UPDATE already ends in 42501 whenever anon holds UPDATE on the table, before and after P2.
- The harness reads anon's SELECT and UPDATE before anything is applied and requires the same answer after (rows, or
  the same SQLSTATE). s0 records whether anon holds SELECT; if it does not, `M_select_to_public` cannot be told from
  clean and the judge says so.

## Hosted-test calls (corrected kit: WRITTEN, NOT SENT)

Each call: statement_timeout 30 s, lock_timeout 3 s, idle_in_transaction_session_timeout 60 s; P1's fixture (refuses
unless 20261220190000 is applied and 20261230100000 is not) plus P2's rows (refuses if 20261230110000 is applied or a
reader is not at its current body); then one main block ending in `RAISE EXCEPTION 'GROUPS2-ANSWER <json>'`.

**Precondition: BACKLOG-4276 q30 (20261229100000) is applied on the test database first** (P1's fixture refuses
otherwise; this kit does not apply it). **The kit runs only while P1 is NOT applied on the test database** (each unit applies P1 itself, then P1's ledger row,
then P2).

Before any unit (`$base4293p2$`): every reader as today, for every persona, in OG, OZ and OE; anon's SELECT / UPDATE;
policy and function fingerprints. Per unit, in a subtransaction that undoes itself: P1, P1's ledger row, P2, the
mutation; then

1. `Z0_*`: OG, before any group exists: every reader equals the baseline (zero live groups behave as today);
2. groups through P1's functions (P1's setup: A, B live; C archived; Z in OZ archived);
3. per-reader truth tables for OG: `SEL_`, `ATT_` (one cell per row per viewer), `UPD_` (every row the UPDATE policy
   admits: a constant SET with no WHERE, so the SELECT policy does not mask it), `TRG_` (the owner writes review_notes on
   his own uploading row), `WCK_` (the owner moves his own uploading row to approved: WITH CHECK), `TRX_` and `WCX_` (one reader
   alone: the guard with the SELECT and UPDATE policies put back inside the probe; WITH CHECK with the guard switched off
   and SELECT put back, the row handed to another submitter. Without that the readers in front hide the one measured), `FN_<tick|add|rm|rs>_`
   (each function on an approved deal: T = past the reviewer gate, the status gate answers; F = `not_authorized`);
4. `Z1_*`: OZ (only an archived group) and OE (never a group): every reader equals the baseline, plus their truth cells;
5. `A_anon_*`; `B_*`: the baseline equals the model of today's rules (the fixture is what it claims);
6. catalog (`G_*`): bodies, modes, grants, policy role sets, predicate in place, role list kept, report arm kept, P1 and
   4276 bodies unchanged;
7. a second run refuses; the rollback runs and restores every function fingerprint and policy fingerprint to the
   baseline; P1 stays.

s0 runs all of it clean, in two units (`clean_zero`: 1, 4, 5; `clean_groups`: 3, 6, 7) so that neither holds the locks for the
whole matrix. c1 to c4 run clean the families their mutation units use, so every named check is shown green in the call
where it must go red. In `Z0_` the four functions are probed on two deals (another person's and the viewer BN's own):
before any group exists the answer depends on nothing else. A mutation unit runs the group setup, the probe families its named checks
belong to, the catalog checks and the rollback (`unit_families` in `gen_p2.py`); the judge knows how many checks each
unit must record. Every probe runs in its own block that is always undone, so cells do not depend on order. Checks are
rows of a temporary table. The answer is compact: per unit the check count, the failing checks (first 40, and counted by
kind), the controls' named checks and `ms`, the time of each phase (apply, setup, each probe family, catalog, rollback).

| Order | File | Units | Projected (not measured) |
|---|---|---|---|
| 1 | `harness-4293p2-s0-structure.sql` | clean_zero, clean_groups, M_sel_orgwide | 10.9 s |
| 2 | `harness-4293p2-controls-1.sql` | clean, M_upd_orgwide, M_upd_using_orgwide, M_upd_check_orgwide, M_upd_roles_replaced | 5.1 s |
| 3 | `harness-4293p2-controls-2.sql` | clean, M_select_to_public, M_att_orgwide, M_att_report_arm_dropped, M_trg_orgwide | 5.3 s |
| 4 | `harness-4293p2-controls-3.sql` | clean, M_tick_orgwide, M_tick_wrong_submitter, M_add_orgwide, M_rm_orgwide | 9.5 s |
| 5 | `harness-4293p2-controls-4.sql` | clean, M_rs_orgwide, M_rb_keeps_select, M_own_dropped, M_own_ungated, M_upd_own_any_role | 15.6 s |
| 6 | `harness-4293p2-cost.sql` | cost | at most 14 s |

How the projection is made: every millisecond of the first kit's clean unit (9,754 ms) beyond P1's own clean unit (544 ms)
is charged to its 615 probes: 15.0 ms a probe. A unit = 0.54 s + 15.0 ms x its probes; a call = 1.58 s (everything
outside the units in the first s0) + its units. If the row-reading probes (SEL, ATT, UPD) carried all of it instead, no
call would pass 17 s either. Where those milliseconds go is NOT proven: the likely part is the predicate itself, called once
per row, with every SQL function nested in it planned again on each call (measured read-only on the test database:
`can_review_submission` alone 0.20 ms a call); recording the checks is not it (500 appends to one jsonb value: 21 ms). The
`ms` of the next s0 will say. Re-project from it before sending c1 to c4. The `UPD_` probes scan the whole table
(`n_submissions` in the meta; 36 on 2026-12-24). A unit is skipped (and judged a failure) after 22 s of call time.

Send (hosted test database only; never production), from the repo root, one call at a time:

1. `python3 -I supabase/tests/backlog-4293/gen_p2.py check`.
2. Send s0, append the answer to `answers-p2.txt`, then `python3 -I supabase/tests/backlog-4293/gen_p2.py judge answers-p2.txt s0`.
   **Stop unless it prints `s0: structure OK`.** The judge reads the file as `kt-sql` saved it (no unwrapping by hand);
   `answers/p2-s0-2026-12-24.raw` is the real first (red) answer and a selftest case.
3. Send c1, c2, c3, c4, k, appending; then `python3 -I supabase/tests/backlog-4293/gen_p2.py judge answers-p2.txt`.

Each call is expected to answer with an error (HTTP 400) carrying `GROUPS2-ANSWER`. HTTP 200 means something committed:
stop and report.

### Controls (each names the cells that must go red)

| Unit | What it breaks | Must go red |
|---|---|---|
| M_sel_orgwide | the SELECT policy back to brokerage-wide | SEL_OG_BA_S_OG_SB, SEL_OG_BN_S_OG_SA, SEL_OG_BC_A_OG_SN, G_select_predicate |
| M_upd_orgwide | the UPDATE policy back to brokerage-wide | UPD_OG_BA_S_OG_SB, UPD_OG_BB_S_OG_SA, WCX_OG_BA_SB |
| M_upd_using_orgwide | USING only | UPD_OG_BA_S_OG_SA, UPD_OG_BB_S_OG_SB (the check then refuses the whole statement) |
| M_upd_check_orgwide | WITH CHECK only (the likely wrong build) | WCX_OG_BA_SB, WCX_OG_BN_SB (a row approved into another group's submitter) |
| M_upd_roles_replaced | the role list REPLACED by the predicate | UPD_OG_IT_S_OG_SA, UPD_OG_IT_S_OG_SN (IT admin gains approve), G_update_roles_kept |
| M_select_to_public | the anon-safe handling dropped | A_anon_select, G_polset_transaction_submissions |
| M_att_orgwide | attempts back to brokerage-wide | ATT_OG_BA_T_OG_SB, ATT_OG_BN_T_OG_SA |
| M_att_report_arm_dropped | the report-access arm removed | G_att_report_arm (catalog only: no internal-report persona in the fixture) |
| M_trg_orgwide | the guard trigger back to brokerage-wide | TRX_OG_BN_SA, TRX_OG_BA_SB |
| M_own_dropped | P1's own-submission arm dropped | UPD_OG_BN_S_OG_BN, UPD_OG_BC_S_OG_BC, WCK_OG_BN, TRG_OG_BN, FN_<f>_OG_BN_BN |
| M_own_ungated | P1's own-submission arm outside the role gate (agents) | TRG_OG_AG, FN_<f>_OG_SA_SA |
| M_upd_own_any_role | the own case put beside the UPDATE policy's role list | WCK_OG_IT, UPD_OG_IT_S_OG_IT (an IT admin approves his own deal) |
| M_tick_orgwide / M_add_orgwide / M_rm_orgwide / M_rs_orgwide | one reviewer function back to brokerage-wide | FN_<f>_OG_BA_SB, FN_<f>_OG_BN_SA, FN_<f>_OG_BC_S2 |
| M_tick_wrong_submitter | the tick passes the caller as the submitter | FN_tick_OG_BA_SB, FN_tick_OG_BB_SA |
| M_rb_keeps_select | the rollback leaves the narrowed SELECT policy | RB_select_restored |

### Cost (call k): UNMEASURED

OG grows by N = 500 submitted rows (SA, SB, SN, S2 in turn), then by another 500. Before any unit: EXPLAIN (ANALYZE,
BUFFERS) of the submissions list (`SELECT id, status, created_at ... WHERE organization_id = OG ORDER BY created_at DESC`)
as BA (group broker), BN (broker in no group) and AD (admin), under today's policy, at N and 2N. In the unit (P1 + P2,
groups set up): the same at 2N, then with the second batch deleted, at N. Thresholds, per viewer:

- `K_linear_*`: buffer hits at 2N < 3 x hits at N (per-row, not quadratic);
- `K_delta_*`: execution time at 2N <= 4 x today's at 2N + 25 ms.

Known leniency: the N reading comes after a DELETE in the same transaction, so the dead rows are still visited and
inflate hits at N (the ratio check is easier to pass than a clean N would make it). The negative control for the
thresholds is judge-level only (selftest plant), not a runtime mutant.

The predicate is SECURITY DEFINER with a search_path, so it is never inlined and runs per row with per-row arguments; the
old policy's `can_review_submission` already ran per row. **Expect `K_delta_*` to be close or red:** the first s0 suggests
the new predicate costs several times the old one per row (not proven; this call measures it). The 4276 T5 cost check (`_mcp_team_visible` as mcp_reader)
also reads this policy and will see the new per-row cost: re-run it at P4. Not measured anywhere yet.

### Locks

- Each unit: P1's SHARE ROW EXCLUSIVE on `public.organizations` and `public.organization_members` (these units do not
  run P1's rollback, so not its ACCESS EXCLUSIVE); P2's ALTER POLICY
  takes **ACCESS EXCLUSIVE on `public.transaction_submissions` and `public.submission_attempts` until the unit ends**:
  other sessions' reads AND writes of those two tables wait meanwhile. Measured on the first kit: 9.8 and 10.8 s per
  unit. Projected now: at most 3.9 and 4.6 s in s0's clean units, 0.8 to 3.9 s in the others' clean unit, 0.5 to 1.3 s
  in most mutation units (3.9 and 3.6 s in M_own_dropped and M_own_ungated).
- The baseline block (before the units) and the `TRX_` / `WCX_` probes also run ALTER POLICY / DISABLE TRIGGER on
  `public.transaction_submissions` inside undone blocks: ACCESS EXCLUSIVE for each probe (milliseconds).
- The fixture: row locks on its own new rows for the whole call.
- The real migration: the same ACCESS EXCLUSIVE locks until it commits (the policy statements come last; lock_timeout
  3 s, so a session holding either table makes it refuse: retry).

### Tables written (all rolled back; `python3 -I gen_p2.py footprint`)

- fixture, triggers off (`SET LOCAL session_replication_role` inside the fixture DO blocks): P1's (`auth.users`,
  `public.users`, `public.organizations`, `public.organization_members`) plus `public.organization_plans` (OG, OZ, OE:
  the highest tier, `transaction_checklists` on), `public.transaction_submissions` (33 rows), `public.submission_checklists`
  and `public.submission_checklist_items` (9 each), `public.submission_attempts` (16); ids `00000000-0000-4293-8002-*`;
- per unit: P1's tables and group rows, P1's ledger row in `supabase_migrations.schema_migrations`;
- probes: UPDATE of `public.transaction_submissions` as authenticated / anon, and the four reviewer functions (each stops
  at its reviewer or status gate before writing), every one inside a block that is always undone;
- call k: 1,000 more `transaction_submissions` rows (triggers off), and a DELETE of the second 500 inside the unit.

## Apply and rollback

- Apply: `apply-20261230110000.sql` (the migration text unchanged, then its ledger row), one call. Needs 20261230100000.
- Rollback: `rollback-20261230110000.sql` puts the five function bodies and three policy expressions back as the
  migrations above wrote them; no row changes. Refuses unless every function is at P2's body and every policy has the
  predicate, or if a later version is in the ledger. P1's rollback in turn refuses while this version is in the ledger.

## For P3

- Support sessions read through the service-role client (no `auth.uid()`): they bypass every reader here. P3's wrapper
  over `_org_group_clause` must be SECURITY DEFINER and add the licence and billing checks.
- `broker-portal` `reviewAccess.ts:51` still calls `can_review_submission(org)` per organization: the portal's own review
  gate must move to the per-submission predicate.
- Not covered at runtime here: the report-access arm of `submission_attempts_select` (no internal-report persona).
