# BACKLOG-4276 kit: team settings, team readers, team wording, team switch read

Generated files in this folder are written by `gen_t1.py`, `gen_t2.py`, `gen_t3.py`, `gen_t4.py` and `probe_t2.py`; do not hand-edit them. This
README is hand-written.

| Migration | Generator | Apply file | Rollback |
|---|---|---|---|
| 20261220150000 (team settings) | `gen_t1.py` | `apply-20261220150000.sql` | `rollback-20261220150000.sql` |
| 20261220160000 (team readers) | `gen_t2.py` | `apply-20261220160000.sql` | `rollback-20261220160000.sql` |
| 20261220170000 (team wording, approval page version 4) | `gen_t3.py` | `apply-20261220170000.sql` | `rollback-20261220170000.sql` |
| 20261220180000 (team switch read: `get_org_ai_team_tools`) | `gen_t4.py` | `apply-20261220180000.sql` | `rollback-20261220180000.sql` |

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

Reasons and the review that set this condition: the BACKLOG-4276 tracker comments.
