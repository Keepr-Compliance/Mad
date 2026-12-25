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

**State (2026-12-24): rehearsed on the test database, rolled back, green (pm_comments 74a17e03): s0, the cost call, c1 to c5,
migration md5 4e79edda.** Changed since and NOT run: c5 with three more mutants, and `postcheck-20261230110000.sql`.
The migration was rewritten on a measurement.
The first draft (md5 96d77ec8) asked the row predicate `can_review_submission_of` once per row. Its kit ran twice for s0
(399f8314 red by a fixture defect, e4bb8150 green) and once for the cost call (69099af9, "The decision" below). The real
answers are in `answers/`, kept as history: the judge refuses them for the present migration. The truth tables come from a model of the predicate (`pred` in
`gen_p2.py`) that the generator checks cell by cell against P1's specification (`gen.TRUTH`) before writing anything.

## What the migration changes

Eight readers stop asking "is the caller a reviewer of this brokerage" (`can_review_submission(organization_id)`) and ask
the group rule of P1. Two new functions compute, for the caller, what he may review:

- `my_fully_reviewed_organizations()`: the organizations where he is a reviewer (`can_review_submission`) and an admin / IT
  admin, or where no live group exists;
- `my_reviewable_submitters()`: the (organization, submitter) pairs of the live groups he reviews, plus his own pair where
  he is a reviewer.

Both: no parameter, STABLE, SECURITY DEFINER, `search_path ''`, bound to `auth.uid()`, REVOKE ALL from PUBLIC, anon,
authenticated and service_role, EXECUTE `authenticated` only. Together they answer exactly what
`can_review_submission_of(organization_id, submitter)` answers (`SP_*` checks it pair by pair).

**Where many rows are judged the policy reads the sets; where one row is judged the predicate stays.** Each text is taken from
the migration that last defined it:

| Reader | Taken from | Now | Who asks, and for how many rows |
|---|---|---|---|
| policy `transaction_submissions_select_public` | `20260925073000_backlog_3477:136-139` (roles `authenticated` since `20261008120000_backlog_3759:89`) | sets: own, or the sets | the Submissions list reads every deal of the brokerage; `allowedOrgs.ts:52` reads without an organization filter; the comment, message, attachment and checklist policies, the Submissions report and the AI team tools read through it |
| policy `transaction_submissions_update_public`, USING and WITH CHECK | ALTER `20261020220000_backlog_4019:235-257` (created `20261004213050_backlog_3725:97`, `TO public`) | sets, ANDed into both reviewer arms; the broker / admin role list stays | one row per approve / reject, but a policy is judged on every row the statement reaches, and the two arms should read as the SELECT policy does |
| policy `submission_attempts_select` | ALTER `20261105110000_backlog_4144:80-85` | sets on `user_id`; the report-access arm stays a separate OR | one row per attempt, read in lists; grows with every submission |
| `guard_status_history_append_only` (trigger, INVOKER) | `20260929130000_backlog_3608:33-122`, gate `:63` | predicate on `OLD.submitted_by` | the one row being updated, and only when a review field changes |
| `set_submission_checklist_reviewer_check` | `20260929120000_backlog_3607:144-237`, read `:165`, gate `:175` | predicate; the read selects `ts.submitted_by` | one item's submission per call |
| `add_submission_checklist_at_review` | `20261001054306_backlog_3618:331-449`, read `:356`, gate `:362` | predicate; the read selects `ts.submitted_by` | one submission per call |
| `remove_submission_checklist_at_review` | `20261031230000_backlog_3968:294-395`, read `:327`, gate `:333` | predicate; the read selects `ts.submitted_by` | one submission per call |
| `restore_submission_checklist_at_review` | `20260929120000_backlog_3607:818-954`, read `:846` (already has it), gate `:853` | predicate | one submission per call |

For one row the predicate costs under a millisecond (0.8 ms measured), names the row it judges, and refuses NULL plainly;
reading two sets there would be longer and no faster. The report functions (`broker_report_submissions_rows_multi`,
`broker_report_scope`, `org_report_scope`) are not among the eight and are not changed: they run as the caller, so the rows
narrow through the SELECT policy.

The headers (arguments, mode, search_path), owner and grants of the five existing functions are unchanged (CREATE OR REPLACE keeps the ACL;
the pre- and post-check assert it). Besides the two functions with their own REVOKE and GRANT: no grant, revoke, drop, new policy or row write. The pre-check refuses unless
20261230100000 is in the ledger, every P1 body and every reader is at the body above, the SELECT / UPDATE / ALL
policies on both tables are exactly the three named here plus `service_role_full_access_submissions`, and the 4276 pins
hold. Policy expressions cannot be pinned offline (Postgres deparses them), so those pre-checks are structural; s0's
baseline records the live fingerprints.

A brokerage with no live group: the predicate equals `can_review_submission(org)`. Every term of that gate (role in
broker / admin / it_admin, licence active, billing on) is already in the UPDATE policy's reviewer arm or wider, so ANDing
it in narrows nothing there.

A person's own submission (owner ruling q40, pm_comments d995d169): the predicate also equals `can_review_submission(org)`
there, with or without groups (P1's own-submission arm, inside the role gate; the own pair in `my_reviewable_submitters()`). So a broker or admin approves and reviews
his own deal exactly as today in all eight readers; an agent does not (the gate is false for him, and an agent's own row
is updatable only while it is uploading, as today); an IT admin still cannot approve his own deal (the role list).

## Anon

- `transaction_submissions_select_public` is `TO authenticated` (3759:89), not `TO public`: anon never evaluates it. The
  migration keeps it so; the pre-check refuses on any other role list. Dropping that (re-targeting it `TO public`) makes
  anon evaluate a function it cannot execute: control `M_select_to_public`, cell `A_anon_select`.
- `transaction_submissions_update_public` is `TO public` and already calls `org_billing_service_off`, which anon cannot
  execute (4019:99-100): an anon UPDATE already ends in 42501 whenever anon holds UPDATE on the table, before and after P2.
- The harness reads anon's SELECT and UPDATE before anything is applied and requires the same answer after (rows, or
  the same SQLSTATE). s0 records whether anon holds SELECT; if it does not, `M_select_to_public` cannot be told from
  clean and the judge says so.

## Hosted-test calls (ran green once, 74a17e03; c5 has three new units since)

Each call: statement_timeout 30 s, lock_timeout 3 s, idle_in_transaction_session_timeout 60 s; P1's fixture (refuses
unless 20261220190000 is applied and 20261230100000 is not) plus P2's rows (refuses if 20261230110000 is applied or a
reader is not at its current body); then one main block ending in `RAISE EXCEPTION 'GROUPS2-ANSWER <json>'`.

**Precondition: BACKLOG-4276 q30 (20261229100000) is applied on the test database first** (P1's fixture refuses
otherwise; this kit does not apply it). **The kit runs only while P1 is NOT applied on the test database** (each unit applies P1 itself, then P1's ledger row,
then P2).

Before any unit (`$base4293p2$`): every reader as today, for every persona, in OG, OZ, OE and OV; anon's SELECT / UPDATE;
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
   and `SP_<person>`: for every person of the fixture, over every (brokerage, submitter) pair (every member of every
   brokerage, himself included, and one who left), the two sets and `can_review_submission_of` must not differ once;
4. `Z1_*`: OZ (only an archived group), OE (never a group) and OV (service off: its deal is canceled): every reader equals
   the baseline, plus their truth cells;
5. `A_anon_*`; `B_*`: the baseline equals the model of today's rules (the fixture is what it claims);
6. catalog (`G_*`): bodies, modes, grants, policy role sets, the two sets (body, mode, EXECUTE) and their use in each policy, role list kept, report arm kept, P1 and
   4276 bodies unchanged;
7. a second run refuses; the rollback runs and restores every function fingerprint and policy fingerprint to the
   baseline; P1 stays.

s0 runs all of it clean, in two units (`clean_zero`: 1, 4, 5; `clean_groups`: 3, 6, 7) so that neither holds the locks for the
whole matrix. c1 to c5 run clean the families their mutation units use, so every named check is shown green in the call
where it must go red. In `Z0_` the four functions are probed on two deals (another person's and the viewer BN's own):
before any group exists the answer depends on nothing else. A mutation unit runs the group setup, the probe families its named checks
belong to, the catalog checks and the rollback (`unit_families` in `gen_p2.py`); the judge knows how many checks each
unit must record. Every probe runs in its own block that is always undone, so cells do not depend on order. Checks are
rows of a temporary table. The answer is compact: per unit the check count, the failing checks (first 40, and counted by
kind), the controls' named checks and `ms`, the time of each phase (apply, setup, each probe family, catalog, rollback).

| Order | File | Units | Projected: whole call, longest unit |
|---|---|---|---|
| 1 | `harness-4293p2-s0-structure.sql` | clean_zero, clean_groups, M_sel_orgwide | 5.9 s, 2.3 s |
| 2 | `harness-4293p2-cost.sql` | cost_10x, cost_slow_set, cost_100x, cost_100x_row | about 6.5 s, 2.1 s |
| 3 | `harness-4293p2-controls-1.sql` | clean, M_upd_orgwide, M_upd_using_orgwide, M_upd_check_orgwide, M_upd_roles_replaced | 3.2 s, 0.3 s |
| 4 | `harness-4293p2-controls-2.sql` | clean, M_select_to_public, M_att_orgwide, M_att_report_arm_dropped, M_trg_orgwide | 3.3 s, 0.4 s |
| 5 | `harness-4293p2-controls-3.sql` | clean, M_tick_orgwide, M_tick_wrong_submitter, M_add_orgwide, M_rm_orgwide | 4.6 s, 1.0 s |
| 6 | `harness-4293p2-controls-4.sql` | clean, M_rs_orgwide, M_rb_keeps_select, M_own_dropped, M_own_ungated, M_upd_own_any_role | 8.1 s, 2.1 s |
| 7 | `harness-4293p2-controls-5.sql` | clean, the twelve M_set_* | about 12 s (9.1 measured with nine), 1.2 s |

Projection, from the s0 of e4bb8150 (4.58 s) and the cost call of 69099af9: 1.75 s outside the units; a unit = 0.24 s (apply,
setup, catalog, rollback) + 4.8 ms a probe + 0.77 s where the `SP_` checks run (29 people x 33 pairs x 0.8 ms for the row
predicate they compare with). The probes were measured with the row predicate in the policies, so the sets can only make
them cheaper. A unit is skipped (and judged a failure) after 22 s of call time.

Send (hosted test database only; never production), from the repo root, one call at a time:

1. `python3 -I supabase/tests/backlog-4293/gen_p2.py check`.
2. Send s0, append the answer to `answers-p2.txt`, then `python3 -I supabase/tests/backlog-4293/gen_p2.py judge answers-p2.txt s0`.
   **Stop unless it prints `s0: structure OK`.** The judge reads the file as `kt-sql` saved it (no unwrapping by hand);
   the files in `answers/` are real answers of earlier kits and selftest cases.
3. Send k and judge it alone (`judge <file> k`): **stop unless it prints `P2 k: OK`.** Then c1 to c5, appending; then `python3 -I supabase/tests/backlog-4293/gen_p2.py judge answers-p2.txt`.

Each call is expected to answer with an error (HTTP 400) carrying `GROUPS2-ANSWER`. HTTP 200 means something committed:
stop and report.

### Controls (each names the cells that must go red)

| Unit | What it breaks | Must go red |
|---|---|---|
| M_sel_orgwide | the SELECT policy back to brokerage-wide | SEL_OG_BA_S_OG_SB, SEL_OG_BN_S_OG_SA, SEL_OG_BC_A_OG_SN, G_select_sets |
| M_upd_orgwide | the UPDATE policy back to brokerage-wide | UPD_OG_BA_S_OG_SB, UPD_OG_BB_S_OG_SA, WCX_OG_BA_SB |
| M_upd_using_orgwide | USING only | UPD_OG_BA_S_OG_SA, UPD_OG_BB_S_OG_SB (the check then refuses the whole statement) |
| M_upd_check_orgwide | WITH CHECK only (the likely wrong build) | WCX_OG_BA_SB, WCX_OG_BN_SB (a row approved into another group's submitter) |
| M_upd_roles_replaced | the role list REPLACED by the sets | UPD_OG_IT_S_OG_SA, UPD_OG_IT_S_OG_SN (IT admin gains approve), G_update_roles_kept |
| M_select_to_public | the anon-safe handling dropped | A_anon_select, G_polset_transaction_submissions |
| M_att_orgwide | attempts back to brokerage-wide | ATT_OG_BA_T_OG_SB, ATT_OG_BN_T_OG_SA |
| M_att_report_arm_dropped | the report-access arm removed | G_att_report_arm (catalog only: no internal-report persona in the fixture) |
| M_trg_orgwide | the guard trigger back to brokerage-wide | TRX_OG_BN_SA, TRX_OG_BA_SB |
| M_own_dropped | P1's own-submission arm dropped | TRG_OG_BN, FN_<f>_OG_BN_BN, SP_BN |
| M_own_ungated | P1's own-submission arm outside the role gate (agents) | TRG_OG_AG, FN_<f>_OG_SA_SA |
| M_upd_own_any_role | the own case put beside the UPDATE policy's role list | WCK_OG_IT, UPD_OG_IT_S_OG_IT (an IT admin approves his own deal) |
| M_tick_orgwide / M_add_orgwide / M_rm_orgwide / M_rs_orgwide | one reviewer function back to brokerage-wide | FN_<f>_OG_BA_SB, FN_<f>_OG_BN_SA, FN_<f>_OG_BC_S2 |
| M_tick_wrong_submitter | the tick passes the caller as the submitter | FN_tick_OG_BA_SB, FN_tick_OG_BB_SA |
| M_rb_keeps_select | the rollback leaves the narrowed SELECT policy | RB_select_restored |
| M_set_orgs_any_caller | first set not bound to the caller | SEL_OG_BA_S_OG_SB, SP_BA, G_set_body_... |
| M_set_pairs_any_caller | second set not bound to the caller | SEL_OG_BN_S_OG_SA, SP_BN, G_set_body_... |
| M_set_invoker | first set SECURITY INVOKER: a broker in no group cannot see that groups exist and reads the whole brokerage | SEL_OG_BN_S_OG_SA, SP_BN, G_set_mode_... |
| M_set_own_lost | the own pair lost (q40) | UPD_OG_BN_S_OG_BN, WCK_OG_BN, SP_BN |
| M_set_archived_pairs | an archived group still gives its reviewer its members | SEL_OG_BC_S_OG_SC, SP_BC |
| M_set_archived_counts | an archived group counts as a group | Z1_SEL_OZ_BZ, SP_BZ |
| M_set_ended_reviewer | a suspended reviewer, or an org agent listed as broker, keeps the pairs | SEL_OG_BS_S_OG_SA, SEL_OG_AGB_S_OG_SA, SP_BS |
| M_set_service_off | the first set without the reviewer check | Z1_SEL_OV_BV, SP_BV, SP_AE |
| M_set_own_any_caller | the own pair not bound to the caller (the likeliest wrong build): every reviewer gets the whole brokerage | SEL_OG_BN_S_OG_SA, SP_BN |
| M_set_group_agent | the group role list lost: a broker listed as agent of a group reviews it | SEL_OG_BAG_S_OG_SA, SP_BAG |
| M_set_broker_full | broker added to the wide roles | SEL_OG_BN_S_OG_SA, SP_BN |
| M_set_grant_anon | the second set executable by anon | G_set_exec_... |
| cost_slow_set (call k) | the sets tied to the row, so computed again for every row: right answers, slow | the cost rules (the truth tables cannot see it) |

### The decision: sets in the policies (measured 2026-12-24, pm_comments 69099af9; rule written before, 4d7fb54e)

One rolled-back call on the test database: read 1 of the Submissions page, execution ms [shared buffer hits].

| Viewer | Deals | Today's policy | First draft: the predicate per row | Sets |
|---|---|---|---|---|
| group reviewer (BA) | 16 | 2.38 [62] | 13.04 [202] | 1.97 [30] |
| group reviewer (BA) | 214 | 26.12 [933] | 164.73 [2,880] | 2.23 [36] |
| group reviewer (BA) | 2,194 | 330.52 [8,905] | 1,766.83 [29,670] | 4.19 [93] |
| broker in no group (BN) | 16 | 2.18 [58] | 11.88 [128] | 1.52 [22] |
| broker in no group (BN) | 214 | 25.37 [856] | 163.50 [1,916] | 1.83 [28] |
| broker in no group (BN) | 2,194 | 331.86 [8,827] | 1,733.08 [19,787] | 3.27 [79] |
| admin (AD) | 16 | 2.34 [66] | 13.21 [98] | 0.64 [9] |
| admin (AD) | 214 | 26.04 [864] | 163.40 [1,292] | 0.92 [15] |
| admin (AD) | 2,194 | 330.32 [8,835] | 1,693.21 [13,223] | 3.10 [66] |

The predicate per row cost 0.77 to 0.81 ms a deal, 5.1 to 5.3 times today; the sets 0.002 ms a deal. The sets gave the same
1,121 answers. Branch (b) of the rule: the set form is required. It is 80 to 100 times faster than today's policy at 2,194
deals, because today's policy itself runs once per row.

### Cost (call k): green on this migration (74a17e03)

At 2,194 deals: today 256 to 259 ms, the migration 3.0 to 4.1 ms, the row predicate 1,700 ms (BA). `slow` at 214 deals:
67 to 71 ms, red on three rules.

The query is read 1 of the Submissions page (`broker-portal/app/dashboard/submissions/page.tsx:180-191`, columns
`lib/submissions/dealList.ts:30`): every deal head of the brokerage, `status <> 'uploading'`, `organization_id` in the
allowed list, `ORDER BY id`, without the page's 1,000-row blocks, so that every deal is judged exactly once. Sizes: 220 and
2,200 rows of OG (214 and 2,194 deals); the added ones are submitted deals of SA, SB, SN and S2 in turn. Viewers BA, BN, AD.

| Form | What | Sizes |
|---|---|---|
| `today` | the policies before P2, measured before the unit, no lock held | both |
| `set` | the migration | both |
| `row` | the first draft's row predicate, put on top: a labelled reference | 214 deals; 2,194 as BA only |
| `slow` | the sets tied to the row (`cost_slow_set`), put on top: the likely wrong build | 214 deals |

Every cell records which form the SELECT policy had at that moment, read from the catalog, and the judge requires it: a
cell that measured another form is red. `row` at 2,194 deals runs in its own unit for one viewer: its growth is known, and
three viewers held the lock for 5.3 s.

| Rule | Limit |
|---|---|
| every cell measured in its form, every deal read, the exact number of rows returned | none may fail |
| `set` against `today` | no slower at 214 deals (measured 1 to 2 against 26 ms); at most + 25 ms at 2,194 (3 to 4 against 330) |
| growth of `set` | hits at 2,194 < 15 x hits at 214 (linear 10, quadratic 100; measured 2.6) |
| `row` against `set`, BA at 2,194 | over 3 x (measured about 420 x): a migration that went back to judging row by row is red |
| `slow` | must break at least one rule above, or the rules cannot see a per-row build. Only the 214-deal limit applies to it |

Before production: a read-only EXPLAIN (ANALYZE, BUFFERS) of the list read and of the unscoped read at
`broker-portal/lib/submissions/allowedOrgs.ts:52-55`, at the largest real brokerage, as a group reviewer, a broker in no
group and an admin. The 4276 T5 cost check also reads this policy: re-run it at P4.

### Locks

- Each unit: P1's SHARE ROW EXCLUSIVE on `public.organizations` and `public.organization_members` (these units do not
  run P1's rollback, so not its ACCESS EXCLUSIVE); P2's ALTER POLICY
  takes **ACCESS EXCLUSIVE on `public.transaction_submissions` and `public.submission_attempts` until the unit ends**:
  other sessions' reads AND writes of those two tables wait meanwhile. Measured with the first draft: s0 1.45, 1.31 and
  0.24 s a unit; the cost call 0.28, 1.64, 1.38 and 5.35 s. Projected now: the longest unit of each call is in the table
  above, at most 2.3 s; in the cost call about 0.8, 0.5, 0.3 and 2.1 s.
- The baseline block (before the units) and the `TRX_` / `WCX_` probes also run ALTER POLICY / DISABLE TRIGGER on
  `public.transaction_submissions` inside undone blocks: ACCESS EXCLUSIVE for each probe (milliseconds).
- The fixture: row locks on its own new rows for the whole call.
- The real migration: the same ACCESS EXCLUSIVE locks until it commits (the policy statements come last; lock_timeout
  3 s, so a session holding either table makes it refuse: retry).

### Tables written (all rolled back; `python3 -I gen_p2.py footprint`)

- fixture, triggers off (`SET LOCAL session_replication_role` inside the fixture DO blocks): P1's (`auth.users`,
  `public.users`, `public.organizations`, `public.organization_members`) plus `public.organization_plans` (OG, OZ, OE, OV:
  the highest tier, `transaction_checklists` on), `public.org_deals` (OV, canceled), `public.transaction_submissions` (38 rows), `public.submission_checklists`
  and `public.submission_checklist_items` (11 each), `public.submission_attempts` (18); ids `00000000-0000-4293-8002-*`;
- per unit: P1's tables and group rows, P1's ledger row in `supabase_migrations.schema_migrations`;
- probes: UPDATE of `public.transaction_submissions` as authenticated / anon, and the four reviewer functions (each stops
  at its reviewer or status gate before writing), every one inside a block that is always undone;
- call k: 198, then 1,980 more `transaction_submissions` rows (triggers off).

## Apply and rollback

- Apply: `apply-20261230110000.sql` (the migration text unchanged, then its ledger row), one call. Needs 20261230100000.
- After the commit: `postcheck-20261230110000.sql` (generated; read-only; one row; has NOT run yet). Pass: `all_ok` true,
  `failed` empty. It asserts every row of the migration's own post-check, both ledger rows, the exact grants of the two new
  functions and RLS on the two tables. It returns the four policy texts as `policy_md5`: record them from the first committed
  apply in `POLICY_MD5` (`gen_p2.py`); from then on they are asserted. Run P1's post-check too; both hold after both applies.
- Rollback: `rollback-20261230110000.sql` puts the five function bodies and three policy expressions back as the
  migrations above wrote them and drops the two new functions; no row changes. Refuses unless every function is at P2's body and every policy has the
  sets, or if a later version is in the ledger. P1's rollback in turn refuses while this version is in the ledger.

## For P3

- Support sessions read through the service-role client (no `auth.uid()`): they bypass every reader here. P3's wrapper
  over `_org_group_clause` must be SECURITY DEFINER and add the licence and billing checks.
- `broker-portal` `reviewAccess.ts:51` still calls `can_review_submission(org)` per organization: the portal's own review
  gate must move to the per-submission predicate.
- Not covered at runtime here: the report-access arm of `submission_attempts_select` (no internal-report persona).

## Production list

An entry of the production release list, sitting 4: `../backlog-4272-release/gen_4293s4.py`. The marker at the end of line 1 of
`apply-20261230110000.sql` was added for that list; without it the file is the one sent on the hosted test database. `postcheck-20261230110000.sql` of
this folder is not listed: it returns a row and does not raise. The list has a read that asks its terms and raises.
`DRAFT-ROLLBACK-LIST-20261230110000.txt` is made by the same generator. Its rollback does not look whether a brokerage has a live group; the read before it in the draft rollback
lists does and refuses.
