# BACKLOG-4276 kit: team settings, team readers, team wording, team switch read, IT admin switch read

Generated files in this folder are written by `gen_t1.py` to `gen_t6.py`, `probe_t2.py` and `probe_vis.py`; do not hand-edit them. This
README is hand-written.

| Migration | Generator | Apply file | Rollback |
|---|---|---|---|
| 20261220150000 (team settings) | `gen_t1.py` | `apply-20261220150000.sql` | `rollback-20261220150000.sql` |
| 20261220160000 (team readers) | `gen_t2.py` | `apply-20261220160000.sql` | `rollback-20261220160000.sql` |
| 20261220170000 (team wording, approval page version 4) | `gen_t3.py` | `apply-20261220170000.sql` | `rollback-20261220170000.sql` |
| 20261220180000 (team switch read: `get_org_ai_team_tools`) | `gen_t4.py` | `apply-20261220180000.sql` | `rollback-20261220180000.sql` |
| 20261220190000 (team visible, read once: `_mcp_team_visible` body) | `gen_t5.py` | `apply-20261220190000.sql` | `rollback-20261220190000.sql` |
| 20261229110000 (q27: IT admins read the switch, `get_org_ai_team_tools` role line) | `gen_t6.py` | `apply-20261229110000.sql` | `rollback-20261229110000.sql` |

Checks: `python3 -I gen_t<n>.py check` and `python3 -I gen_t<n>.py selftest` (both run in CI).

## T2 timing probe (`probe_t2.py` writes three staged calls)

The T2 controls units took about 10 s each on the hosted test database (T1's under 0.5 s). The probe measures where a
unit's time goes; it does not re-judge the controls. Each call file is many top-level statements (settings,
temp tables, helper functions, the fixtures) sent as one call, which runs as one implicit transaction, with its own
fixtures, statement_timeout 45 s, lock_timeout 3 s, and exactly one main block that ends in an unconditional `RAISE EXCEPTION 'PROBE-ANSWER <json>'`: nothing
persists. An error in the probe's own code is recorded in the answer (`main_err`); a timeout is not caught (no answer).

| Order | File | What it runs | Expected |
|---|---|---|---|
| 1 | `probe-4276t2-s0-structure.sql` | structure: every mechanism call a uses, once (per-statement apply; 6 targets with one warm call: a helper, a tool, rows_multi, a reader, team_org, a reader as mcp_reader; EXPLAIN of all 8 extracted queries in call a's ranking order, one plan kept; a stamped small function; both rollbacks; the answer) | 4 to 10 s |
| 2 | `probe-4276t2-a-iso.sql` | 22 targets cold + warm (up to 20 warm calls within 300 ms each), EXPLAIN of the three slowest, both rollbacks; deadlines 28 / 32 / 35 s | 15 to 25 s |
| 3 | `probe-4276t2-b-unit.sql` | the stamped clean unit, cold, with its undo; the unstamped unit (warm) only if the call is still under 12 s | 12 to 25 s |

Send (hosted test database only; needs 20261220150000 applied and 20261220160000 not applied; never production), from
the repo root, one call at a time:

1. `python3 -I supabase/tests/backlog-4276/probe_t2.py check` (files match the generator; static rules green).
2. `~/.claude/bin/kt-sql supabase/tests/backlog-4276/probe-4276t2-s0-structure.sql >> answers.txt`, then
   `python3 -I supabase/tests/backlog-4276/probe_t2.py judge answers.txt s0`. **Stop unless it prints `s0: structure OK`.**
3. The same for `probe-4276t2-a-iso.sql`, then `probe-4276t2-b-unit.sql`, appending to `answers.txt`.
4. `python3 -I supabase/tests/backlog-4276/probe_t2.py judge answers.txt`: the breakdown of all three (apply, checks,
   tool calls by tool, rows_multi, rollback; each target cold and warm; reader time against tool time; trimmed plans),
   then the problems. Exit 0 only when every step of every call ran as expected. `summary` prints the breakdown alone.

Each call is expected to answer with an error (HTTP 400) carrying `PROBE-ANSWER`. An HTTP 200 answer means something
committed: stop and report.

What the calls write (`python3 -I probe_t2.py footprint`), all rolled back:
- the T2 controls fixtures (users, brokerages, members, plans, submissions and their checklists, notes, messages,
  attachments, one cloud_deals row, org_ai_settings, mcp_settings);
- through product functions: mcp_oauth_clients, mcp_authorization_requests, mcp_authorization_codes, mcp_connections,
  mcp_tokens, member_addons, cloud_autosave_settings (ai_app_connect_notices only under 20261220170000, which is not
  applied there);
- per tool call: mcp_call_log, mcp_rate_counters, mcp_connections.last_used_at.
- Every call applies the migration, which takes an ACCESS EXCLUSIVE lock on `public.mcp_call_log` until its undo.
  For call a that is the length of the call; MCP calls from other sessions on that database wait for it.

## Visible-path measurement (`probe_vis.py` writes four staged calls)

Measures why `_mcp_team_visible` (and the `broker_report_submissions_rows_multi` core, same shape) is slow as mcp_reader.
For the hosted test database with T1, T2 and T3 APPLIED AND KEPT: no call applies a migration. Each call refuses (the
fixture stops, no answer) unless 20261220160000 is in the ledger and `_mcp_team_visible`, `rows_multi` and
`can_review_submission` have the bodies T2 pins. Each call file is many top-level statements sent as one call (one
implicit transaction) with exactly one main block that ends in an unconditional `RAISE EXCEPTION 'VIS-ANSWER <json>'`;
statement_timeout 45 s, lock_timeout 3 s. Errors in the measurement code are recorded in the answer (`main_err`).

| Order | File | What it runs | Expected |
|---|---|---|---|
| 1 | `probe-4276vis-v0-structure.sql` | structure: every mechanism once on the fixture plus 3 rows per brokerage, including the stage guard and one read as postgres | 5 to 8 s (worst about 10) |
| 2 | `probe-4276vis-v1-plans.sql` | M1: EXPLAIN (ANALYZE, BUFFERS) of the `_mcp_team_visible` body and the rows_multi core as mcp_reader with the broker's claims, full tree (and the body as postgres); M2: `can_review_submission` over 1,000 calls as mcp_reader and as postgres | 4 to 6 s (worst about 8) |
| 3 | `probe-4276vis-v2-scaling.sql` | M3: body and rows_multi core at N, 2N, 2N with 100 rows in another brokerage, 4N | 18 to 25 s (worst about 38) |
| 4 | `probe-4276vis-v3-candidates.sql` | M4: original body against F1 (MATERIALIZED CTE, anti-join on it) as a body and as the replaced function, and F2 (SECURITY DEFINER with the review check inside), at N, 2N, 4N; the rows_multi F1 as a plain query; the other brokerage's broker (empty) and agent AG (who cannot review but submitted rows: original against F1 must match; F2's count is reported, not judged) at N | 20 to 25 s (worst about 38) |

Stage guard (v2, v3): each stage records its own wall time; the next size is predicted at 4x the whole previous stage
(a doubling under the quadratic hypothesis), and the 2N+other stage at the previous stage x ((n + 100) / n) squared. A
stage runs only if the call is predicted to stay under 38 s; after a skipped stage every later one is skipped, and the
sizes already measured stay in the answer. The other brokerage gets 100 rows (not 500) so that even the worst case, all
of them reaching the policy on both sides, stays inside the timeout; a leak would still move the body's hits by about
90 %, far past the judge's 5 % band.

Send one call at a time from the repo root, appending each answer to `answers.txt`:
1. `python3 -I supabase/tests/backlog-4276/probe_vis.py check`.
2. Send v0; `python3 -I supabase/tests/backlog-4276/probe_vis.py judge answers.txt v0`. **Stop unless it prints `v0: structure OK`.**
3. Send v1, v2, v3; then `python3 -I supabase/tests/backlog-4276/probe_vis.py judge answers.txt`. It prints the implied policy-call
   count (body buffer hits / hits per `can_review_submission` call), the fitted exponent, old against F1 time and hits at
   each N, "quadratic confirmed / not confirmed" and "F1 same rows: yes / no", then the problems (exit 1 on any).

What the calls write, all rolled back: the T2 fixture rows (auth.users, users, organizations, organization_plans,
organization_members, transaction_submissions, submission_checklists, submission_checklist_items, submission_comments,
submission_messages, submission_attachments, cloud_deals); more transaction_submissions rows in the two fixture
brokerages, written with triggers off: the main block sets `session_replication_role` with `SET LOCAL` around each insert, as
the fixture does (never `set_config()`, which the hosted database refuses for postgres). No product function that writes is called (no consent chain, no tool call). The only DDL is `CREATE OR
REPLACE FUNCTION public._mcp_team_visible(uuid)` with candidate F1 or F2, each inside a block that is always undone; it
holds a lock on that function until the block ends.

### Follow-up: split the T2 harness into smaller call files before any re-send

The T2 controls calls ran 33 to 80 s against the 45 s rule for one call. Before any re-send, split the T2 harness into
smaller call files (fewer units per call, `CALL_SIZE` in `harness_t2.py`), sized from the probe's per-unit figure.

## Apply conditions

### A1: 20261220170000 is applied to production only after the PR-3 portal

- **PRE-APPLY CHECK (A1): APPLY ONLY AFTER the PR-3 portal (approval page v4, claim parser with team) is live in production.**
- **PRE-APPLY CHECK (A1) verified by reading that the production portal deployment's commit contains the PR-3 merge commit.**
- It is never applied before that portal. The same line is in the header of `apply-20261220170000.sql`.
- The same holds on the test project: a preview that reads it must be built with the PR-3 code.
- Release order for BACKLOG-4276: the main merge (portal production deploy) first, then this migration.
- Rollback order: `rollback-20261220170000.sql` runs before `rollback-20261220160000.sql`.

### 20261220180000 (PR-4)

- Applied after 20261220170000 (its pre-check refuses otherwise). Deploy order: the migration first, then the PR-4
  portal; a portal without the getter in the database shows no switch card (it fails closed to hidden).
- Rollback order: `rollback-20261220180000.sql` runs before `rollback-20261220170000.sql`.

### 20261220190000 (T5: `_mcp_team_visible` read once)

- Changes the body of `public._mcp_team_visible(uuid)` only: the brokerage's non-uploading submissions are read once
  into a MATERIALIZED CTE and the latest-version test is an anti-join on it. The body is probe_vis.py's F1 text, byte for
  byte; the header (RETURNS, LANGUAGE sql, STABLE, SECURITY INVOKER, search_path '') and the REVOKE / GRANT lines are
  20261220160000's. Body md5 before `c6edad5b1152ebeb4204300ffb26ebcb`, after `d0e2e1b659b4f320512a047309d020c6`.
- Applied after 20261220180000 (its pre-check refuses otherwise, and unless the function is at 20261220160000's body,
  owner, mode, config, result type and ACL).
- Rollback order: `rollback-20261220190000.sql` runs before `rollback-20261220180000.sql` (that rollback, and the
  170000 and 160000 rollbacks, refuse while a later version is in the ledger). It restores 20261220160000's statement byte
  for byte and refuses unless the body is the F1 body.
- Still on the per-row path after this migration: `mcp_team_list_submissions`. Its reader `_mcp_r_team_submissions`
  calls `broker_report_submissions_rows_multi` (the portal Reports function, another lane's production code), which has
  the same latest-version shape and is not changed here. Recorded on BACKLOG-3513. The checklist-table policies stay per
  row as well.
- After 20261220190000 is applied, `probe_vis.py`'s calls refuse (their fixture requires the 20261220160000 body), and
  the post-checks that pin that body report a difference on `_mcp_team_visible` md5: `postcheck-20261220160000.sql`,
  `postcheck-final-4276t2.sql`, `postcheck-final-4276t3.sql`, `postcheck-final-4276t4.sql` (all in
  `../backlog-4263-prod/`). They are the per-version checks of earlier states; `postcheck-20261220190000.sql` and
  `postcheck-final-4276t5.sql` are the checks for this state.

#### T5 controls (`gen_t5.py` writes four staged calls)

Sent rolled back on the hosted test database on 2026-12-21, judged `T5 controls: OK` (75b6b636); 20261220190000 was applied there
the same day and kept (056e5893).

For the hosted test database with 20261220180000 applied and kept and 20261220190000 NOT applied; never production. Each
call file is many top-level statements sent as one call (one implicit transaction): statement_timeout 45 s, lock_timeout
3 s, idle_in_transaction_session_timeout 60 s; exactly one main block, ending in an unconditional
`RAISE EXCEPTION 'CONTROLS-ANSWER <json>'`: nothing persists. The fixture refuses (no answer) unless 20261220180000 is in
the ledger, 20261220190000 is not, and `_mcp_team_visible` and `can_review_submission` have the bodies T2 pins.

| Order | File | Units (each undone) | Expected |
|---|---|---|---|
| 1 | `harness-4276t5-s0-structure.sql` | structure: every mechanism once (the OX growth with SET LOCAL, the base reads, the old body's cost, the migration, every check, a statement on top, the rollback): clean, M_grant_authenticated | 6 to 12 s |
| 2 | `harness-4276t5-controls-1.sql` | clean, M_status_dropped, M_status_outer_only, M_antijoin_inverted, M_antijoin_wrong_col, M_secdef, M_rb_one_char | 9 to 16 s |
| 3 | `harness-4276t5-controls-2.sql` | clean, M_not_materialized, M_inner_table (both read per row: about 5 s each) | 14 to 24 s |
| 4 | `harness-4276t5-controls-3.sql` | clean, M_org_dropped (reads the whole table under row security: plus about 0.1 ms per transaction_submissions row of the database, 7 reads) | 7 to 12 s |

Each call: the main block grows OX to 114 non-uploading rows (2N), then reads the old body's id sets once (BK, MB on OT;
MB on OX; BX on OT, empty; AG on OT, 4 rows), then runs its units. Per unit: the committed migration (plus the unit's
statement on top), the catalog facts, the five sets against the base and the S1/S1B, S4/S4U, S3 version chains by name,
the cost check (the function's buffer hits as mcp_reader: hits(N) < 1,000 and hits(2N) < 3 x hits(N); measured old
13,177 at N, F1 246 / 475), a second run refusing, the rollback and its restored body. s0 also measures the old body's
hits at N and 2N: the cost check must fail on them. A unit is skipped (and judged a failure) after 38 s of call time.

Send one call at a time from the repo root, appending each answer to `answers.txt`:
1. `python3 -I supabase/tests/backlog-4276/gen_t5.py check`.
2. Send s0; `python3 -I supabase/tests/backlog-4276/gen_t5.py judge answers.txt s0`. **Stop unless it prints `s0: structure OK`.**
3. Send c1, c2, c3; then `python3 -I supabase/tests/backlog-4276/gen_t5.py judge answers.txt` (exit 0 only when every
   clean unit is all PASS and every mutation unit is red on its named checks).

Each call is expected to answer with an error (HTTP 400) carrying `CONTROLS-ANSWER`. An HTTP 200 answer means something
committed: stop and report.

What the calls write, all rolled back (`python3 -I gen_t5.py footprint`): the T2 fixture rows as probe_vis.py cuts them
(auth.users, users, organizations, organization_plans, organization_members, transaction_submissions,
submission_checklists, submission_checklist_items, submission_comments, submission_messages, submission_attachments,
cloud_deals); 113 more transaction_submissions rows in OX, inserted with triggers off by `SET LOCAL
session_replication_role` statements in the main block only (never `set_config()`, never inside a function). DDL, per
unit and undone with it: `CREATE OR REPLACE FUNCTION public._mcp_team_visible(uuid)`, its REVOKE / GRANT, the rollback's
restore and its ledger DELETE (0 rows: the harness applies the migration without its ledger row). Each holds a lock on
that function until the unit ends.

### 20261229110000 (q27: IT admins read the switch)

- Changes one line of `public.get_org_ai_team_tools(uuid)`'s member check: the role may be `admin` or `it_admin` (was
  `admin`), plus that line's comment. Everything else is 20261220180000's statement byte for byte (guards and their
  order, this organization, active licence, not a personal organization, the five answer keys, SECURITY DEFINER,
  search_path '', REVOKE ALL from PUBLIC, anon, authenticated, service_role, EXECUTE to authenticated). Body md5 before
  `71a83e5ededd57137f7c415ea98e9813`, after `3e9ebfef0b4da0db748b1c8c32d370a0` (`python3 -I gen_t6.py bodies`).
- `set_org_ai_team_tools` is not written: it still admits an active admin only; pinned (`cd24338598397e6ec644ccb315ca30a3`)
  in the pre-check and the post-check.
- Applied after 20261220180000 (its pre-check refuses otherwise, and unless the getter is at 20261220180000's body).
  Deploy order: either. A portal built for q27 shows an IT admin no card while the getter still refuses one (fails closed
  to hidden); the q27 portal is needed for the read-only card.
- Rollback: `rollback-20261229110000.sql` restores 20261220180000's statement byte for byte; refuses unless the getter is
  this migration's body and no later version is in the ledger.
- Order with 20261229100000 (q30, `../backlog-4276-q30/`): 20261229100000 first, then this one, on every database. This
  pre-check does not look at 20261229100000 and pins nothing it changes. Rollback in reverse: q30's rollback refuses while
  this version is in the ledger; this one's refuses only for a version later than 20261229110000.
- After it is applied, the post-checks that pin the 20261220180000 body report a difference on the getter's md5:
  `postcheck-20261220180000.sql`, `postcheck-final-4276t4.sql`, `postcheck-final-4276t5.sql` (in `../backlog-4263-prod/`),
  and, on the 4275 branches, `postcheck-final-4275f1/f2/f3.sql`. They are checks of earlier states;
  `postcheck-20261229110000.sql` and `postcheck-final-4276t6.sql` are the checks for this state.

#### T6 controls (`gen_t6.py` writes two staged calls)

Sent rolled back on the hosted test database on 2026-12-24, judged `T6 controls: OK` (fdb511cd); 20261229110000 was applied there
the same day and kept (d45cf1c4). The controls files refuse on that database while it is applied. Production: not applied; its
release list card is made by `../backlog-4272-release/gen_4276s3.py`.

For the hosted test database with 20261220180000 applied and kept and 20261229110000 NOT applied; never production. Each
call is one transaction that ends in `RAISE EXCEPTION 'CONTROLS-ANSWER <call> <json>'`: nothing persists;
statement_timeout 45 s, lock_timeout 3 s, idle_in_transaction_session_timeout 60 s. The fixture
(T1's users, brokerages, plans and members as T4 cuts them, plus IX, an active IT admin of OX, and IS, a suspended IT
admin of OT) refuses unless 20261220180000 is in the ledger, 20261229110000 is not, the getter is at 20261220180000's
body and no fixture organization has a switch row.

| Order | File | Units (each undone) |
|---|---|---|
| 1 | `harness-4276t6-s0-structure.sql` | structure, every mechanism once (fixture, migration, every check, a statement on top, the put-back, the rollback): clean, M_get_admin_only |
| 2 | `harness-4276t6-controls-1.sql` | clean, M_get_any_role, M_get_broker_too, M_get_any_org, M_get_inactive_ok, M_get_personal_ok, M_get_no_support, M_get_no_signed_in, M_get_grant_anon, M_set_it_admin |

Per unit: the committed migration (plus the unit's statement on top); AD turns OT on through the setter; IT reads it (on,
AD, the row's time, plan allowed); AD reads the same; IX reads OX (off, nobody); IT reads plan_allows false with OT's
plan override off; refused with ok and error only: broker, agent, an admin and an IT admin of another brokerage, a
suspended admin and a suspended IT admin, a personal organization, no user id, no organization, IT and SP during a
support session; anon and service_role cannot execute; the setter refuses IT and is at its pin; a second run refuses;
the rollback restores the old body, IT is refused again and AD still reads.

Send one call at a time from the repo root, appending each raw saved answer to `answers.txt` as it is:
1. `python3 -I supabase/tests/backlog-4276/gen_t6.py check`.
2. Send s0; `python3 -I supabase/tests/backlog-4276/gen_t6.py judge answers.txt s0`. **Stop unless it prints `s0: structure OK`.**
3. Send c1; then `python3 -I supabase/tests/backlog-4276/gen_t6.py judge answers.txt` (exit 0 only when every clean unit
   is all PASS and every mutation unit is red on its named checks).

Each call is expected to answer with an error (HTTP 400) carrying `CONTROLS-ANSWER`. An HTTP 200 answer means something
committed: stop and report.

The answer's meta holds `total_s`, `fixture_ms`, `unit_ms` and `later_version` (a ledger version later than this one, or
null); `judge` prints the times and calls a later version a problem, because the rollback refuses then by design.

Tables written, all rolled back (`python3 -I gen_t6.py footprint`): INSERT into auth.users, users, organizations,
organization_plans, organization_members (triggers off) and impersonation_sessions; UPDATE organization_plans (OT only,
feature_overrides); DELETE impersonation_sessions (this call's session only); through the setter, org_ai_settings and
org_ai_settings_audit (OT only); the rollback's ledger DELETE matches 0 rows (the harness applies the migration without
its ledger row). Locks on existing tables are ROW EXCLUSIVE or weaker, until the call ends. No table, policy or trigger is
created, altered or dropped. Per unit the catalog row of `get_org_ai_team_tools` (and, in M_set_it_admin, of
`set_org_ai_team_tools`) is rewritten and undone with the unit.

Reasons and the review that set this condition: the BACKLOG-4276 tracker comments.
