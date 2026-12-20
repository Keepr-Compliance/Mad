# BACKLOG-4276 kit: team settings, team readers, team wording, team switch read

Generated files in this folder are written by `gen_t1.py`, `gen_t2.py`, `gen_t3.py` and `gen_t4.py`; do not hand-edit them. This
README is hand-written.

| Migration | Generator | Apply file | Rollback |
|---|---|---|---|
| 20261220150000 (team settings) | `gen_t1.py` | `apply-20261220150000.sql` | `rollback-20261220150000.sql` |
| 20261220160000 (team readers) | `gen_t2.py` | `apply-20261220160000.sql` | `rollback-20261220160000.sql` |
| 20261220170000 (team wording, approval page version 4) | `gen_t3.py` | `apply-20261220170000.sql` | `rollback-20261220170000.sql` |
| 20261220180000 (team switch read: `get_org_ai_team_tools`) | `gen_t4.py` | `apply-20261220180000.sql` | `rollback-20261220180000.sql` |

Checks: `python3 -I gen_t<n>.py check` and `python3 -I gen_t<n>.py selftest` (both run in CI).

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
