# BACKLOG-4305 kit: an admin ends every AI app connection of the brokerage at once

`gen.py` writes `supabase/migrations/20270110100000_backlog_4305_disconnect_org_ai_apps.sql` and every `.sql` file here, from `migration.py` (the migration's texts), `harness.py` (rolled-back
calls, mutations), `side_reds.py` (what else a mutation turns red, and why) and `race.py` (two sessions). Do not hand-edit them.

**Nothing here has run on the hosted test database.** Everything has run on a local PostgreSQL 18 replayed from the migrations through
20270109100000, with stubs for the tables and helpers no migration creates: all 41 calls (the 96 mutations red on the checks that name them, the clean unit
green in every call and 12 times in a row) and both two-session sittings. The hosted database runs PostgreSQL 17.

## What it adds

| Object | |
|---|---|
| `disconnect_org_ai_apps(uuid)` | the action: `authenticated` only, the caller checked inside with the switch's own text |
| table `org_ai_disconnect_events` | one row per use: the kind, who, when, how many active connections ended and of how many people; for 90 days also whose (ids) |
| table `org_ai_disconnect_notices` | one row per use and person, with its sending state |
| `_org_ai_disconnect_notice_queue(uuid)` | writes the notices of an event; no API role |
| `org_ai_disconnect_notice_claim`, `_done`, `_gave_up_list`, `_gave_up_ack` | the e-mail job, `service_role` only, each checks its caller |
| `org_disconnect`, `removed_from_org`, `deactivated_in_org` | three more values in the event CHECK of `mcp_call_log`; only the first is written here |

No existing function is changed. The migration is applied after 20270109100000 and uses none of its objects.

- **Who loses connections:** everybody with a membership row in the brokerage and an account, any role, any licence status, the presser included. The switch's
  own rule leaves out suspended and expired members, so it is not used.
- **What ends:** claimed authorization requests, codes, tokens, connections, pending ones too. A connection belongs to a person, so the use for the person's own
  deals ends as well. Only active connections are counted in the answer and in the notices.
- **One unit, all or nothing:** the four deletes, one log row per person, the event row.
- **Busy rows:** a lock wait of more than 2 seconds, or a deadlock, undoes the try. At most three tries, none started after 5 seconds, then `busy` and nothing
  changed. An undone try does not count towards the ten uses an hour.
- **The notices come last, on their own.** An error there is a warning in the database log and the disconnect stays. The next claim (every 5 minutes) queues them
  from the event row, for events of the last 7 days: the admins of that moment and the people stored on the event. The claim says how many it had to queue
  (`backstop_queued`) and how many events still have none (`events_without_notices`).
- **Who is told:** every active admin and IT admin, and everybody who lost an active connection. One e-mail per person and use. Only the admins' rows name who did it;
  the table refuses a member's row that does. The copy of name and address is cleared when a notice ends: sent, skipped, or given up and acknowledged.
- **The kinds of an event.** `everyone`: this action, the default; admins and the people who lost a connection are told. `member_removed` and `member_deactivated`: written by a later
  migration (BACKLOG-4306), by nothing here; **nobody** is told, neither admins nor the person (the owner's decision 15 of 2026-12-26). The queue writes nothing for them, the claim
  never hands them out and never counts them as events without notices. So a sender needs no text for them: it never sees them, and the claim's answer has no `kind`.
  `done_by` may be empty for those two, never for `everyone`.
- **For BACKLOG-4306:** a deactivation that could not end the connections at once is recorded in a table of 4306's own, not in `org_ai_disconnect_events`: with no people counted the
  list `affected` must be empty, so a pending row there could not name the person.
- **A use that ends nothing** still writes its event and tells the admins.
- **What is kept, and for how long:**

  | What | How long |
  |---|---|
  | the event: who did it (id), when, connections ended, people affected | for good, as the switch's history; it goes with the brokerage |
  | whose connections ended (`affected`, ids) | 90 days. Then the claim, the sender's run, empties the list (at most 500 events per claim); the event and both numbers stay. Nothing else empties it: on a database no sender visits, such as the hosted test database, the ids stay until a sender runs. The backstop needs the list for 7 days |
  | a finished notice (sent, skipped) | 30 days; a given-up one 90 days, and only once its alert was acknowledged |
  | the copy of who did it, in the admins' notices | until the notice is finished |
  | one row per person in `mcp_call_log` (`org_disconnect`) | as every row of that table; it goes with the person's account |

- **The order of the claim:** brokerages take turns; within a brokerage its admins first, then the older event, then the notice id.

## Rolled-back calls

Hosted test database only (each file refuses elsewhere), with 20270109100000 applied and nothing at or above 20270110100000. Each is one call that ends in
`RAISE EXCEPTION 'CONTROLS-ANSWER <json>'`: HTTP 400 is expected, HTTP 200 means something was committed: stop. Limits: statement 25 s, transaction 30 s, lock
wait 3 s; no unit starts after 20 s.

**Real accounts are not touched.** The brokerages and people are invented inside the call. The action is called through one helper, `pg_temp.press`, which refuses any brokerage this
call did not invent. `check` pins that helper, the fixture and the two other helpers that write connections by md5, and refuses in every file: the action named anywhere else in any
spelling, a fixed id that is not the call's, a key given another id, and any other write to an `mcp_` table. It reads text: a name put together from pieces would pass. The mutation that reaches too far reaches only the call's own brokerages. Every unit, clean or mutated, counts the connections, tokens, codes and
claimed requests of all other accounts before and after (`C_outside_same`); the judge refuses an answer where they differ or were not counted.

1. `gen.py check`, then `gen.py sends`: the md5 of every file, by sitting. **A sitting starts with the pre-check** and has at most 20 sends with it.
2. Send the pre-check. Stop unless it says `ok`. Its `reported` carries `mcp_call_log_rows`, the rows the apply will scan while it holds that table: copy the number
   into the apply's note.
3. Send one file at a time, append its answer to one file for the whole kit, and judge it before the next: `gen.py judge answers.txt <call>`. Anything but OK is a stop. The
   last line before OK names the next file and says **send** or **STOP**.
4. At the end `gen.py judge answers.txt` must exit 0.

**`C_outside_same` red: a stop, and perhaps nobody's fault.** The check counts the connections, tokens, codes and claimed requests of all other accounts at the start and at the end of
a unit. A real refresh, connect or disconnect on that database in between changes the numbers. Then:

1. Stop. Send nothing more of the sitting.
2. Read the two sets of numbers in the answer (`connections/tokens/codes/requests`, before then after). Read the time of the call, and `mcp_connections` (`consented_at`, `activated_at`) and
   `mcp_tokens` (`issued_at`) for that time, as counts only: was there a real refresh (two tokens more), a connect (a connection, a code, two tokens) or a disconnect?
3. Report both. The same file may be sent again **only after a new line to the coordinator**, and only when a real event explains the numbers. Unexplained: it stays a stop.

**When:** in a quiet window, **not while the owner or anybody else is testing AI apps on that database** (see the locks below).

**Time rule.** A file must fit in 25 s. The next one is sent only when its units, each as slow as the slowest unit OF ITS KIND that has answered, need at most
18000 ms. Kinds: clean, light mutation, repeated run, heavy mutation (the order: 24 cases), slow unit (it sleeps up to 7.8 s on purpose), large. A kind that has not answered counts
with a first guess, below, and never with less than a kind it resembles. Four units in a file on the first sitting; after a green one they may be regrouped.

| Kind | Slowest on the local database (ms) | First guess (ms) |
|---|---|---|
| clean | 115 | 4000 |
| light mutation | 106 | 4000 |
| repeated run | 153 | 2900 |
| heavy mutation | 115 | 4000 |
| slow unit | 7876 | 8900 |
| large | 482, of it 45 for the action | 12000 |

| Sitting | Order | Call | File | Units | Needs, with the first guesses |
|---|---|---|---|---|---|
| 1 | 1 | s0 | `harness-4305-s0-structure.sql` | clean, M_only_mine | 1 clean x 4000 + 1 light mutation x 4000 = 8000 ms |
| 1 | 2 | c01 | `harness-4305-controls-01.sql` | clean, M_any_brokerage, M_active_members_only, M_switch_predicate | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 1 | 3 | c02 | `harness-4305-controls-02.sql` | clean, M_no_status_skipped, M_not_the_presser, M_agents_only | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 1 | 4 | c03 | `harness-4305-controls-03.sql` | clean, M_active_connections_only, M_access_tokens_only, M_requests_left | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 1 | 5 | c04 | `harness-4305-controls-04.sql` | clean, M_also_turns_off, M_refused_while_off, M_refused_while_ai_apps_off | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 1 | 6 | c05 | `harness-4305-controls-05.sql` | clean, M_needs_plan, M_nothing_to_end_is_silent, M_one_notice_an_hour | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 1 | 7 | c06 | `harness-4305-controls-06.sql` | clean, M_agent_may, M_broker_may, M_it_admin_may_not | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 1 | 8 | c07 | `harness-4305-controls-07.sql` | clean, M_admin_of_any_brokerage, M_suspended_admin_may, M_support_session_may | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 1 | 9 | c08 | `harness-4305-controls-08.sql` | clean, M_personal_organization, M_nobody_signed_in, M_anon_may | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 1 | 10 | c09 | `harness-4305-controls-09.sql` | clean, M_public_may, M_queue_granted, M_claim_granted | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 1 | 11 | c10 | `harness-4305-controls-10.sql` | clean, M_wrong_person, M_event_without_people, M_counts_pending | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 1 | 12 | c11 | `harness-4305-controls-11.sql` | clean, M_logged_as_personal, M_not_logged, M_event_not_accepted | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 1 | 13 | c12 | `harness-4305-controls-12.sql` | clean, M_members_not_told, M_admins_not_told, M_presser_left_out | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 1 | 14 | c13 | `harness-4305-controls-13.sql` | clean, M_suspended_not_told, M_suspended_admin_told, M_members_told_who | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 1 | 15 | c14 | `harness-4305-controls-14.sql` | clean, M_notice_error_undoes, M_member_kind_tells_people, M_member_kind_tells_admins | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 1 | 16 | c15 | `harness-4305-controls-15.sql` | clean, M_alarm_counts_member_kinds, M_alarm_forgets_everyone, M_backstop_tries_member_kinds | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 1 | 17 | c16 | `harness-4305-controls-16.sql` | clean, M_a_fourth_kind, M_everyone_by_nobody, M_removal_needs_somebody | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 1 | 18 | c17 | `harness-4305-controls-17.sql` | clean, M_log_takes_one_new_value, M_no_lock_limit, M_no_notice_lock_limit | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 1 | 19 | c18 | `harness-4305-controls-18.sql` | clean, M_limit_not_put_back, M_no_second_try, M_tries_without_end | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 2 | 20 | c19 | `harness-4305-controls-19.sql` | clean, M_deadlock_not_caught, M_undone_try_counts, M_no_bound | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 2 | 21 | c20 | `harness-4305-controls-20.sql` | clean, M_no_backstop, M_backstop_reads_connections, M_gap_hidden | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 2 | 22 | c21 | `harness-4305-controls-21.sql` | clean, M_backstop_one_hour, M_list_kept_for_good, M_list_gone_after_89_days | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 2 | 23 | c22 | `harness-4305-controls-22.sql` | clean, M_numbers_go_with_the_list, M_event_goes_with_the_list, M_people_read_from_the_list | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 2 | 24 | c23 | `harness-4305-controls-23.sql` | clean, M_backstop_any_age, M_claim_any_caller, M_done_any_caller | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 2 | 25 | c24 | `harness-4305-controls-24.sql` | clean, M_list_any_caller, M_ack_any_caller, M_old_attempt_accepted | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 2 | 26 | c25 | `harness-4305-controls-25.sql` | clean, M_no_lease, M_sent_again, M_one_more_key | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 2 | 27 | c26 | `harness-4305-controls-26.sql` | clean, M_says_always_on, M_deleted_handed_out, M_ack_any_status | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 2 | 28 | c27 | `harness-4305-controls-27.sql` | clean, M_copy_outlives_send, M_copy_cleared_on_retry, M_copy_outlives_ack | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 2 | 29 | c28 | `harness-4305-controls-28.sql` | clean, M_copy_outlives_skip, M_events_readable, M_events_writable | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 2 | 30 | c29 | `harness-4305-controls-29.sql` | clean, M_notices_truncate, M_notices_not_required, M_rb_sees_one_value | 1 clean x 4000 + 3 light mutation x 4000 = 16000 ms |
| 2 | 31 | c30 | `harness-4305-controls-30.sql` | clean, M_rb_after_use | 1 clean x 4000 + 1 light mutation x 4000 = 8000 ms |
| 2 | 32 | r1 | `harness-4305-repeat-1.sql` | the clean unit 6 times, a new fixture each time | 6 repeated run x 2900 = 17400 ms |
| 2 | 33 | r2 | `harness-4305-repeat-2.sql` | the clean unit 6 times, a new fixture each time | 6 repeated run x 2900 = 17400 ms |
| 2 | 34 | h1 | `harness-4305-heavy-1.sql` | clean, M_members_first | 1 clean x 4000 + 1 heavy mutation x 4000 = 8000 ms |
| 2 | 35 | h2 | `harness-4305-heavy-2.sql` | clean, M_no_admins_first | 1 clean x 4000 + 1 heavy mutation x 4000 = 8000 ms |
| 2 | 36 | h3 | `harness-4305-heavy-3.sql` | clean, M_admins_across_brokerages | 1 clean x 4000 + 1 heavy mutation x 4000 = 8000 ms |
| 2 | 37 | h4 | `harness-4305-heavy-4.sql` | clean, M_oldest_first | 1 clean x 4000 + 1 heavy mutation x 4000 = 8000 ms |
| 2 | 38 | h5 | `harness-4305-heavy-5.sql` | clean, M_answer_not_in_turn | 1 clean x 4000 + 1 heavy mutation x 4000 = 8000 ms |
| 3 | 39 | h6 | `harness-4305-heavy-6.sql` | clean, M_order_by_random_id | 1 clean x 4000 + 1 heavy mutation x 4000 = 8000 ms |
| 3 | 40 | h7 | `harness-4305-heavy-7.sql` | slow clean, M_no_time_limit_on_tries | 2 slow unit x 8900 = 17800 ms |
| 3 | 41 | L1 | `harness-4305-large.sql` | large | 1 large x 12000 = 12000 ms |

### What each mutation shows

Caught by: the judge fails when one of these stays green. Also red: consequences, never proof; any other red is reported as a problem. A changed function body also makes
`C_rb_runs` red, because the rollback refuses a body the migration did not write. For every unit the judge compares what was really in place (bodies, modes, grants, the event
CHECK, the text of migration and rollback) with exactly what the unit must have.

| Mutation | Caught by | Also red | Why |
|---|---|---|---|
| `M_only_mine` | C_every_status_ended, C_answer_exact | C_backstop_exact_people, C_claim_keys, C_claim_says, C_code_refused, C_codes_tokens_gone, C_deadlock_tries_again, C_disconnect_survives_notice_error, C_event_row, C_gap_closed, C_log_rows, C_next_call_not_connected, C_no_plan_needed, C_notices_exact, C_only_admins_told_who, C_open_request_refused, C_pending_ended, C_refresh_refused, C_requests_gone, C_says_switch_off, C_ten_an_hour, C_tries_again, C_works_while_ai_apps_off, C_works_while_off | only AD loses connections: every press ends one connection of one person, so counts, event, log, notices, codes, tokens and requests of all others are wrong, in OX's presses too (XG keeps the connection) |
| `M_any_brokerage` | C_others_kept, C_no_plan_needed | C_answer_exact, C_backstop_exact_people, C_claim_keys, C_claim_says, C_codes_tokens_gone, C_deadlock_tries_again, C_disconnect_survives_notice_error, C_event_row, C_gap_closed, C_log_rows, C_next_call_not_connected, C_notices_exact, C_only_admins_told_who, C_says_switch_off, C_ten_an_hour, C_tries_again, C_works_while_ai_apps_off, C_works_while_off | a press for one of the two brokerages ends the other's as well, so the counts, the event, the log and the notices hold too many people; XG is ended with OT, so its own checks find nothing |
| `M_active_members_only` | C_every_status_ended, C_answer_exact | C_claim_keys, C_claim_says, C_codes_tokens_gone, C_event_row, C_log_rows, C_notices_exact, C_only_admins_told_who, C_says_switch_off, C_works_while_ai_apps_off, C_works_while_off | members who are not active keep their connections: fewer ended, logged and told, and their tokens still exist |
| `M_switch_predicate` | C_every_status_ended, C_answer_exact | C_claim_keys, C_claim_says, C_codes_tokens_gone, C_event_row, C_log_rows, C_notices_exact, C_only_admins_told_who, C_says_switch_off, C_works_while_ai_apps_off, C_works_while_off | the suspended and expired members keep their connections: fewer ended, logged and told, and their tokens still exist |
| `M_no_status_skipped` | C_every_status_ended, C_answer_exact | C_claim_keys, C_claim_says, C_event_row, C_log_rows, C_notices_exact, C_only_admins_told_who, C_says_switch_off, C_works_while_ai_apps_off, C_works_while_off | NL keeps the connection: one fewer ended, logged and told |
| `M_not_the_presser` | C_presser_ended, C_answer_exact | C_backstop_exact_people, C_claim_says, C_deadlock_tries_again, C_disconnect_survives_notice_error, C_event_row, C_log_rows, C_no_plan_needed, C_notices_exact, C_ten_an_hour, C_tries_again, C_works_while_ai_apps_off, C_zero_press | each presser keeps the own connection (AD, XA), so counts, event, log and notices miss one; A2's later press then finds AD's |
| `M_agents_only` | C_every_status_ended, C_answer_exact, C_presser_ended | C_backstop_exact_people, C_claim_keys, C_claim_says, C_codes_tokens_gone, C_deadlock_tries_again, C_disconnect_survives_notice_error, C_event_row, C_log_rows, C_no_plan_needed, C_notices_exact, C_only_admins_told_who, C_says_switch_off, C_ten_an_hour, C_tries_again, C_works_while_ai_apps_off, C_works_while_off | admins and brokers keep their connections, XA in OX's presses too: fewer ended, logged and told |
| `M_active_connections_only` | C_pending_ended, C_code_refused | C_codes_tokens_gone, C_every_status_ended, C_log_rows, C_works_while_off | the unfinished connections (AG's second, PP's) stay with their codes: the log counts them no more, and AG still has one |
| `M_access_tokens_only` | C_every_status_ended, C_codes_tokens_gone, C_refresh_refused | C_code_refused, C_deleted_skipped, C_disconnect_survives_notice_error, C_no_plan_needed, C_pending_ended, C_presser_ended, C_ten_an_hour, C_works_while_off, C_zero_press | the connections stay, so every check of who still has one is red, the approved code still works, and a second press counts them again |
| `M_requests_left` | C_requests_gone, C_open_request_refused | - | - |
| `M_also_turns_off` | C_switch_untouched, C_reconnect_works | C_claim_says, C_open_request_refused | the switch row says off from then on: the claim says so, and the approval page answers org_off before it looks at the request |
| `M_refused_while_off` | C_works_while_off | C_says_switch_off | nothing was ended while the switch is off, so there is no notice to say it |
| `M_refused_while_ai_apps_off` | C_works_while_ai_apps_off | - | - |
| `M_needs_plan` | C_no_plan_needed | C_backstop_exact_people, C_busy_after_three, C_deadlock_tries_again, C_disconnect_survives_notice_error, C_gap_closed, C_gap_reported, C_lock_limits, C_ten_an_hour, C_tries_again, C_undone_try_is_free | OX's plan has no key: every press for OX is refused, and the checks of tries, bound, lock limits and backstop press for OX |
| `M_nothing_to_end_is_silent` | C_zero_press | - | - |
| `M_one_notice_an_hour` | C_zero_press | C_copy_cleared_skipped, C_deleted_skipped | the second press tells nobody, so there is no notice of IT's to skip |
| `M_agent_may` | C_callers_refused | C_refused_changes_nothing | the press that should be refused ends the connections |
| `M_broker_may` | C_callers_refused | C_refused_changes_nothing | the press that should be refused ends the connections |
| `M_it_admin_may_not` | C_works_while_off | C_says_switch_off | that press is IT's, so nothing is ended and nobody is told while the switch is off |
| `M_admin_of_any_brokerage` | C_callers_refused | C_refused_changes_nothing | the press that should be refused ends the connections |
| `M_suspended_admin_may` | C_callers_refused | C_refused_changes_nothing | the press that should be refused ends the connections |
| `M_support_session_may` | C_callers_refused | C_refused_changes_nothing | the press that should be refused ends the connections |
| `M_personal_organization` | C_callers_refused | C_refused_changes_nothing | the press that should be refused writes an event |
| `M_nobody_signed_in` | C_callers_refused | - | - |
| `M_anon_may` | C_only_signed_in_people | - | - |
| `M_public_may` | C_only_signed_in_people | - | - |
| `M_queue_granted` | C_tables_closed | - | - |
| `M_claim_granted` | C_job_closed | - | - |
| `M_wrong_person` | C_event_row | C_claim_says, C_only_admins_told_who, C_zero_press | the notices name IT, and A2's press is written down as IT's |
| `M_event_without_people` | C_event_row, C_notices_exact | C_backstop_exact_people, C_claim_keys, C_claim_says, C_disconnect_survives_notice_error, C_gap_closed, C_only_admins_told_who, C_says_switch_off | the members come from the event, so only admins are told, now and by the backstop, and the numbers in the notices are 0 |
| `M_counts_pending` | C_answer_exact, C_event_row | C_claim_says, C_works_while_ai_apps_off, C_works_while_off | the two unfinished connections are counted, in every answer and in the notices |
| `M_logged_as_personal` | C_log_rows | - | - |
| `M_not_logged` | C_log_rows | - | - |
| `M_event_not_accepted` | C_answer_exact, C_every_status_ended | C_admins_first, C_backstop_exact_people, C_busy_after_three, C_claim_keys, C_claim_says, C_code_refused, C_codes_tokens_gone, C_copy_cleared_acked, C_copy_cleared_sent, C_copy_cleared_skipped, C_copy_kept, C_copy_kept_unacked, C_deadlock_tries_again, C_deleted_skipped, C_disconnect_survives_notice_error, C_done_answers, C_event_row, C_failed_retried, C_gap_closed, C_gap_reported, C_gave_up_acked, C_gave_up_listed, C_late_done_ignored, C_lock_limits, C_log_rows, C_log_values, C_next_call_not_connected, C_no_plan_needed, C_notices_exact, C_only_admins_told_who, C_open_request_refused, C_pending_ended, C_presser_ended, C_rb_refuses_later_rows, C_rb_refuses_used, C_refresh_refused, C_requests_gone, C_says_switch_off, C_sent_never_again, C_ten_an_hour, C_tries_again, C_undone_try_is_free, C_works_while_ai_apps_off, C_works_while_off, C_zero_press | every press for a brokerage with a connection fails on the CHECK of the log and is undone whole: every check that needs a press is red |
| `M_members_not_told` | C_notices_exact | C_backstop_exact_people, C_backstop_seven_days, C_claim_keys, C_claim_says, C_gap_closed, C_member_kinds_crowd_nobody_out, C_only_admins_told_who, C_says_switch_off | only the three admins are told, so the checks that count ten notices, and those of the backstop, are red |
| `M_admins_not_told` | C_notices_exact, C_zero_press | C_admins_first, C_backstop_exact_people, C_backstop_seven_days, C_claim_keys, C_claim_says, C_copy_cleared_acked, C_copy_cleared_sent, C_copy_cleared_skipped, C_copy_kept, C_copy_kept_unacked, C_deleted_skipped, C_done_answers, C_failed_retried, C_gap_closed, C_gave_up_acked, C_gave_up_listed, C_late_done_ignored, C_member_kinds_crowd_nobody_out, C_number_outlives_list, C_only_admins_told_who, C_says_switch_off, C_sent_never_again | no notice for an admin: the job checks work on the admins' notices of the first press, and a press that ends nothing tells nobody. The old event is queued for its admin only, so for nobody |
| `M_presser_left_out` | C_notices_exact | C_admins_first, C_backstop_exact_people, C_backstop_seven_days, C_deleted_skipped, C_member_kinds_crowd_nobody_out, C_number_outlives_list, C_only_admins_told_who, C_says_switch_off, C_zero_press | AD gets a member's notice instead of an admin's (AD lost a connection), and none after A2's press for A2; XA likewise in OX, also for the old events |
| `M_suspended_not_told` | C_notices_exact | C_backstop_exact_people, C_claim_keys, C_claim_says, C_gap_closed, C_only_admins_told_who, C_says_switch_off | people who lost a connection and are not active members are not told; in the backstop's case XG has just left |
| `M_suspended_admin_told` | C_notices_exact | C_claim_keys, C_claim_says, C_deleted_skipped, C_only_admins_told_who, C_says_switch_off, C_zero_press | SA becomes an admin's notice and SI gets one: other counts after both presses |
| `M_members_told_who` | C_notices_exact, C_only_admins_told_who | C_admins_first, C_backstop_exact_people, C_backstop_seven_days, C_claim_keys, C_claim_says, C_copy_cleared_acked, C_copy_cleared_sent, C_copy_kept, C_copy_kept_unacked, C_done_answers, C_failed_retried, C_gap_closed, C_gave_up_acked, C_gave_up_listed, C_late_done_ignored, C_lock_limits, C_member_kinds_crowd_nobody_out, C_says_switch_off, C_sent_never_again | the table refuses a member's row that names the admin, so no notice of a press with a member is written at all; the backstop fails the same way |
| `M_notice_error_undoes` | C_disconnect_survives_notice_error | C_backstop_exact_people, C_gap_closed, C_gap_reported | that press is undone, so there is no event whose notices are missing |
| `M_member_kind_tells_people` | C_member_kinds_not_queued | C_member_kinds_not_claimed | the notices the queue should not have written are handed out by the claim |
| `M_member_kind_tells_admins` | C_member_kinds_not_queued | C_member_kinds_not_claimed | the notices the queue should not have written are handed out by the claim |
| `M_alarm_counts_member_kinds` | C_member_kinds_no_alarm | C_member_kinds_crowd_nobody_out | the 120 older member events are counted as well |
| `M_alarm_forgets_everyone` | C_gap_reported | C_member_kinds_crowd_nobody_out, C_member_kinds_no_alarm | the condition is turned round, so it counts the member events instead |
| `M_backstop_tries_member_kinds` | C_member_kinds_crowd_nobody_out | - | - |
| `M_a_fourth_kind` | C_kinds_exact | - | - |
| `M_everyone_by_nobody` | C_kinds_exact | - | - |
| `M_removal_needs_somebody` | C_kinds_exact | C_member_kinds_crowd_nobody_out, C_member_kinds_no_alarm, C_member_kinds_not_claimed, C_member_kinds_not_queued | the member events of the fixture have no done_by, so that part of the call fails as a whole |
| `M_log_takes_one_new_value` | C_log_values, C_rb_refuses_later_rows | - | - |
| `M_no_lock_limit` | C_lock_limits | - | - |
| `M_no_notice_lock_limit` | C_lock_limits | - | - |
| `M_limit_not_put_back` | C_lock_limits | C_ten_an_hour | the bound check also reads the caller's lock limit after its presses |
| `M_no_second_try` | C_tries_again, C_deadlock_tries_again, C_busy_after_three | C_undone_try_is_free | the first busy row ends the call, so nothing is counted |
| `M_tries_without_end` | C_busy_after_three, C_busy_changes_nothing | - | - |
| `M_deadlock_not_caught` | C_deadlock_tries_again | - | - |
| `M_undone_try_counts` | C_busy_changes_nothing | - | - |
| `M_no_bound` | C_ten_an_hour | - | - |
| `M_no_time_limit_on_tries` | C_no_try_after_5s | - | - |
| `M_no_backstop` | C_backstop_exact_people, C_gap_closed, C_backstop_seven_days | C_member_kinds_crowd_nobody_out | the real event between the member events is never queued |
| `M_backstop_reads_connections` | C_backstop_exact_people, C_notices_exact | C_backstop_seven_days, C_claim_keys, C_claim_says, C_gap_closed, C_member_kinds_crowd_nobody_out, C_number_outlives_list, C_only_admins_told_who, C_says_switch_off | the connections are gone when the notices are queued, at once and later: only admins are told; a press that ended nothing, and an old event, find the people who still have one |
| `M_gap_hidden` | C_gap_reported | C_backstop_seven_days, C_emptied_never_queued, C_gap_closed, C_member_kinds_crowd_nobody_out, C_member_kinds_no_alarm | the answer of a claim no longer says 0 but nothing, in every check that reads that number |
| `M_backstop_one_hour` | C_backstop_seven_days | C_member_kinds_crowd_nobody_out | the real event between the member events is a day old |
| `M_list_kept_for_good` | C_list_gone_after_90_days | C_number_outlives_list | the old event is queued for the people still on its list as well, so there are two notices where one is wanted |
| `M_list_gone_after_89_days` | C_list_gone_after_90_days | - | - |
| `M_numbers_go_with_the_list` | C_event_and_numbers_stay, C_number_outlives_list | - | - |
| `M_event_goes_with_the_list` | C_event_and_numbers_stay | C_list_gone_after_90_days, C_number_outlives_list | the two old events are gone, so their lists are not there to be read and there is nothing to queue |
| `M_people_read_from_the_list` | C_number_outlives_list | - | - |
| `M_backstop_any_age` | C_backstop_seven_days, C_emptied_never_queued | C_number_outlives_list | all four old events were queued before, so the check of the number finds more than one notice |
| `M_claim_any_caller` | C_job_checks_caller | - | - |
| `M_done_any_caller` | C_job_checks_caller | - | - |
| `M_list_any_caller` | C_job_checks_caller | - | - |
| `M_ack_any_caller` | C_job_checks_caller | - | - |
| `M_old_attempt_accepted` | C_late_done_ignored | - | - |
| `M_no_lease` | C_leased | C_copy_cleared_sent, C_deleted_skipped, C_done_answers, C_failed_retried, C_late_done_ignored, C_retry_waits, C_sent_never_again | notices come out again in the next claim with more attempts than the checks expect |
| `M_sent_again` | C_sent_never_again | C_failed_retried | the sent notices come out beside the failed one |
| `M_one_more_key` | C_claim_keys | - | - |
| `M_says_always_on` | C_says_switch_off | - | - |
| `M_deleted_handed_out` | C_deleted_skipped | C_copy_cleared_skipped | the notice of the deleted account is not skipped, so its copy is not cleared |
| `M_ack_any_status` | C_gave_up_acked | - | - |
| `M_copy_outlives_send` | C_copy_cleared_sent | - | - |
| `M_copy_cleared_on_retry` | C_copy_kept | - | - |
| `M_copy_outlives_ack` | C_copy_cleared_acked | - | - |
| `M_copy_outlives_skip` | C_copy_cleared_skipped | - | - |
| `M_events_readable` | C_tables_closed | - | - |
| `M_events_writable` | C_tables_closed | - | - |
| `M_notices_truncate` | C_tables_closed | - | - |
| `M_notices_not_required` | C_needs_the_notices_applied | - | - |
| `M_rb_sees_one_value` | C_rb_refuses_later_rows | - | - |
| `M_rb_after_use` | C_rb_refuses_used | C_rb_refuses_later_rows | without the refusal the log row of a later kind does not stop the rollback either |
| `M_members_first` | C_admins_first, C_order_sweep | - | - |
| `M_no_admins_first` | C_order_sweep | C_admins_first | within one press the random id decides who comes first |
| `M_admins_across_brokerages` | C_order_sweep | - | - |
| `M_oldest_first` | C_order_sweep | - | - |
| `M_answer_not_in_turn` | C_order_sweep | C_admins_first | within one press the random id decides who comes first |
| `M_order_by_random_id` | C_order_sweep | C_admins_first | the random id decides who comes first |

### Locks and tables written

Everything in the calls is rolled back.

For the before-note, in plain words:

- **`mcp_call_log` is fully locked while a unit runs** (ACCESS EXCLUSIVE, for the CHECK), until the unit is undone. Every AI app call on that database writes there, so **every AI app call waits for
  the unit**; so does anything that reads the log.
- **Writes to `organizations` wait too** (SHARE ROW EXCLUSIVE, for a foreign key): creating or changing a brokerage. Reading goes on.
- Between two units of a file both are free for a moment. A unit took about 0.06 s (a mutation) to 0.13 s (the clean unit) on the local database; the hosted one is not measured. **h7 is the long
  one: two units of about 5.3 and 7.9 s**, because they sleep on purpose. L1 took 0.5 s, of it only the part after its fixture under the locks.
- **Held to the end of the whole call:** the one `mcp_settings` row (changing the AI apps settings waits; reading does not), the `mcp_rate_counters` row of app registrations (another registration
  waits), and the invented rows in the account and member tables, which nobody else sees.
- The committed apply takes the two table locks once, `mcp_call_log` last.
- Written by the calls: `auth.users`, `users`, `organizations`, `organization_plans`, `organization_members`, `mcp_settings`, `mcp_rate_counters`, `impersonation_sessions`,
  `mcp_authorization_requests`, `mcp_connections`, `mcp_authorization_codes`, `mcp_tokens`, and the two new tables.
- Through product functions: `mcp_oauth_clients`, `mcp_call_log`, `member_addons`, `cloud_autosave_settings`, `ai_app_connect_notices`, `org_ai_connection_settings` and its history.

## Two sessions

A call that rolls back cannot show what two sessions do to each other: a build that takes the locks in the wrong order is green in every call above. These files show it.
They need a committed fixture: two invented admins in one invented brokerage, three connections in use (one of them the second admin's), two unfinished ones and three open requests.

**The order of the action:** the counter, the brokerage's row, requests, codes, tokens, connections. An approval holds the request, then makes the connection. An exchange holds the code, then the connection. A
refresh holds the token, then needs the connection for the new tokens. **Two of them also go back:** an exchange that replaces a connection deletes the old one with its used
code, and a refresh deletes expired tokens. So the action locks the unused code and the live refresh token first. In plain key order both pairs ended in a
deadlock on the local database (40P01, seen for both); the fixture's keys are chosen so that a plain order meets the wrong row first.
The personal disconnect takes connections before requests, the opposite: there a deadlock is possible, and the action tries again.

**The brokerage's row** is locked `FOR KEY SHARE`. Removing an active admin holds that row first (the last-admin guard, `FOR UPDATE`), and will then end that person's
connections (BACKLOG-4306). Without this lock the action would hold connections and then need the row for its event: a deadlock, seen in the pair that is wrong on purpose.

| What else runs | What it locks, in order | Against the action |
|---|---|---|
| approve | request, then the connection | the action waits at the request |
| exchange | code, connection, tokens; then an older connection with its used code | the action waits at the unused code |
| refresh | token, connection; then expired tokens | the action waits at the live refresh token |
| personal disconnect | connections, then requests | a deadlock is possible; the action tries again |
| a tool call | its connection, for the time of use | the action waits at the connection |
| the same action again | the counter | the second waits at the counter |
| an admin is removed | membership, the brokerage's row `FOR UPDATE`, then that person's rows | the action waits at the brokerage's row and holds only the counter |
| a member who is not an active admin is removed (BACKLOG-4306) | membership, the brokerage's row `FOR KEY SHARE`, then that person's rows in the action's order | both hold the brokerage's row; they meet at the same first row, and one waits |

None of the first six locks the brokerage's row. An ordinary change of a brokerage (`FOR NO KEY UPDATE`) does not make the action wait: tried on the local database; by PostgreSQL's
table of row locks the action does not make such a change wait either. A `FOR UPDATE` on that row or a delete of the brokerage does; after three tries of 2 s the action says `busy`. The table-level lock under *Locks and tables written* comes from
creating the foreign key in the migration and is the same as before.

**Limited form, a gate before the committed apply.** The new function exists only inside session B's own transaction, which runs the migration and is rolled back. Its limit, in
plain words: session A does not call the real functions. It runs their locking statements, cut out of the migrations word for word, stops after the first lock until B waits for
it, and goes on. It writes no log row, because B holds the log's table. For "second press" it holds only the counter row. For "admin removed" it deletes the membership as the other admin does in the portal, under row security, then runs the locking
statements that BACKLOG-4306 will add, cut out of the action's own. So this form shows the ORDER of the locks, not the
functions as a whole.
**Full form, after the committed apply and before any production card.** The real functions on both sides; A holds its locks until B waits, then rolls back.

B runs without its second try in every pair but the personal disconnect and the second press, so that a wrong order cannot hide behind it. The last three pairs of the limited form are
wrong on purpose and must be seen: connections before tokens (a deadlock), connections before requests (a connection approved at that moment stays alive), no lock on the brokerage's row (a deadlock).
The limited form has two sittings, because one would have more than 20 sends. Each has its own setup and teardown, in different hours. Both must be green before the apply.

### Send list, limited form, first sitting: 16 sends

Session A and session B are two connections. One call per file. **B starts 2 s after A:** A looks for a waiting session for 8 s, and a slow first call of A must not let B in first
(the comments in the files say 1 s; nothing reads it). A waits for its own answer, and for B's, before its next file.

| Step | Session | File | Must answer |
|---|---|---|---|
| 1 | A | `race-4305-state-read.sql` | `clean` true, `race_accounts` [], `action_there` false. Keep `counts` and `outside_connections`. Anything else: stop here |
| 2 | A, minute 0 to 10 | `race-4305-0-setup-COMMITS.sql` | HTTP 200, `race: setup done` |
| 3 | A | `race-4305-1a-approve-COMMITS.sql` | HTTP 200, `t` ok, `someone_waited` true |
| 4 | B, 2 s after the line above was sent | `race-4305-b-press-no-second-try.sql` | `t` ok, `answer` ok with `disconnected` 3 and `people` 2, `left` 0 |
| 5 | A | `race-4305-2a-exchange.sql` | HTTP 400, `t` ok, `someone_waited` true |
| 6 | B, 2 s after the line above was sent | `race-4305-b-press-no-second-try.sql` | `t` ok, `answer` ok with `disconnected` 3 and `people` 2, `left` 0 |
| 7 | A | `race-4305-3a-refresh.sql` | HTTP 400, `t` ok, `someone_waited` true |
| 8 | B, 2 s after the line above was sent | `race-4305-b-press-no-second-try.sql` | `t` ok, `answer` ok with `disconnected` 3 and `people` 2, `left` 0 |
| 9 | A | `race-4305-4a-tool-call.sql` | HTTP 400, `t` ok, `someone_waited` true |
| 10 | B, 2 s after the line above was sent | `race-4305-b-press-no-second-try.sql` | `t` ok, `answer` ok with `disconnected` 3 and `people` 2, `left` 0 |
| 11 | A | `race-4305-5a-personal-disconnect.sql` | HTTP 400, `t` ok, `someone_waited` true (or `t` 40P01: the personal disconnect may be the one that is stopped) |
| 12 | B, 2 s after the line above was sent | `race-4305-b-press.sql` | `t` ok, `answer` ok with `disconnected` 3 and `people` 2, `left` 0 |
| 13 | A | `race-4305-6a-second-press.sql` | HTTP 400, `t` ok, `someone_waited` true |
| 14 | B, 2 s after the line above was sent | `race-4305-b-press.sql` | `t` ok, `answer` ok with `disconnected` 3 and `people` 2, `left` 0 |
| 15 | A, always, before minute 18 | `race-4305-9-teardown-COMMITS.sql` | HTTP 200, `race: teardown done`, the `counts` and `outside_connections` of line 1 |
| 16 | A | `race-4305-state-read.sql` | as line 1, the same numbers |

### Before the second limited sitting, and again before the full form

The pair "admin removed" rests on a policy, two grants and triggers this kit does not create. `facts-4305-admin-removed.sql` reads them in one row, from the catalogs only. It must
answer `ok` true and `red` []; anything else is a stop. It is not counted in the sends of a sitting.

- **(a)** the policy `organization_members_all_public`: for ALL, role `authenticated` only, for brokerage admins or the service role; and no restrictive policy on the table.
- **(b)** `authenticated` has SELECT and DELETE on `organization_members`, and row security is on.
- **(c)** `_guard_last_admin_del` (before delete) and `_guard_last_admin_upd` (before update) are enabled, and the guard's body is, by md5, the text of 20261021040000: it locks the
  brokerage's row `FOR UPDATE` and tests the roles.
- **(d)** the other two triggers that fire on that delete are there and enabled: `org_billing_contact_member_delete_guard` and `org_member_change_log`. What they do is undone with the file.

`delete_triggers` and `policies` list every name it found. Expected delete triggers: `_guard_last_admin_del`, `org_billing_contact_member_delete_guard`, `org_member_change_log`. Another
name there is a new fact: report it before sending.

### Send list, limited form, second sitting, another hour: 14 sends

| Step | Session | File | Must answer |
|---|---|---|---|
| 1 | A | `race-4305-state-read.sql` | `clean` true, `race_accounts` [], `action_there` false. Keep `counts` and `outside_connections`. Anything else: stop here |
| 2 | A, minute 0 to 10 | `race-4305-0-setup-COMMITS.sql` | HTTP 200, `race: setup done` |
| 3 | A | `race-4305-7a-admin-removed.sql` | HTTP 400, `t` ok, `someone_waited` true |
| 4 | B, 2 s after the line above was sent | `race-4305-b-press-no-second-try.sql` | `t` ok, `answer` ok with `disconnected` 3 and `people` 2, `left` 0 |
| 5 | A | `race-4305-1a-approve-COMMITS.sql` | HTTP 200, `t` ok, `someone_waited` true |
| 6 | B, 2 s after the line above was sent | `race-4305-b-press-no-second-try.sql` | `t` ok, `answer` ok with `disconnected` 3 and `people` 2, `left` 0 |
| 7 | A | `race-4305-3a-refresh.sql` | HTTP 400, `t` ok, `someone_waited` true (or `t` 40P01 here and ok in the next) |
| 8 | B, 2 s after the line above was sent | `race-4305-b-WRONG-connections-before-tokens.sql` | **`t` 40P01** (or in the line above): the pair can see a wrong order |
| 9 | A | `race-4305-1a-approve-COMMITS.sql` | HTTP 200, `t` ok, `someone_waited` true |
| 10 | B, 2 s after the line above was sent | `race-4305-b-WRONG-connections-before-requests.sql` | `t` ok and **`left` 1**: the pair can see a wrong order |
| 11 | A | `race-4305-7a-admin-removed.sql` | HTTP 400, `t` ok, `someone_waited` true (or `t` 40P01 here and ok in the next) |
| 12 | B, 2 s after the line above was sent | `race-4305-b-WRONG-no-brokerage-lock.sql` | **`t` 40P01** (or in the line above): the pair can see that the lock is missing |
| 13 | A, always, before minute 18 | `race-4305-9-teardown-COMMITS.sql` | HTTP 200, `race: teardown done`, the `counts` and `outside_connections` of line 1 |
| 14 | A | `race-4305-state-read.sql` | as line 1, the same numbers |

### Send list, full form: 18 sends

| Step | Session | File | Must answer |
|---|---|---|---|
| 1 | A | `race-4305-state-read.sql` | `clean` true, `race_accounts` [], `action_there` true. Keep `counts` and `outside_connections`. Anything else: stop here |
| 2 | A, minute 0 to 10 | `race-4305-0-setup-COMMITS.sql` | HTTP 200, `race: setup done` |
| 3 | A | `race-4305-full-1a-approve.sql` | HTTP 400, `t` ok, `someone_waited` true |
| 4 | B, 2 s after the line above was sent | `race-4305-full-b-press.sql` | `t` ok, `answer` ok with `disconnected` 3 and `people` 2, `left` 0 |
| 5 | A | `race-4305-full-2a-exchange.sql` | HTTP 400, `t` ok, `someone_waited` true |
| 6 | B, 2 s after the line above was sent | `race-4305-full-b-press.sql` | `t` ok, `answer` ok with `disconnected` 3 and `people` 2, `left` 0 |
| 7 | A | `race-4305-full-3a-refresh.sql` | HTTP 400, `t` ok, `someone_waited` true |
| 8 | B, 2 s after the line above was sent | `race-4305-full-b-press.sql` | `t` ok, `answer` ok with `disconnected` 3 and `people` 2, `left` 0 |
| 9 | A | `race-4305-full-4a-tool-call.sql` | HTTP 400, `t` ok, `someone_waited` true |
| 10 | B, 2 s after the line above was sent | `race-4305-full-b-press.sql` | `t` ok, `answer` ok with `disconnected` 3 and `people` 2, `left` 0 |
| 11 | A | `race-4305-full-5a-personal-disconnect.sql` | HTTP 400, `t` ok, `someone_waited` true |
| 12 | B, 2 s after the line above was sent | `race-4305-full-b-press.sql` | `t` ok, `answer` ok with `disconnected` 3 and `people` 2, `left` 0 |
| 13 | A | `race-4305-full-6a-second-press.sql` | HTTP 400, `t` ok, `someone_waited` true |
| 14 | B, 2 s after the line above was sent | `race-4305-full-b-press.sql` | `t` ok, `answer` ok with `disconnected` 3 and `people` 2, `left` 0 |
| 15 | A | `race-4305-full-7a-admin-removed.sql` | HTTP 400, `t` ok, `someone_waited` true |
| 16 | B, 2 s after the line above was sent | `race-4305-full-b-press.sql` | `t` ok, `answer` ok with `disconnected` 3 and `people` 2, `left` 0 |
| 17 | A, always, before minute 18 | `race-4305-9-teardown-COMMITS.sql` | HTTP 200, `race: teardown done`, the `counts` and `outside_connections` of line 1 |
| 18 | A | `race-4305-state-read.sql` | as line 1, the same numbers |

`gen.py race <answers> limited-1` (or `limited-2`, or `full`) reads all answers of a sitting, in this order, in one file, and must exit 0. `someone_waited` false: B came too late;
teardown, state read, and the sitting again in another hour.

### Rules

- Setup only in minutes 0 to 10 and not in the hour of 04 UTC; session files not after minute 16; the teardown before minute 18. The files refuse; the teardown never does for the time.
- The accounts are `race-4305@example.test` and `race-4305b@example.test`. The setup refuses while any `race-%@example.test` account is there, its own included, and names it.
- After any stop once the setup was sent: the teardown, the state read, nothing else. Lost answer of the setup, the teardown or step 1a: the state read, never the same file again.
- Every file that calls the action names the fixture's brokerage by its fixed id and refuses when that id is not the fixture's, or has a member that is not the fixture's.
- `outside_connections` is the number of AI app connections of accounts that are not the fixture's. It is in every answer of A's first and last file and of B, and the judge wants one number.
  It is the whole database's: somebody who connects or disconnects an app during the sitting changes it.
- The teardown counts the fixed ids in every uuid column of `public`, in `auth.users.id` and in every column elsewhere with a foreign key to those tables, before and after; each delete must hit exactly the
  rows the fixture has, with 0, 1 or 2 approvals committed. It refuses otherwise and changes nothing: report what it names, delete nothing by hand.
- The four token columns of the invented accounts are empty text, as the sign-in service writes them.
- Locks: each B file of the limited form holds `mcp_call_log` and blocks writes to `organizations` until it ends (about as long as it waits for A, at most its 25 s). A holds the `mcp_settings` row in the full form.

### Also seen, on the local database only

- The action first, the other call second and waiting: approve answers `request_invalid`, exchange and refresh `invalid_grant`, the personal disconnect ends 0; no connection is left.
- Every tool call that starts after the action has answered is refused.

- A statement cancelled by its time limit while the notices are written: the disconnect stays and the claim queues them. With `WHEN OTHERS` alone the cancel undid everything.

## Apply

1. 20270109100000 is in the ledger, the rolled-back calls and both sittings of the limited two-session form are green.
2. `precheck-20270110100000.sql`: one row, `ok`; note `mcp_call_log_rows`.
3. `probe-4305-apply-limit.sql`: the apply byte for byte, then one read, always rolled back. HTTP 400 with `APPLY-PROBE-ANSWER`, `statement_timeout` 10s, `lock_timeout` 3s and
   `one_transaction` true. Anything else: stop. It holds the locks of the apply, like one unit of the calls above.
4. `apply-20270110100000.sql` as one call. It answers nothing. It waits at most 3 s for a lock, then fails and changes nothing.
   Its first statement is `SET LOCAL statement_timeout = '10s'`. **A statement that hits the 10 s limit (57014) fails the whole apply, which then changes nothing: stop, send nothing
   more, tell the coordinator.** The limit is for each of the 35 statements, so it does not bound the apply as a whole. It ends with the call's transaction.
5. `postcheck-20270110100000.sql`: one row, `ok`. Then `postcheck-20270110100000.sql` (md5 6328b297) and `postcheck-final-4305.sql` (7bfcb4de), both of `../backlog-4263-prod/`.
6. The full two-session form, on the test database, before any production card.

`rollback-20270110100000.sql` removes everything, but only while the action was never used: afterwards the event and log rows are the record of it. To stop the action then:
`REVOKE EXECUTE ON FUNCTION public.disconnect_org_ai_apps(uuid) FROM authenticated;`
