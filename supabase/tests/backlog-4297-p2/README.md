# BACKLOG-4297 phase 2 kit: the AI app connections switch takes effect

`gen.py` writes `supabase/migrations/20270105100000_backlog_4297_ai_connections_enforce.sql` and every `.sql` file here, from
`migration.py` (texts) and `harness.py` (calls, mutations). Do not hand-edit them. Phase 1 is `../backlog-4297/`.

The six calls ran on the hosted test database on 2026-12-25, rolled back: `all calls: OK`. The committed apply has not run. Offline:
`gen.py check` (text rules) and `gen.py selftest`, which runs the kit's own SQL text through SQLite and a small reader (`model.py`).

## What changes

| Function | Change |
|---|---|
| `ai_connections_allowed(uuid)` | a deactivated membership (`member_status_is_deactivated`: suspended, expired) no longer counts |
| `_mcp_enter(bytea, text, text)` | answers `org_off` after the enabled check and before the counters; logged as `refused` |
| `mcp_authorize_view`, `mcp_authorize_approve` | answer `org_off` after the enabled check, before the request is read |
| `set_org_ai_connections(uuid, boolean)` | turning off needs the plan key (`not_in_plan`); turning on never does |
| `get_org_ai_connections(uuid)` | exactly five keys: `ok`, `connections_enabled`, `plan_allows`, `updated_by`, `updated_at` |
| `get_my_ai_connections_allowed()` (new) | exactly two keys: `ok`, `allowed`; signed-in people only, about themselves |

New plan key `ai_connections_switch`: default false, min tier team, no plan row.

**One more key in either answer makes a released screen drop its card or line.** Both parsers accept the exact keys only.

Not gated, on purpose (`NOT_GATED` in `harness.py`; `check` fails when an `mcp_` function is in no list): `mcp_check_access` and the
other `*_access` functions, `mcp_refresh`, `mcp_exchange_code`, `mcp_register_client`, `mcp_authorize_begin`, `mcp_authorize_deny`,
both disconnects, both lists, and `_mcp_connect_offer`, which one of the lists reads.

## Calls

| Order | File | Units |
|---|---|---|
| 1 | `harness-4297p2-s0-structure.sql` | clean, 1 mutation |
| 2 | `harness-4297p2-controls-1.sql` | clean, 9 mutations (who is covered) |
| 3 | `harness-4297p2-controls-2.sql` | clean, 8 mutations (tools, connect page, refresh) |
| 4 | `harness-4297p2-controls-3.sql` | clean, 9 mutations (what stays open, the setter) |
| 5 | `harness-4297p2-controls-4.sql` | clean, 7 mutations (answers) |
| 6 | `harness-4297p2-controls-5.sql` | clean, 6 mutations (grants, pre-check, rollback) |

Hosted test database only, with 20270101100000 applied and nothing at or above 20270105100000 (the fixture refuses otherwise). Each is
one call that ends in `RAISE EXCEPTION 'CONTROLS-ANSWER <json>'`: HTTP 400 is expected, HTTP 200 means something was committed: stop.
Limits: statement 25 s, transaction 30 s, lock wait 3 s; no unit starts after 20 s (it answers `NOT RUN`, and the judge is red).

1. `gen.py check`, then `gen.py sends` for the md5 of every file.
2. Send s0, save the answer as received; `gen.py judge answers.txt s0` must say OK. Otherwise stop.
3. s0 prints `unit_ms`. If 10 times its slowest unit is over 18 s, do not send c1 to c5 as they are.
4. Send c1 to c5 one at a time into the same file; `gen.py judge answers.txt` must exit 0.

### Which mutations ran offline

28 of the 40 are run and red offline (`selftest` prints the mutated line and what went red). Twelve are decided only on the database:
the six gates where none belongs (`M_refresh_gated`, `M_check_access_gated`, `M_write_access_gated`, `M_exchange_gated`, `M_deny_gated`,
`M_disconnect_gated`; offline a text rule is red when the migration writes any other function), and `M_my_anon`, `M_table_readable`,
`M_pre_ignores_off`, `M_rb_off_ignored`, `M_rb_any_count`, `M_rb_plan_ignored`. The offline reader runs the two connect-page functions
only up to the new check.

### Names PL/pgSQL would mix up

SQLite cannot see them, and they stopped a sibling kit's first send (`55000: record "w" is not assigned yet`). `check` runs `collisions.py`
over every DO block and function body of every file, nested ones included: a variable, parameter or loop variable that is also a table alias,
or a column in the same statement, is red; so is a `format()` whose placeholders and arguments differ in number. It reads text: a clean
result is not proof. `selftest` plants each shape and shows it red. The accepted hits (three phase 1 helpers
that have run on PostgreSQL) and the reasons are in `KEEP`.

## Locks and tables written

Everything in the calls is rolled back.

- **Table lock:** SHARE on `org_ai_connection_settings`, per unit until it is undone, from the migration and the rollback. Reads go on; the
  setter waits, and so does deleting an organization or an auth user: the foreign keys (CASCADE, SET NULL) write that table. The real apply and the rollback take the same one until commit. No other table is locked, none is rewritten.
- Row locks for the whole call: the `mcp_settings` row, and the shared `mcp_rate_counters` row of app registrations (another
  registration on that database waits).
- Written by the calls: auth.users, users, organizations, organization_plans, organization_members, mcp_settings, mcp_rate_counters,
  impersonation_sessions.
- Named in the embedded function texts, or written through product functions: mcp_connections, mcp_tokens, mcp_call_log,
  mcp_authorization_requests, mcp_authorization_codes, mcp_oauth_clients, member_addons, cloud_autosave_settings, ai_app_connect_notices,
  org_ai_settings, org_ai_settings_audit, org_ai_connection_settings, org_ai_connection_settings_audit.
- feature_definitions (one row per unit) and supabase_migrations.schema_migrations (a DELETE of 0 rows by the rollback).

## Apply

1. The portal that knows `org_off` is live first: an older one shows the code as "unavailable".
2. `precheck-20270105100000.sql`: one row, `ok`. It raises when a term is red, for instance when a brokerage is already off.
3. `apply-20270105100000.sql` as one call. The pre-check inside runs again, under the lock.
4. Right after it, `postcheck-20270105100000.sql`: one row, `ok`; it raises when a term is red. It pins no plan row and no switch, so also read
   `reported.brokerages_off` in the row and **expect 0**. A turn-off that was already running during the apply waits for the lock, then finishes
   with the old body, which has no plan rule: the number is then not 0. Stop and report it; do not turn a switch by hand.
5. Then the cumulative checks: `../backlog-4263-prod/postcheck-20270105100000.sql` and `../backlog-4263-prod/postcheck-final-4297p2.sql` (the
   state through this version). After a rollback of this version alone the matching final is `postcheck-final-4275trim.sql`.
6. The plan key is turned on per plan or organization afterwards. Until then nobody can turn connections off.

The pre-check refuses when a later version is in the ledger. If another version block reaches a database first, renumber this one
before it is applied anywhere (`V` in `migration.py`, the case in `apply-wrappers-4263.test.ts`), delete the old files, run `gen.py`.

## Rollback

`rollback-20270105100000.sql` puts the six functions back byte for byte. Phase 1's switch rows stay, so nothing is copied. **AI app
connections work again for people of a brokerage that is off**: the owner decides, and the exact number is acknowledged in the
same call (`SET LOCAL keepr.rollback_4297p2_ack_off_count = '<n>';`). It refuses while a plan row or an override names the plan key.
Phase 1's rollback refuses while this migration is applied: it pins three of the functions replaced here.
