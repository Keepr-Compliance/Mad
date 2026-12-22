# BACKLOG-4292 PR-1: owner decisions, database layer (WRITTEN, NOT SENT)

`gen.py` reads the two migrations and writes every call file in this folder. Nothing here has run on PostgreSQL.

```
python3 -I gen.py                         # write the files
python3 -I gen.py check                   # files equal the generator; static rules on calls and migrations
python3 -I gen.py judge ANSWER <call>     # call = s0 | c1 | m1 .. m7; exit 1 on any problem
python3 -I gen.py judge-final S0 FINAL    # after the sitting: pm_backlog_items triggers, CHECK and function bodies unchanged
python3 -I gen.py selftest [--control-green-ok]
```

## Rolled-back calls (hosted test database, before the committed sitting)

Every call: the three timeouts first (45 s, 3 s, 60 s), the test-database guard (refuses with more than 100
`pm_backlog_items` rows or without the hosted marker), then one main block ending in an unconditional
`RAISE EXCEPTION 'D4292-ANSWER <json>'`. c1 and m1-m7 carry both migrations inline, byte for byte, so they need a
database WITHOUT the 4292 objects (the migration's pre-check refuses otherwise).

| Call | File | What it does | Expected |
|---|---|---|---|
| s0 | `harness-4292-s0-structure.sql` | facts: session user and superuser flag, `SET SESSION AUTHORIZATION authenticator` (must be refused), replica mode settable, PostgREST sessions by login role, the status CHECK, `waiting_for_user` accepted (probe row, undone), triggers on `pm_backlog_items`, md5 of every function naming it, internal users | under 1 s |
| c1 | `harness-4292-c1-controls.sql` | both migrations, fixture (3 items, decisions, comments), units G1-G6 with the real session test, then layer B (session test replaced by `true` inside the call) for G3, G4, L | 1 to 4 s |
| m1 | `harness-4292-m1-guard-off.sql` | guard triggers dropped: G1, G2a, G2c must go red | 1 to 4 s |
| m2 | `harness-4292-m2-session-check-off.sql` | session test returns true: forged claims G1c, G1d, G1d2 must go red | 1 to 4 s |
| m3 | `harness-4292-m3-internal-check-off.sql` | internal check reduced to `auth.uid() IS NOT NULL`: G4a, G4e red | 1 to 4 s |
| m4 | `harness-4292-m4-revoke-dropped.sql` | EXECUTE / SELECT granted to anon: G6a, G6e red | 1 to 4 s |
| m5 | `harness-4292-m5-not-always.sql` | guard trigger ENABLE (not ALWAYS): G1e red (inconclusive if replica mode is not settable) | 1 to 4 s |
| m6 | `harness-4292-m6-flag-check-off.sql` | owner path without the RPC flag: G1n red | 1 to 4 s |
| m7 | `harness-4292-m7-depth-check-off.sql` | events/holds accept direct writes: G2c2, G1l red | 1 to 4 s |

Send s0 first; stop unless `judge ... s0` is OK. Then c1; then m1-m7 in any order.

Writes (all undone by the RAISE): the new tables, functions, triggers, policies; `pm_backlog_items` (3 fixture rows
`fx4292 item *`, status updates keyed by the fixture ids), `pm_comments` (1 row on a fixture item), `pm_events`
(status rows from the status link), the four new tables. Not undone: sequence advances (`pm_backlog_items.item_number`,
the decisions identity). Mutants also run their DDL (under `-- MUTATION`), undone with the call. Locks: the foreign
keys take SHARE ROW EXCLUSIVE on `pm_backlog_items` for the call.

## Committed sitting

1. `apply-20261222100000.sql` (migration + post-check + ledger row), 2. `apply-20261222110000.sql`,
3. `final-check-4292.sql` (read-only), then `judge-final <s0 answer> <final answer>`.
Rollback, newest first: `rollback-20261222110000.sql`, then `rollback-20261222100000.sql` (refuses while any
decision row exists).

## What these calls cannot show

The owner path's true branch needs a connection that logged in as `authenticator` (PostgREST). From a postgres session
it is reached only by replacing `pm_decision_portal_session()` inside the call (layer B). s0 records whether
PostgREST sessions log in as `authenticator`; the end-to-end proof is an answer submitted through the admin portal
preview after the sitting.
