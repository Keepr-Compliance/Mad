# BACKLOG-4297 kit: an e-mail for every change of the AI app connections switch

`gen.py` writes `supabase/migrations/20270109100000_backlog_4297_ai_connections_notices.sql` and every `.sql` file here, from
`migration.py` (texts) and `harness.py` (calls, mutations). Do not hand-edit them. Phase 1 is `../backlog-4297/`.

**No PostgreSQL has parsed any of these files.** Offline, `gen.py selftest` runs the recipients statement and the claim's choice of
rows as they are written through SQLite (`model.py`), with 15 of the 37 mutations. The other 22, and everything about the trigger, the
grants, the leases and the rollback, are decided only on the database.

## What it adds

| Object | |
|---|---|
| table `org_ai_connection_notices` | one row per change and recipient, with its sending state |
| trigger `org_ai_connection_notice_on_change` on `org_ai_connection_settings_audit` | queues the rows in the transaction of the change |
| `_org_ai_connection_notice_queue(uuid)`, `_org_ai_connection_notice_on_change()` | no API role |
| `org_ai_connection_notice_claim`, `_done`, `_gave_up_list`, `_gave_up_ack` | the e-mail job, `service_role` only, each checks its caller |

No existing function is replaced. The sender is `broker-portal/lib/aiApps/switchNotices.ts` (cron `/api/cron/ai-connection-notices`).

- **Recipients are fixed when the change is made** (as the connect e-mail fixes its person): active admins and IT admins, the changer
  included. The address is looked up when the e-mail is sent. An admin added later gets none; one removed before the send still gets it.
- **Who made the change is copied into the row when it is queued**: the account e-mail (`auth.users`) and the name (`users`: display name, else
  first and last name, 200 characters). A later rename, a new address or a deleted account does not change a waiting notice. The copy goes
  with the row: 30 days after the change, or 90 for a given-up row whose alert was acknowledged.
- **The claim takes turns between brokerages**: each one's oldest due notice first, then each one's second. Many changes in one brokerage
  delay only its own notices. None is dropped or merged. The answer and the backstop use the same order.
- **A change is a change of the value.** Never set means on. Setting the value already in force writes a history row and sends nothing.
- **An error while queuing never stops the change.** It is a WARNING in the database log, and the next claim (every 5 minutes) queues the
  missing rows, for changes of the last 7 days, to those who are admins at that moment. The connect e-mail does the opposite since 20261123170000 (no notice, no connection).
  A cancelled statement (statement timeout) still cancels the change: PostgreSQL does not let a handler of OTHERS catch it.
- Lease, retry times and give-up (24 hours and 8 claims, then an alert) are the texts of the computer-move notices.

## Calls

| Order | File | Units |
|---|---|---|
| 1 | `harness-4297n-s0-structure.sql` | clean, 1 mutation |
| 2 | `harness-4297n-controls-1.sql` | clean, 7 mutations (who gets one) |
| 3 | `harness-4297n-controls-2.sql` | clean, 7 mutations (which changes, an error, the backstop) |
| 4 | `harness-4297n-controls-3.sql` | clean, 5 mutations (the e-mail job) |
| 5 | `harness-4297n-controls-4.sql` | clean, 6 mutations (turns between brokerages, who made the change) |
| 6 | `harness-4297n-controls-5.sql` | clean, 11 mutations (callers, grants, rollback) |

Hosted test database only, with 20270101100000 applied and nothing at or above 20270109100000 (the fixture refuses otherwise); 20270105100000
may be applied or not. Each is one call that ends in `RAISE EXCEPTION 'CONTROLS-ANSWER <json>'`: HTTP 400 is expected, HTTP 200 means
something was committed: stop. Limits: statement 25 s, transaction 30 s, lock wait 3 s; no unit starts after 20 s.

1. `gen.py check`, then `gen.py sends` for the md5 of every file. Send the pre-check: when its `changes_last_7_days` is not 0, stop: older
   notices would take places in the claims the checks count.
2. Send s0, save the answer; `gen.py judge answers.txt s0` must say OK. If 12 times its slowest unit is over 18 s, stop.
3. Send c1 to c5 one at a time into the same file; `gen.py judge answers.txt` must exit 0.

## Locks and tables written

- **Table locks**, in the calls (until each unit is undone), the apply and the rollback (until commit): SHARE ROW EXCLUSIVE on `auth.users`
  and `org_ai_connection_settings_audit` from the foreign keys and the trigger. Sign-ins and changes of the switch wait, reads do not. The
  rollback, which every unit of the calls runs too, takes ACCESS EXCLUSIVE on `org_ai_connection_settings_audit` and
  `org_ai_connection_notices`, and, from the DROP TABLE until its end, on `auth.users`: sign-ins and reads of it wait. A wait of ours ends
  after 3 s and nothing changes.
- Written by the calls and undone: auth.users, users, organizations, organization_plans, organization_members, org_ai_connection_settings,
  org_ai_connection_settings_audit, org_ai_connection_notices, supabase_migrations.schema_migrations (a DELETE of 0 rows).

## Apply

1. After 20270105100000 and every other lower version: its pre-check refuses while a later version is in the ledger, and until it is applied "AI apps have stopped
   working" is not true.
2. `precheck-20270109100000.sql`: one row, `ok`; it raises when a term is red. `changes_last_7_days` in its answer is the number of
   earlier changes the first claim will send e-mails about.
3. `apply-20270109100000.sql` as one call, then `postcheck-20270109100000.sql`: one row, `ok`.
4. The portal may go live before or after. Before: the job sends nothing and raises one error signal a day (`claim_missing_function`).
   After: notices wait and are sent with the late sentence.

From the apply on, a check that pins the triggers of `org_ai_connection_settings_audit` (`../backlog-4263-prod/postcheck-20270101100000.sql`)
is red: it needs a new final from the generator.

## Rollback

`rollback-20270109100000.sql` drops everything above. It refuses while notices are not sent yet and their exact number is not acknowledged in
the same call (`SET LOCAL keepr.rollback_4297n_ack_due_count = '<n>';`). Phase 1's rollback refuses while this migration is applied. Applied
again within 7 days, the first claim sends an e-mail about each change of those days once more.
