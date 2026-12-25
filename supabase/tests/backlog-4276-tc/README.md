# BACKLOG-4276 team connect kit: one AI app connection, personal and team access

Every `.sql` file here and `supabase/migrations/20261220200000_backlog_4276_team_connect.sql` are written by `gen.py`
(the harness calls by `harness.py`, which it imports); do not hand-edit them. `later-pins.json` is written by
`gen.py later-pins <git ref>`. This README is hand-written.

| File | What it is |
|---|---|
| `apply-20261220200000.sql` | the migration unchanged, then its ledger row, as one call |
| `rollback-20261220200000.sql` | the eight replaced functions back byte for byte; the new objects dropped |
| `postcheck-20261220200000.sql` | read-only, one row: `all_ok`, `checks`, `failed` |
| `harness-4276tc-*.sql` | nine staged calls, each rolled back. WRITTEN, NOT SENT |
| `later-pins.json` | every function the fourteen later migrations pin: the md5 in force after all of them, its last writer, its pins with file:line, the source commit |

Checks (CI, job "Harness Python Gates", part `rest`): `python3 -I gen.py check`, `python3 -I gen.py selftest`, and the
negative control `python3 -I gen.py selftest --control-green-ok` (must exit 1). They read text only. Nothing here has run
on a database.

## What a person is offered

| Keepr Cloud | Team tools (the rule the tools use) | Page shows | Allow grants |
|---|---|---|---|
| on | no | personal | personal |
| on | yes | both | both |
| certainly off | yes | team only | team only |
| off | no | personal | refused: `not_entitled` |
| cannot be read, or its notice is outdated | yes or no | personal | refused: `not_entitled` |

Last row: team only is never offered there, because it would replace a personal connection that may still work. The refusal
is the one that existed before: approve answers `not_entitled`, which the portal shows as "Connecting an AI app needs
Keepr Cloud on your account." "Certainly off" is a fixed list of reasons (`OFF_REASONS` in `gen.py`); a reason added
later is treated as uncertain.

**Licence ended** (add-on ended, plan no longer allows it) with an active personal connection: that is "certainly off". The
connection's tools answer `not_entitled` and its `team_reconnect` is true. If the person qualifies for team tools, the page
shows team only and says it replaces the existing connection; the exchange deletes the personal row at the same address.
If the licence comes back, they connect again to get personal access. With billing off for the brokerage itself, team tools
do not qualify there either, so nothing is replaced.

## Answer shapes that change

| Function | Before | After |
|---|---|---|
| `mcp_authorize_view` | 13 keys | + `team` |
| `mcp_team_access` | `ok`, `team` | + `personal` |
| `ai_app_notice_claim`, each notice | 11 keys | + `personal` |
| `mcp_list_my_connection_access`, each connection | `id`, `messages`, `message_scope_max`, `text_days`, `email_days` | + `team`, `templates_reconnect`, `team_reconnect` (8 keys) |

`templates_reconnect` is true only when the connection may change todos now (`_mcp_conn_can_write`), was approved on a page
below `_mcp_templates_min_notice()`, and the caller's brokerage has checklist templates (`_mcp_templates_org`).
`team_reconnect` is true only when the connection has no team access and the approval page would offer the caller team
access now (`_mcp_connect_offer`, the helper view and approve use). An error while reading either makes that key false;
the list still answers.

## Apply

1. The portal that accepts the new answers is live on that database's portal first. An older portal refuses the approval
   page's answer (every connect fails), and refuses every claimed connect notice.
2. Send `apply-20261220200000.sql` as one call, then run `postcheck-20261220200000.sql`: `all_ok` true, `failed` empty.
3. Undo in the other order: the database first, then the portal.

The pre-check has no upper bound on the ledger. On the hosted test database this version is applied below fourteen later
ones (coordinator ruling); the same file and the same pins are used there and on production.

## Rollback

`rollback-20261220200000.sql` refuses, changing nothing, when:
- one of the ten functions is not this migration's;
- its own ledger row is missing;
- the ledger holds a later version that was applied AFTER this migration, or that is not in `KNOWN_LATER` (`gen.py`);
- any connection, active or pending, has team access;
- a due connect notice has team access.

**The production rule, in plain words.** On production this rollback works only while 20261220200000 is the newest migration.
As soon as any later one has been applied, undo the later ones first, newest first.

**Never write this migration's ledger row again on production** (no `supabase migration repair` for 20261220200000, no manual
insert or update). The rollback compares the age of ledger rows; a re-written row would look newer than the versions applied after it.

**The one read for the production card**, before this rollback is sent: the ledger row and the function the migration created
were written by the same transaction.

```sql
SELECT (SELECT m.xmin FROM supabase_migrations.schema_migrations m WHERE m.version = '20261220200000')
     = (SELECT p.xmin FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public._mcp_connect_offer(text)')) AS same_transaction;
```

`true`: go on. `false` or empty: stop, do not run the rollback. A later change of that function's grants also gives `false`.

**The file for both databases is md5 `2981c9bb7b790eb88ad406770e450846`.** An earlier one, `1d6e7ba9`, has no order rule: do not use it.

**Later versions: one rule, two outcomes.** A later version may stay only when it is in `KNOWN_LATER` AND its ledger row is older
than this migration's own row. The age is that of the transaction that wrote the row (`age(xmin)`).
- Hosted test database: this version was applied below fourteen versions that were already there, so their rows are older and the
  rollback runs. A version applied there afterwards is newer: roll that one back first.
- Production: versions are applied in order, so every later row is newer than this one's. Any later version refuses, known
  or not. The list cannot open that path, because both conditions are needed. Undo later versions first, newest first.
- Rows written in one transaction are equally old, and a known row written again later (a ledger repair) is newer: both refuse. The one
  way to reach the lenient outcome wrongly is to write THIS migration's row again after later versions were applied. Never repair
  the row of 20261220200000 on production; if that was done, do not run this file.

**Operator procedure when connections have team access**
1. To stop team access at once without a rollback: switch team tools off for the brokerage. Every team tool checks that
   on every call. The connections stay.
2. To roll back, no connection may have team access. Ask each person to disconnect the app on the AI apps page, or, with
   the owner's go, delete those rows: `DELETE FROM public.mcp_connections WHERE team_access;`. A combined connection
   loses its personal access with the row; the person connects again and gets personal access.
3. `team_access` cannot be set to false on a row: the trigger refuses.
4. Wait until the notice job has sent the due notices, then run the rollback.

**The other BACKLOG-4276 rollbacks refuse while 20261220200000 is applied**: `rollback-20261220160000.sql`,
`-170000`, `-180000` and `-190000` refuse on a later version in the ledger (160000 and 170000 on the replaced bodies as
well), and `rollback-20261220150000.sql` refuses while 160000 is applied. Run this rollback before any of them.

## Harness: two modes

The fixture reads the ledger and writes the mode into every answer (`meta.mode`). Any other ledger is a named problem:
the call runs no unit and answers the versions it does not know or misses, and `judge` prints them. So a version added to the
test database is seen at `s0`. Then add it to `KNOWN_LATER`, run `gen.py later-pins <ref>`, `gen.py`, and start again at `s0`.

- **Mode a**, production's state: the newest version is 20261220190000.
- **Mode b**, the hosted test database: exactly the fourteen later versions of `KNOWN_LATER` (`gen.py`) stand above it.

The units are the same in both. The migration's own pre-check runs unchanged and pins the same eighteen bodies in both
modes, so mode b skips none of them. The call `r` is the rehearsal that must be green in mode b before any commit there:
- the apply file's own statements, its ledger row included;
- the eight bodies and the two new ones equal this kit's text (`R_eight_bodies`);
- a before/after inventory of every function in `public`: exactly those ten differ (`R_inventory_exact`);
- every function the later versions pin has the body it must have after all of them (`R_later_pins`; the table in the file
  names file:line for each). `later-pins.json` is derived by rule: the last migration that writes a function decides its
  body; a pin in a migration's pre-check describes the body before it, so it counts only when neither that migration nor a
  later one writes the function; a function left without a pin that counts takes the md5 of its last writer's text
  (`computed`). `gen.py check` refuses a list that breaks the rule, and
  prints how far the tree it runs in can verify it: MODE FULL on a tree with every later migration, MODE PARTIAL elsewhere, with
  the versions that are absent, the number of pins it could not verify and the commit they were read from. A failing list in this call's answer is never cut;
- `list_deal_messages` and `get_message` answer as before for a personal connection, the same for a combined one, refuse a
  team-only one (`not_connected`), and answer `not_entitled` with Keepr Cloud off;
- then the rollback file's own statements run with every later version still in the ledger (`R_rollback_*`): it succeeds, the eight
  bodies are the ones from before the migration, the inventory equals the one taken before it, every later pin still holds, and
  only this migration's ledger row is gone.

The answer of `r` lists every pin that was NOT checked and why (`meta.pins_not_checked`): an earlier body a later version
replaced, a dropped function, or one of the ten this migration writes. In mode a `R_later_pins` and
`R_rollback_later_pins` answer `NOT RUN: mode a`, and the judge accepts that in mode a only.

| Order | Call | File | Units |
|---|---|---|---|
| 1 | `s0` | `harness-4276tc-s0-structure.sql` | clean, M_team_only_as_read |
| 2 | `r` | `harness-4276tc-r-rehearsal.sql` | clean, 4 controls of the rehearsal itself |
| 3 | `c1` | `harness-4276tc-controls-1.sql` | clean + 6 mutations (one: the connection backfill removed) |
| 4 | `c2` | `harness-4276tc-controls-2.sql` | clean + 6 mutations |
| 5 | `c3` | `harness-4276tc-controls-3.sql` | clean + 5 mutations |
| 6 | `c4` | `harness-4276tc-controls-4.sql` | clean + 6 mutations (one: the notice backfill removed) |
| 7 | `c5` | `harness-4276tc-controls-5.sql` | clean + 6 mutations |
| 8 | `c6` | `harness-4276tc-controls-6.sql` | clean + 5 mutations of the reconnect keys |
| 9 | `c7` | `harness-4276tc-controls-7.sql` | clean + 5 mutations of the reconnect keys |

Test database only. One call at a time, from the repo root:
1. `python3 -I supabase/tests/backlog-4276-tc/gen.py check`.
2. Send a file; save the sender's output unchanged; `python3 -I supabase/tests/backlog-4276-tc/gen.py judge <file> <call>`.
   **Stop unless `s0` prints OK.** `judge <file>` without a call judges a file that holds all nine.
3. Each call is expected to answer HTTP 400 carrying `TEAMCONNECT-ANSWER`. HTTP 200 means something committed: stop.

### Time limits

| Limit | Value, every call | What it does |
|---|---|---|
| `lock_timeout` | 3 s (the migration sets 3 s too) | a table lock not free in 3 s ends that unit's apply; the remaining units are skipped, not tried one by one |
| skip rule | 30 s | no unit starts once the call has run 30 s; a skipped unit is a red in `judge` |
| `statement_timeout` | 45 s | can be caught by a tool under test, which answers `timeout`; the call then goes on with no timer |
| `transaction_timeout` | 50 s, server 17 or later | cannot be caught: it ends the session and everything rolls back |

`s0` reports `server_version_num` and the `transaction_timeout` in force. **If `s0` says "not on this server" or `0`, nothing on
the server is an absolute limit: do not send `r` or `c1` to `c7` before the coordinator has seen that.** If the session already
carried a `transaction_timeout`, its running timer is not restarted by ours.

**Sender side.** The sender gives up after 300 s (`curl -m 300`). Giving up does not stop the server. So the main session:
1. waits at most 60 s for an answer before treating it as lost;
2. on a lost answer NEVER sends the file again. It sends one read: is a session still running this call
   (`SELECT pid, state, xact_start FROM pg_catalog.pg_stat_activity WHERE query LIKE '%backlog-4276-tc/gen.py%' AND pid <> pg_backend_pid();`),
   and is 20261220200000 absent from the ledger;
3. no session and no ledger row: the call rolled back. Report it before anything else is sent. A session still there: report
   its pid and wait; do not end it without the coordinator.

Two things are read in the harness that a real page does differently: `TC_keys_in_read_only_transaction` calls the access
list in a read-only transaction, as PostgREST runs a STABLE function, and `TC_off_reasons` feeds the offer helper all six
"certainly off" reasons and four others through a stand-in for the entitlement read. Neither goes through PostgREST: open the
AI apps page once after a commit on the test database.

The answer's `meta` carries `total_s`, `fixture_ms`, and per unit `unit_ms` (undo included), `apply_ms` (the migration
alone: what an apply holds its locks for) and `exclusive_ms` (from the migration's start to the end of the undo: how long
that unit holds them). None is measured yet. Before `c1` to `c7`: expected seconds = `s0`'s `fixture_ms` + 7 x its slowest
`unit_ms`; over 30 s, split the call first.

## Tables and locks

**Before-note facts.** Every call takes ACCESS EXCLUSIVE on the same three tables, `s0` included, once per unit:

| Call | Units | Takes ACCESS EXCLUSIVE on `mcp_authorization_requests`, `mcp_connections`, `ai_app_connect_notices` |
|---|---|---|
| `s0` | 2 | 2 times |
| `r` | 5 | 5 times |
| `c1` | 7 | 7 times |
| `c2` | 7 | 7 times |
| `c3` | 6 | 6 times |
| `c4` | 7 | 7 times |
| `c5` | 7 | 7 times |
| `c6`, `c7` | 6 each | 6 times each |

Measured on the hosted test database on 2026-12-25 with the files before the fourteenth version was added: at most 1010.5 ms per
unit, the apply itself 23 to 105 ms. `judge <file> s0` prints `exclusive_ms` per unit: read it before sending anything else.

All rolled back. `gen.py footprint` prints the derived list; `check` fails when a table is missing here.

- **ACCESS EXCLUSIVE, per unit, from the migration's start to the end of that unit's undo**: `mcp_authorization_requests`,
  `mcp_connections`, `ai_app_connect_notices`. Every MCP call reads `mcp_connections`, so every AI app call, connect,
  token exchange and refresh, the AI apps page, disconnect, and turning Keepr Cloud off wait. An apply holds the same three
  until its commit. `lock_timeout` is 3 s: a lock not obtained by then ends the call or the apply with nothing changed.
- No table rewrite is expected. PostgreSQL 11 and later store a constant default in the catalogue
  (`pg_attribute.attmissingval`) instead of writing every row; the added CHECKs read each table once. The server version
  is in `meta.server_version_num`, and `TC_no_table_rewrite` compares the three tables' file nodes before and after.
- Row locks for the whole call: the one row each of `mcp_settings`, `mcp_write_settings` and `cloud_release_switches`, and
  the shared `mcp_rate_counters` row `reg_all` (another app registration waits).
- Per unit: due rows of `ai_app_connect_notices` are claimed (up to 20 rounds of 50) by the claim function under test.
- Written directly: auth.users, public.users, organizations, organization_plans, organization_members, org_ai_settings,
  cloud_autosave_settings, member_addons, cloud_deals, cloud_messages, cloud_message_links, mcp_connections, mcp_authorization_requests,
  ai_app_connect_notices, mcp_rate_counters, supabase_migrations.schema_migrations.
- Through product functions: mcp_oauth_clients, member_addons, cloud_autosave_settings, mcp_authorization_requests,
  mcp_authorization_codes, mcp_connections, mcp_tokens, mcp_call_log, mcp_message_reads, ai_app_connect_notices, and what
  turning Keepr Cloud off writes for the fixture person.

## Cumulative post-checks on the branch that holds the later versions

These files are on `int-portal/ai-access-controls`. A tree without the later versions has only `postcheck-20261220200000.sql`
and `postcheck-final-4276tc.sql` of them, which are the ones for production straight after this migration.

`supabase/tests/backlog-4263-prod/gen.py`, run on a tree that holds every version through 20270102100000, writes the state
after every lane migration in version order. No version after 20261220200000 writes a function, column, check or trigger that this
migration writes, so the state after all of them is the same when this migration is applied last.

| File there | Use |
|---|---|
| `postcheck-final-4297p1.sql` | the hosted test database after this migration is committed there (every version applied) |
| `postcheck-20261220200000.sql`, `postcheck-final-4276tc.sql` | version order only: right after this migration, before 20261221100000 |
| `postcheck-final-4275f1.sql`, `-4275f2.sql`, `-4275f3.sql`, `-4276t6.sql`, `-4295w1.sql` | version order only: each right after its version, with this migration applied before it |
| `expected.json` | the facts of every file above, and which files fail after which later version |
| `apply-order.txt` | version order. The other order on the hosted test database is not written there |

The file texts of the six finals from `-4275f1` to `-4297p1` before this merge describe a database without this migration.

20270102100000 is in `KNOWN_LATER` (`gen.py`): the rollback runs on the hosted test database with it in the ledger, and mode b expects it.

`backlog-4272-release/state-read-4276.sql` and `preread-4276.sql` count team connections by scope and do not see a combined
one.
