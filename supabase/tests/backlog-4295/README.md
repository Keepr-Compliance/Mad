# BACKLOG-4295 PR-1 kit: web read wrappers (migration 20261231100000)

Generated files in this folder are written by `gen.py` (with `harness.py`); do not hand-edit them. This README is
hand-written, and the two `answer-s0-*.txt` are saved kt-sql answers that the judge's selftest reads: `refused` (the migration refused)
and `rollback-refused` (migration and four frames ok, the rollback refused; ids replaced by numbered zeros). Both name the
version this migration had when they were saved. No fully green real answer exists yet.

| Migration | Generator | Apply file | Post-check (read-only, after the commit) | Rollback |
|---|---|---|---|---|
| 20261231100000 (four web_ read wrappers) | `gen.py` | `apply-20261231100000.sql` | `postcheck-20261231100000.sql` | `rollback-20261231100000.sql` |

Checks: `python3 -I gen.py check`, `python3 -I gen.py selftest`, and the negative control
`python3 -I gen.py selftest --control-green-ok` (must exit 1). All three run in CI (Harness Python Gates, part rest).
`python3 -I gen.py bodies` prints every pinned body md5; `python3 -I gen.py footprint` what the calls write.

## Production list

An entry of the production release list, sitting 4: `../backlog-4272-release/gen_4293s4.py`. The marker at the end of line 1 of the apply
file was added for that list; without it the file is the one sent on the hosted test database. `postcheck-20261231100000.sql` of this
folder is not listed: it returns a row and does not raise. The list has a read that asks its terms and raises.
`DRAFT-ROLLBACK-LIST-20261231100000.txt` is made by the same generator.

## Post-check after a committed apply

`postcheck-20261231100000.sql` is one read-only SELECT and answers one row: `all_ok` must be true and `failed` empty. It asserts
the migration's own post-check rows, the exact grants of the four functions (any grantee), the ten dependency bodies at
their pins and the ledger row. It names no other object, so it holds on a database with any other migration applied.
`../backlog-4263-prod/postcheck-20261231100000.sql` and `postcheck-final-4295w1.sql` are the generated checks of the whole
AI connection lane; they cover the four functions too, and the first one also reads the list of functions open to API roles.

## What the migration does

New functions only; no existing function, table or grant changes:

| Function | Reader(s) | Answer |
|---|---|---|
| `web_list_deals(p_status text, p_address_contains text, p_limit integer, p_cursor text)` | `_mcp_r_list_deals` | `{ok, result: <list_deals frame>}` |
| `web_get_deal(p_deal_id text, p_checklist_id text)` | `_mcp_r_get_deal`, `_mcp_r_deal_checklists` | `{ok, result: {deal, checklists}}` |
| `web_list_deal_messages(p_deal_id text, p_channel text, p_review text, p_limit integer, p_cursor text)` | `_mcp_r_list_deal_messages` | `{ok, result: <list_deal_messages frame>}` |
| `web_get_message(p_message_id text, p_part integer)` | `_mcp_r_get_message` | `{ok, result: <get_message frame>}` |

Each is VOLATILE SECURITY DEFINER, search_path '', owner postgres, EXECUTE authenticated only (REVOKE ALL from PUBLIC,
anon, authenticated, service_role first). The owner is `auth.uid()` from the caller's own JWT. Refusals
(`{ok: false, error}`), in order: `not_signed_in`, `impersonating`, `not_entitled` (`cloud_autosave_entitled()`),
`invalid_input`, `rate_limited` / `busy` (120 a minute, 10000 a UTC day, buckets `web_read_min:<user>` and
`web_read_day:<user>`), then the reader's `not_entitled` / `not_found` / `too_large`, `timeout`, `error`.

The pre-check pins the ten dependency bodies (five readers, `_mcp_bump`, `_mcp_impersonating`, `_mcp_reader_ok`,
`_mcp_refuse`, `cloud_autosave_entitled`); a later migration that changes one of them must re-pin here.

Apply after 20261221115000 (BACKLOG-4275): the two message readers are pinned at the bodies 20261221100000 leaves, with
the last argument `p_files`. On a database without them the pre-check refuses and nothing changes. The wrappers pass
`p_files` false, always.

## Order

The pre-check requires no ledger version, only that 20261231100000 is absent. The versions between 20261221115000
and this one in this tree (20261222100000 to 20261222130000 of BACKLOG-4292, 20261229100000 and 20261229110000 of
BACKLOG-4276, 20261230100000 and 20261230110000 of BACKLOG-4293) write none of the ten dependencies. Apply in version order.

Rollback, in this order:

1. 20270102100000 (BACKLOG-4293 phase 2b), then 20270101100000 (BACKLOG-4297), once they are applied. `rollback-20261231100000.sql`
   refuses while any later version is in the ledger.
2. 20261231100000 (this migration).
3. 20261230110000, 20261230100000, 20261229110000, 20261229100000.
4. The rest, newest first: 20261222130000 to 20261222100000, 20261221115000 to 20261221100000, 20261220190000 and older.

While 20261231100000 is applied:

- These rollbacks refuse ("later version in the ledger"): 20261217100000, 20261217110000, 20261217120000, 20261220110000,
  20261220120000, 20261220130000, 20261220160000, 20261220170000, 20261220180000, 20261220190000, 20261229100000,
  20261229110000, 20261230100000, 20261230110000.
- 20261221100000's refuses while `web_list_deal_messages` or `web_get_message` exists: it would put the readers' earlier
  signatures back and break the two message functions.
- These do not look at it: 20261221110000, 20261221115000 (they stop at versions of their own item).
- Rollbacks not named here have no later-version rule.
- A migration with a lower version that is applied after this one can be rolled back only after this one is.

## Notes for PR-2 (the portal pages)

- Call with POST (`supabase.rpc` default) and the signed-in session client: a GET runs read-only and the budget write
  fails; a service or support-session client has no EXECUTE.
- Call the read functions one after another, or retry once on `busy`: `_mcp_bump` holds the person's minute row until
  the call's transaction commits, and a second call waits 1 s for it before answering `busy`. A deal page that fires
  `web_get_deal` and `web_list_deal_messages` at the same time can get `busy` on one of them.
- `not_entitled` also means the messages upload switch is off (message wrappers), the same code as no licence.
- `checklists.more` true: a reader cut applied (30 lists, 500 items, 60 KB); re-call with `p_checklist_id`. There is no
  only-open option. A todo's `due_date` is in frame v2 only (the AI writes switch on).
- Message answers name no file: `files` is `[]` and `files_more` is 0 for every message, whatever the files switch or the
  person's attachments setting is. An attachment count on a page is therefore always 0.
- Known differences from the AI path: the web path has no global off switch (the AI path has `mcp_settings.enabled`;
  here only the rollback removes the functions) and writes no call-log row (`mcp_call_log`) and no message-read row.

## Hosted-test calls (WRITTEN, NOT SENT)

For the hosted test database only, never production, with 20261221100000 to 20261221115000 applied (the ten dependencies
at the pinned bodies) and 20261231100000 NOT applied. Each call file is many top-level statements sent as one call (one implicit transaction):
statement_timeout 45 s, lock_timeout 3 s, idle_in_transaction_session_timeout 60 s; exactly one main block, ending in an
unconditional `RAISE EXCEPTION '<KIND>-ANSWER <json>'`: nothing persists. The fixture refuses (no answer) if the ledger
row or a web_ function is already present, or if AG's state is not entitled with messages upload on and AG's install
active.

| Order | File | Units (each undone) | Expected |
|---|---|---|---|
| 1 | `harness-4295-s0-structure.sql` | structure: fixture, migration, one call of each wrapper as AG, one refusal, the budget rows, the rollback | 2 to 5 s |
| 2 | `harness-4295-controls-1.sql` | clean, M_owner_from_request, M_no_entitlement_list, M_no_entitlement_deal, M_support_list, M_support_deal, M_support_msgs | 5 to 15 s |
| 3 | `harness-4295-controls-2.sql` | clean, M_support_msg, M_labels_dropped, M_needs_review_hidden, M_grant_anon, M_no_budget, M_invoker | 5 to 15 s |
| 4 | `harness-4295-controls-3.sql` | clean, M_no_signed_in, M_files_list, M_files_get, M_files_switch | 4 to 12 s |

Timings are estimates, not measured. Send one call at a time from the repo root, appending each answer to `answers.txt`:

1. `python3 -I supabase/tests/backlog-4295/gen.py check`.
2. Send s0; `python3 -I supabase/tests/backlog-4295/gen.py judge answers.txt s0`. **Stop unless it prints `s0: structure OK`.**
   A refused migration prints `s0: structure RED, migration refused, nothing changed` with the reason and exits 1.
3. Send controls 1, 2, 3; then `python3 -I supabase/tests/backlog-4295/gen.py judge answers.txt` (exit 0 only when every
   clean unit is all PASS and every mutation unit is red on its named checks).

Each call is expected to answer with an error (HTTP 400) carrying the ANSWER. An HTTP 200 answer means something
committed: stop and report.

### Tables written (all rolled back)

- Fixture, direct (`SET LOCAL session_replication_role` around the inserts, never `set_config()`): auth.users,
  public.users, public.organizations, public.organization_plans, public.organization_members, public.cloud_deals,
  public.cloud_deal_checklists, public.cloud_deal_checklist_items, public.cloud_messages, public.cloud_message_links,
  public.cloud_message_files (one row);
  UPDATE public.cloud_autosave_settings (the fixture users' rows: active install, notice version).
- Fixture, through product functions: member_addons (`assign_member_addon` as service_role), cloud_autosave_settings
  (`set_my_cloud_autosave` as the user).
- Fixture, singleton: UPDATE public.cloud_release_switches (messages_upload and files_upload on, only when one is off; see Locks).
- Controls: public.impersonation_sessions (one row for AG, inserted and deleted per wrapper), public.mcp_rate_counters
  (the web_ buckets of the fixture users, written by the wrappers; cleared and set by the harness, keyed to them).
- The migration and rollback under test: CREATE / DROP FUNCTION of the four web_ wrappers, their grants, DELETE of the
  ledger row (0 rows).

### Locks

- `public.cloud_release_switches`: the singleton row is updated (messages_upload and files_upload on) only when one of them is
  off (files_upload is off by default, so expect it); its row lock is held until the call ends. Other sessions that change the switch wait; readers do not.
- `_mcp_bump` prunes up to 200 `mcp_rate_counters` rows older than a day (row locks, SKIP LOCKED), undone with the call.
- No table lock; the catalog rows of the four new functions per unit.

Reasons and the review of this design: the BACKLOG-4295 tracker comments.
