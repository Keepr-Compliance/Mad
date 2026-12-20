# BACKLOG-4284 stage 1: committed hosted-test sitting, send order

Hosted TEST database only. One sender. Each step is one call, one transaction.

## Files

| File | What it is | md5 |
|---|---|---|
| `apply-20261217100000.sql` | migration `20261217100000_backlog_4284_templates_read_side.sql` byte for byte (md5 1fa6cae9f6aac211f1f64fe14a83695b), then one ledger INSERT | b2ed61b5be13696ac58ab01fc35a8ebb |
| `apply-20261217110000.sql` | migration `20261217110000_backlog_4284_templates_write_side.sql` (96e2b0d3fd2e31b0911d85c67ebbeafb), then one ledger INSERT | 10b4cc6f5462d2f9546fff73ec7bdf84 |
| `apply-20261217120000.sql` | migration `20261217120000_backlog_4284_templates_consent_gate.sql` (778bb09103dce03bc4727a2952dcc30e), then one ledger INSERT | 6d00c466aa9d167857502c93471cdff3 |
| `rollback-20261217110000.sql`, `rollback-20261217100000.sql` | the rollback files (gen.py, build.py) | |
| `harness-4284-g2-cold.sql` | gate G2: one rolled-back call | generated; `build_sitting.py check` |
| `../backlog-4263-prod/postcheck-20261217100000.sql`, `-20261217110000.sql`, `-20261217120000.sql` | read-only post-checks, one SELECT each | 8ac559c96a5ad6fdf5111bd1673d0404, 9c931910c4e26636dd5252f87b9b7da3, af75b3944ddd3927f000e456d69032dd |

`build_sitting.py write` generates the apply files and the G2 call. `build_sitting.py check` runs in CI. It fails when:

- an apply file's first bytes do not have the migration file's md5;
- its tail is not the ledger INSERT of its own version and name;
- its md5 is not the pinned one;
- the G2 call breaks the pre-send rules.

`build_sitting.py judge <answer>` judges the G2 answer (step 5). `build_sitting.py footprint` prints the G2 subset counts.

## Standing rules

- **A commit is proven only by a state read after the send, never by the answer.**
  - The state read covers the ledger rows of the three versions, the 13 function names, the three body md5s of `_cloud_todo_apply` / `_cloud_todo_apply_op` / `_mcp_todo_call`, the `mcp_call_log_tool_check` md5, `notice_version`, idle-in-transaction count and waiting locks.
  - NOTICEs are dropped on success.
- **Lost answer** (no HTTP answer, or a reset):
  - send the state read once;
  - decide from the ledger row and the function names;
  - **never re-send a committing file.**
  - A re-apply that did commit would refuse a second send anyway: its pre-check refuses.
- **An error answer on a committing file means the transaction rolled back.** Confirm with the state read, then stop and report. No repair.
- **Stop at:**
  - any send past 30 s;
  - idle-in-transaction > 0 or a waiting lock before a send;
  - a post-check not `ok`, or `report_only` not empty;
  - a read-back not as listed below.

## Steps

### 1. Pre-reads (read-only)
- **Commits:** no.
- **Locks:** none.
- **Expected:**
  - the three ledger rows absent;
  - none of the 13 functions present;
  - base body md5s 015f9e647e988e6c81791d9ee4e6750f / 578937ce684aca20cc9c7d6d6c4bd71c / 24dc57e7e421bf61eb49e5a51a14436a;
  - tool CHECK md5 e307df747929b9f4199d0f440f42d7d5;
  - no call-log row naming `list_checklist_templates` or `attach_template`;
  - no connection on notice version 3 or later;
  - highest ledger version 20261210100000 (`four.sql` ledger_max): no version above 20261217100000.
- **Gates (stop if either fails):**
  - zero template-tool call-log rows. Otherwise the 100000 rollback keeps the wide tool CHECK and the G3 re-apply refuses.
  - no ledger version above 20261217100000. Both rollbacks refuse on any later version (`rollback-20261217110000.sql` above 20261217110000, `rollback-20261217100000.sql` above 20261217100000, lines 29-31 of each), so G3 could not finish.

### 2. Apply 20261217100000, then its post-check
- **Commits:** yes.
  - nine functions;
  - `mcp_call_log_tool_check` re-added with the two tool names;
  - ledger row 20261217100000.
- **Session statements inside the transaction:** plain `GRANT CREATE ON SCHEMA public TO mcp_reader`, then `SET ROLE mcp_reader` … `RESET ROLE`, then `REVOKE CREATE`.
- **Locks:** ACCESS EXCLUSIVE on `mcp_call_log` (CHECK drop and re-add) until commit; lock_timeout 3 s.
- **Expected:** no error; post-check `postcheck-20261217100000.sql` answers `ok`, `''`.
- **Lost answer:**
  - ledger row and the nine names present = applied; run the post-check;
  - both absent = not applied: stop.

### 3. Apply 20261217110000, then its post-check
- **Commits:** yes.
  - three bodies replaced, to md5 d3c73a0efa379e77de2ca3f546544197 / be677deb5d0e682f7bc248d4f5b56b75 / fa142e8334fae865d0150f55a4d9448c;
  - four new functions;
  - ledger row 20261217110000.
- **Locks:** pg_proc rows only; no table lock.
- **Expected:** no error; `postcheck-20261217110000.sql` answers `ok`, `''`.
- **Lost answer:** as step 2, keyed on ledger row 20261217110000 and the four new names.

### 4. G3: the rollback files on committed state, then re-apply both
Send nothing else between step 3 and step 4. No template-tool call may run before G3 is met.

**Gates, read with `four.sql` before 4a and again before 4b (stop if either fails; send nothing):**
- **Ledger:** before 4a, no version above 20261217100000 other than this sitting's 20261217110000; before 4b, no version above 20261217100000 at all. 4a refuses on any version above 20261217110000 and 4b on any version above 20261217100000.
- **Template-tool call-log rows: recount; any row = stop.** A committed row naming `list_checklist_templates` or `attach_template` makes 4b keep the wide tool CHECK (it raises a NOTICE, not an error, and the NOTICE is dropped on success). 4c's 20261217100000 pre-check then refuses, and the kit has no repair for it.

**4a. `rollback-20261217110000.sql`**
- **Commits:** yes. The three base bodies come back, the four functions are dropped, and ledger row 110000 is deleted.
- **Locks:** pg_proc rows.
- **Read back:**
  - the base body md5s (step 1);
  - ledger row 100000 only;
  - the nine names only.
- **Lost answer:** the same read.
  - Row 110000 gone with base bodies = rolled back.
  - Row present with the 110000 bodies = not run.
  - Mixed: stop.

**4b. `rollback-20261217100000.sql`**
- **Commits:** yes.
  - nine functions dropped (one under plain `SET ROLE mcp_reader` … `RESET ROLE`);
  - tool CHECK narrowed;
  - ledger row 100000 deleted.
- **Locks:** ACCESS EXCLUSIVE on `mcp_call_log`.
- **Read back:**
  - no 4284 ledger row and none of the 13 names;
  - **tool CHECK md5 e307df747929b9f4199d0f440f42d7d5.** If the md5 differs, the wide list was kept: stop, because 4c would refuse.
- **Lost answer:** the same read.
  - Both absent = rolled back.
  - Row 100000 and the nine names present = not run.

**4c. Re-apply:**
1. `apply-20261217100000.sql`, then its post-check.
2. `apply-20261217110000.sql`, then its post-check.

Expected answers and the lost-answer rule are as in steps 2 and 3.

**G3 is met** when 4a and 4b each read back as above and both re-applies post-check `ok`.

### 5. G2: `harness-4284-g2-cold.sql`
- **When, and the order (the 15-minute idle rule wins over a just-in-time pre-send read):**
  1. After the 4c post-checks, send the pre-send read for G2: `four.sql` and the table counters (`stat.sql`).
  2. Then at least 15 minutes with no send from this sender to this database.
  3. Then G2, once. It is the first send after the idle.
  4. Then the state read and the counters, straight after the answer.
  - The pre-send read's idle-in-transaction and waiting-lock values are therefore up to 15 minutes old. For G2 only, that replaces the "read before a send" stop rule. It is safe because G2 rolls back and runs under lock_timeout 3 s: a lock held by another session makes G2 answer an error. It does not write.
  - The idle covers this sender only. Other lanes' calls to the shared test database are not excluded. The backend check in the judge (below) is what shows run 1 ran on a new backend.
- **Commits:** no.
  - One transaction ending in an unconditional outer `RAISE EXCEPTION 'G2-ANSWER …'`. The transaction rolls back.
  - An HTTP 200 answer means it COMMITTED: stop and report.
  - Sequences it advances, such as the call-log id, stay advanced.
- **Settings:** `SET LOCAL` only (statement_timeout 30 s, lock_timeout 3 s, idle_in_transaction 60 s; 3 s for the anon step). The helpers' `RESET ROLE` after each API-role call is the same as in the earlier hosted-test calls.
- **What it does:**
  1. **Refuses** (`G2-REFUSED`) unless ledger rows 20261217100000 and 20261217110000 exist and the 16 function bodies equal the post-check md5s.
  2. **Creates its fixtures:** one invented `@example.test` user, one organization on the team plan, Keepr Cloud on, one write connection on version 3, one deal, two 200-item templates (`KT4284 G2 …`). Ids come from `gen_random_uuid()`.
  3. **Run 1:** the first attach of the session, as postgres through `public.mcp_attach_template`.
  4. **Run 2:** the second template through the anon wrapper path under anon's 3 s limit. The portal secret is placed in `portal_secret_prev_sha256` for the call only.
- **Locks:** row locks on the settings rows it updates (`mcp_settings`, `mcp_write_settings`, `cloud_release_switches`) and on its own fixture rows, for the length of the call.
- **Tables its own statements write** (pinned in `build_sitting.py` `G2_FOOTPRINT`; check goes red on drift):
  - UPDATE `cloud_release_switches`, `mcp_settings`, `mcp_write_settings`;
  - DELETE FROM `mcp_rate_counters`;
  - INSERT INTO `auth.users`, `users`, `organizations`, `organization_plans`, `organization_members`, `checklist_templates`, `checklist_template_items`, `mcp_connections`, `mcp_tokens`.
  - The product functions it calls (`mcp_register_client`, `assign_member_addon`, `set_my_cloud_autosave`, `cloud_upsert_deal`, `mcp_attach_template`) write further tables.
  - **Measured subset:** the G2 file is a subset of `harness-4284w-time-cap-anon.sql`. That rolled-back call was sent on 2026-12-17 at 05:22 UTC, under the standing class of 247 row b0c521c6.
    - Own-statement tables: 13 of that file's 15, 0 outside.
    - Public functions named: 23 of that file's 48, 0 outside.
    - Command: `build_sitting.py footprint`. `check` goes red if either set leaves the subset.
    - So the tables the product functions write are the ones that call's counter difference already showed. A function name in the file bounds what the call can reach; it does not prove the function ran.
  - Table counters count rolled-back writes, so all of these show in the step 7 counter difference.
- **Expected:** a `G2-ANSWER` error body.
- **Judge:** `python3 -I supabase/tests/backlog-4284/build_sitting.py judge <answer file>`. One verdict, in this order of precedence. This rule governs; the pass line in the G2 file's header comment predates it.
  - **FAIL** (exit 1), if any of these holds:
    - refused, or no answer;
    - run 1 or run 2 is not an `added` attach of 200 written items;
    - **run 1 (cold, as postgres) ≥ 3000 ms;**
    - run 2 (anon, at the cap) ≥ 3000 ms.
  - **CAP RE-OPENS** (exit 3): 1500 < run 1 < 3000 ms. Decision 110 (e05aefef) and PLAN-S1 §6: the cap needs a cold time ≤ 1.5 s.
  - **SESSION NOT FRESH** (exit 4): the backend's age when the transaction started is above 5000 ms, or absent from the answer. Run 1 is then not shown to be the first touch of a new backend.
    - That age is `run1_session_age_ms` − `run1_tx_start_to_step_ms` (backend_start from `pg_stat_activity`).
    - The five 2026-12-17 timing answers read 548–710 ms: every kt-sql send got a backend started for it.
    - The answer has no field for the time since the last call to the database, so the judge cannot check the 15-minute idle. The idle is the sender's rule.
  - **PASS** (exit 0): otherwise.
  - A FAIL or CAP RE-OPENS, or a `timeout` / `busy`, re-opens the cap of 200 (decision 109 S2).
- **Limitation (stated in the answer):** the fixture rows are written by the call, so they are in cache.
  - The number measures session start and relation / plan first touch, not disk reads.
  - The deal holds 0 items at run 1 and 200 at run 2.
  - Run 2 is the second attach of the session.
- **Lost answer:** read the state. The ledger and bodies are unchanged by design. Do not re-send without the lane's go and a new 15-minute idle after that read.

### 6. Apply 20261217120000, then its post-check
- **Before:**
  - notice_version 2;
  - no connection on notice version 3 or later;
  - live pending approval requests recorded (the bump expires them).
- **Commits:** yes.
  - `mcp_settings.notice_version` 2 → 3; the trigger expires pending approval requests;
  - ledger row 20261217120000;
  - no function changes.
- **Locks:** EXCLUSIVE on `mcp_authorization_requests` and the `mcp_settings` row until commit.
- **Expected:** no error; `postcheck-20261217120000.sql` answers `ok`, `''`.
- **Lost answer:**
  - notice_version 3 with ledger row 20261217120000 = applied;
  - notice 2 without the row = not run.
- **After this step:** once a version-3 connection exists, the 120000 and 110000 rollbacks refuse.

### 7. Final reads (read-only)
- **Commits:** no.
- **Read:** the state read, the public-function list, and the table counters.
- **Expected deltas from step 1:**
  - three ledger rows;
  - 13 more public functions;
  - bodies at the 110000 md5s;
  - tool CHECK wide;
  - notice 3;
  - the call-log sequence advanced;
  - table counters changed only inside the footprint:
    - committed: `supabase_migrations.schema_migrations`, `mcp_settings`, `mcp_authorization_requests` (trigger) and the catalog;
    - rolled back but counted: the step 5 G2 tables, plus the tables the product functions it calls write.
    - Compare those functions' tables with the counter difference of the earlier rolled-back sitting calls, which ran the same functions.
