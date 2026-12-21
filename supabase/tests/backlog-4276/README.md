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

## T2 timing probe (`probe_t2.py` writes `probe-4276t2-timing.sql`)

The T2 controls units took about 10 s each on the hosted test database (T1's under 0.5 s). The probe measures where a
unit's time goes; it does not re-judge the controls. One call, one transaction, ends in `RAISE EXCEPTION 'PROBE-ANSWER
<json>'`: nothing persists. statement_timeout 90 s, lock_timeout 3 s; expected run time 40 to 55 s (two full clean units
of about 10 s each, then the timed parts; parts past their deadline are skipped and reported).

Send it (hosted test database only; needs 20261220150000 applied and 20261220160000 not applied; never production):

1. `python3 -I probe_t2.py check` (the file is what the generator writes; static rules green).
2. `~/.claude/bin/kt-sql supabase/tests/backlog-4276/probe-4276t2-timing.sql > answer.txt` from the repo root. The
   expected outcome is an error (HTTP 400) carrying `PROBE-ANSWER`. An HTTP 200 answer means something committed: stop
   and report.
3. `python3 -I probe_t2.py judge answer.txt`: the breakdown (apply, checks, tool calls by tool, rows_multi, rollback;
   each reader cold and warm; reader time against tool time; the three slowest core queries' trimmed plans), then the
   problems. Exit 0 only when every step ran, every timed call answered as expected and the clean unit was all PASS.
   `summary` prints the breakdown alone.

What it writes (`python3 -I probe_t2.py footprint`): the T2 controls fixtures, and through the tool calls the call log,
the rate counters and the connection's last-used time; all rolled back.

### Follow-up: split the T2 controls before any re-send

The T2 controls calls ran 33 to 80 s against the 45 s rule for one call. Before any re-send, split them into smaller
call files (fewer units per call, `CALL_SIZE` in `harness_t2.py`), sized from the probe's per-unit figure.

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
