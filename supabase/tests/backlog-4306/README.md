# BACKLOG-4306 kit: a person who is removed from a brokerage, or deactivated in it, loses their AI app connections

`gen.py` writes `supabase/migrations/20270111100000_backlog_4306_member_left_ends_ai_apps.sql` and every `.sql` file here, from `mig4306.py` (the migration's texts), `calls4306.py` (rolled-back
calls, mutations), `side_reds4306.py` (what else a mutation turns red, and why) and `race4306.py` (two sessions). Do not hand-edit them. Helpers and fixture texts of `../backlog-4305` are
imported, not changed.

## What it adds

| Object | |
|---|---|
| trigger `end_ai_apps_of_removed_member` | after a membership with an account is deleted |
| trigger `zz_end_ai_apps_of_deactivated_member` | after a membership with an account becomes suspended or expired; sorts last among the triggers after an update |
| `_ai_member_removed()`, `_ai_member_deactivated()` | their functions; SECURITY DEFINER, run only as these triggers |
| `_mcp_end_connections_of(...)` | ends one person's requests, codes, tokens and connections; the statements of 20270110100000 for one person (`gen.py check` compares the texts) |
| table `ai_member_disconnects_due` | what a deactivation could not end at once |
| `_ai_member_disconnects_next(integer)`, `_ai_member_disconnect_one(...)`, `_ai_member_disconnects_run()` | the job: who is next (reads only), one person, a run |
| cron job `ai-member-disconnects` | every 5 minutes: `SELECT public._ai_member_disconnects_run()` |
| `ai_member_disconnects_overdue()` | returns the number of due rows that are older than one hour |

Nothing of 20270110100000 is changed, and nobody is told of these endings: its notices are for "disconnect everyone" only.

- **What ends:** claimed authorization requests, codes, tokens and connections of the person, unfinished ones too. A connection belongs to the person, so the use for their own deals ends as well.
- **Written:** one `mcp_call_log` row if a connection ended (`removed_from_org`, `deactivated_in_org`); one event (`member_removed`, `member_deactivated`) if an ACTIVE one ended and the brokerage is
  still there. `done_by` is the signed-in admin, or the admin the portal names in its header (Deactivate writes as the service role); empty for a directory. The job writes the one stored on the due row.
- **Removal: all or nothing.** If the connections cannot be ended, the DELETE fails with `ai_apps_busy` and nothing changed.
- **Deactivation: never fails because of this.** In one transaction with the status, the connections end, or a row is due and the job ends them.
- **The due table is append-only for the trigger:** no unique key, no foreign key, no CHECK. Two deactivations write two rows.
- **The cut-off** of a due row is the clock time at which it is written. The job ends only what was approved up to it: an old connection ends also after a reactivation, a new one stays.
- **The job** also ends connections of people who are deactivated and were approved before their `deactivated_at`. The pre-check reports how many (`deactivated_with_an_older_connection`): the number goes
  into the before-note of the apply. A run takes at most 50 people, least recently tried first. A failed person stays due, with the number of tries and the error code.
- **Removing somebody who is already deactivated** also ends a connection they approved afterwards with a Keepr Cloud licence of their own.
- **A person in two brokerages** (refused for new rows) loses all connections when removed from, or deactivated in, one of them.
- **Left out:** personal organizations (joining a brokerage and a reactivation delete that membership) and people whose account is gone.
- **Can they connect again?** Not through the brokerage. With a Keepr Cloud licence of their own they can, for their own deals.

### Stop, start again, roll back

- `stop-20270111100000.sql`: unschedules the job by its name and disables both triggers. Removes nothing; due rows stay. Its header has the lines that start it again.
- `rollback-20270111100000.sql`: unschedules the job, then drops everything. Refuses only while a row is due. Events and log rows stay: 20270110100000 accepts them without this migration.

## Rolled-back calls

Hosted test database only (each file refuses elsewhere), with 20270110100000 applied and nothing at or above 20270111100000. Each is one call that ends in `RAISE EXCEPTION 'CONTROLS-ANSWER <json>'`:
HTTP 400 is expected, HTTP 200 means something was committed: stop. Limits: statement 25 s, transaction 30 s, lock wait 3 s; no unit starts after 20 s.

**Real people are not touched.** Everybody is invented inside the call. Members are removed and deactivated through three helpers that name one membership of a brokerage of this call; the job is run through
one helper that first reads its list and refuses while it holds anybody else. `check` pins those helpers by md5 and refuses any other write to those tables. Every unit counts the connections, tokens,
codes and claimed requests of all other accounts before and after (`C_outside_same`).

1. `gen.py check`, then `gen.py sends`: the md5 of every file, by sitting. **A sitting starts with the pre-check** and has at most 20 sends with it.
2. Send the pre-check. Stop unless it says `ok`.
3. Send one file at a time, append its answer to one file for the whole kit, and judge it before the next: `gen.py judge answers.txt <call>`. Anything but OK is a stop. The last line before OK
   names the next file and says **send** or **STOP**.
4. At the end `gen.py judge answers.txt` must exit 0.

**`C_outside_same` red:** stop. A real refresh, connect or disconnect in between changes the numbers. Report both sets of numbers; the same file is sent again only after a new line to the coordinator and
only when a real event explains them.

**Time rule.** A file must fit in 25 s. The next one is sent only when its units, each as slow as the slowest unit of its kind that has answered, need at most 18000 ms.

| Kind | First guess (ms) |
|---|---|
| clean | 3600 |
| light mutation | 3600 |
| repeated run | 2900 |
| slow unit (sleeps on purpose) | 8900 |

| Sitting | Order | Call | File | Units | Needs, with the first guesses |
|---|---|---|---|---|---|
| 1 | 1 | s0 | `harness-4306-s0-structure.sql` | clean, M_no_removal_trigger | 1 clean x 3600 + 1 light mutation x 3600 = 7200 ms |
| 1 | 2 | c01 | `harness-4306-controls-01.sql` | clean, M_no_deactivation_trigger, M_the_remover, M_the_whole_brokerage, M_active_connections_only | 1 clean x 3600 + 4 light mutation x 3600 = 18000 ms |
| 1 | 3 | c02 | `harness-4306-controls-02.sql` | clean, M_access_tokens_only, M_requests_left, M_personal_not_left_out, M_account_not_asked | 1 clean x 3600 + 4 light mutation x 3600 = 18000 ms |
| 1 | 4 | c03 | `harness-4306-controls-03.sql` | clean, M_account_asked_on_profile, M_personal_deactivation, M_removal_up_to_deactivation, M_brokerage_thought_there | 1 clean x 3600 + 4 light mutation x 3600 = 18000 ms |
| 1 | 5 | c04 | `harness-4306-controls-04.sql` | clean, M_nothing_when_brokerage_gone, M_every_update, M_only_from_active, M_only_suspended | 1 clean x 3600 + 4 light mutation x 3600 = 18000 ms |
| 1 | 6 | c05 | `harness-4306-controls-05.sql` | clean, M_column_list_and_unassigned, M_any_table, M_done_by_session_only, M_event_always | 1 clean x 3600 + 4 light mutation x 3600 = 18000 ms |
| 1 | 7 | c06 | `harness-4306-controls-06.sql` | clean, M_counts_pending, M_kinds_mixed_up, M_event_of_everyone, M_busy_swallowed | 1 clean x 3600 + 4 light mutation x 3600 = 18000 ms |
| 1 | 8 | c07 | `harness-4306-controls-07.sql` | clean, M_one_try, M_deadlock_not_caught, M_any_error_is_busy, M_removal_limit_stays | 1 clean x 3600 + 4 light mutation x 3600 = 18000 ms |
| 1 | 9 | c08 | `harness-4306-controls-08.sql` | clean, M_deactivation_limit_stays, M_no_lock_limit, M_locks_when_nothing, M_deactivation_all_or_nothing | 1 clean x 3600 + 4 light mutation x 3600 = 18000 ms |
| 1 | 10 | c09 | `harness-4306-controls-09.sql` | clean, M_only_busy_is_caught, M_cancel_not_caught, M_not_recorded, M_no_record_raises | 1 clean x 3600 + 4 light mutation x 3600 = 18000 ms |
| 1 | 11 | c10 | `harness-4306-controls-10.sql` | clean, M_unique_key, M_cut_off_at_start, M_no_cut_off, M_drops_active_people | 1 clean x 3600 + 4 light mutation x 3600 = 18000 ms |
| 1 | 12 | c11 | `harness-4306-controls-11.sql` | clean, M_failure_forgets_the_row, M_failure_not_dated, M_row_stays, M_no_backstop | 1 clean x 3600 + 4 light mutation x 3600 = 18000 ms |
| 1 | 13 | c12 | `harness-4306-controls-12.sql` | clean, M_backstop_personal, M_backstop_any_age, M_backstop_twice, M_oldest_first | 1 clean x 3600 + 4 light mutation x 3600 = 18000 ms |
| 1 | 14 | c13 | `harness-4306-controls-13.sql` | clean, M_no_cap, M_another_schedule, M_run_granted, M_helper_granted | 1 clean x 3600 + 4 light mutation x 3600 = 18000 ms |
| 1 | 15 | c14 | `harness-4306-controls-14.sql` | clean, M_table_readable, M_overdue_any_caller, M_overdue_all, M_trigger_invoker | 1 clean x 3600 + 4 light mutation x 3600 = 18000 ms |
| 1 | 16 | c15 | `harness-4306-controls-15.sql` | clean, M_rb_ignores_due, M_rb_leaves_the_job, M_stop_leaves_the_triggers, M_last_place_not_asked | 1 clean x 3600 + 4 light mutation x 3600 = 18000 ms |
| 1 | 17 | c16 | `harness-4306-controls-16.sql` | clean, M_4305_not_required | 1 clean x 3600 + 1 light mutation x 3600 = 7200 ms |
| 1 | 18 | r1 | `harness-4306-repeat-1.sql` | the clean unit 6 times, a new fixture each time | 6 repeated run x 2900 = 17400 ms |
| 1 | 19 | r2 | `harness-4306-repeat-2.sql` | the clean unit 6 times, a new fixture each time | 6 repeated run x 2900 = 17400 ms |
| 2 | 20 | h1 | `harness-4306-slow-1.sql` | slow clean, M_tries_without_clock | 2 slow unit x 8900 = 17800 ms |
| 2 | 21 | h2 | `harness-4306-slow-2.sql` | slow2 clean, M_steps_without_clock | 2 slow unit x 8900 = 17800 ms |
| 2 | 22 | h3 | `harness-4306-slow-3.sql` | slow3 clean, M_run_without_clock | 2 slow unit x 8900 = 17800 ms |
| 2 | 23 | h4 | `harness-4306-slow-4.sql` | slow4 clean, M_removal_steps_without_clock | 2 slow unit x 8900 = 17800 ms |

### What each mutation shows

Caught by: the judge fails when one of these stays green. Also red: consequences, never proof; any other red is reported as a problem. A changed function body also makes `C_rb_runs`,
`C_rb_after_use` and `C_rb_refuses_due` red, because the rollback refuses a body the migration did not write. For every unit the judge compares what was in place (bodies, modes, grants, triggers, the
job, the texts) with exactly what the unit must have.

| Mutation | Caught by | Also red | Why |
|---|---|---|---|
| `M_no_removal_trigger` | C_removed_ended | C_brokerage_delete_ends, C_busy_undoes_removal, C_by_cascade, C_by_service_role, C_code_refused, C_colleagues_kept, C_deadlock_tries_again, C_event_row, C_lock_limits, C_log_event, C_multi_delete, C_no_event_for_nothing, C_open_request_refused, C_other_error_is_not_busy, C_rb_after_use, C_rb_runs, C_refresh_refused, C_removal_tries_again, C_removed_after_deactivation_ends, C_stop_file, C_three_tries | no removal ends, logs or tries anything, so every check that removes somebody is red; the rollback finds no trigger to drop |
| `M_no_deactivation_trigger` | C_deactivated_ended | C_any_error_keeps_deactivation, C_cancel_keeps_deactivation, C_cut_off_is_the_moment, C_directory_names_nobody, C_due_row, C_failed_run_keeps_the_row, C_job_ends, C_job_event_names_admin, C_lock_limits, C_new_connection_after_reactivation_kept, C_nothing_comes_back, C_old_connection_ended_after_reactivation, C_one_try, C_portal_deactivation_names_admin, C_rb_after_use, C_rb_refuses_due, C_rb_runs, C_second_deactivation_appends, C_stop_file, C_unassigned_and_expired | no deactivation ends, logs or records anything, so every check that deactivates somebody or needs a due row is red; the rollback finds no trigger to drop |
| `M_the_remover` | C_removed_ended, C_remover_kept | C_code_refused, C_colleagues_kept, C_deadlock_tries_again, C_event_row, C_log_event, C_no_event_for_nothing, C_open_request_refused, C_refresh_refused, C_removal_tries_again, C_removed_after_deactivation_ends | the admin's connection ends instead of the removed person's, in every removal by the admin: counts, event, log, codes and requests are of the wrong person |
| `M_the_whole_brokerage` | C_colleagues_kept | C_backstop_ends_older_ones, C_backstop_finds_a_lost_record, C_brokerage_delete_ends, C_by_cascade, C_code_refused, C_deactivated_ended, C_deadlock_tries_again, C_directory_names_nobody, C_event_row, C_job_brokerage_gone, C_job_ends, C_job_event_names_admin, C_lock_limits, C_log_event, C_multi_delete, C_new_connection_after_reactivation_kept, C_no_event_for_nothing, C_nothing_comes_back, C_nothing_there_nothing_locked, C_portal_deactivation_names_admin, C_refresh_refused, C_removal_tries_again, C_removed_after_deactivation_ends, C_removed_ended, C_remover_kept, C_unassigned_and_expired | every ending takes the connections of the whole brokerage: too many are gone, counted and logged, and a deactivation finds something to end where there is nothing |
| `M_active_connections_only` | C_removed_ended, C_code_refused | C_backstop_finds_a_lost_record, C_colleagues_kept, C_deactivated_ended, C_deadlock_tries_again, C_job_brokerage_gone, C_job_ends, C_log_event, C_new_connection_after_reactivation_kept, C_no_event_for_nothing, C_nothing_comes_back, C_old_connection_ended_after_reactivation, C_removal_tries_again, C_second_run_does_nothing | the approved and not yet exchanged connection stays each time, so the lists of who still has one are one longer and the log counts one less |
| `M_access_tokens_only` | C_removed_ended, C_refresh_refused | C_any_error_keeps_deactivation, C_backstop_ends_older_ones, C_backstop_failure_becomes_due, C_backstop_finds_a_lost_record, C_brokerage_delete_ends, C_busy_undoes_removal, C_by_cascade, C_by_service_role, C_cancel_keeps_deactivation, C_code_refused, C_colleagues_kept, C_cut_off_is_the_moment, C_deactivated_ended, C_deadlock_tries_again, C_directory_names_nobody, C_due_row, C_event_row, C_failed_run_keeps_the_row, C_job_brokerage_gone, C_job_ends, C_job_event_names_admin, C_lock_limits, C_log_event, C_multi_delete, C_new_connection_after_reactivation_kept, C_no_event_for_nothing, C_nothing_comes_back, C_old_connection_ended_after_reactivation, C_one_try, C_other_error_is_not_busy, C_portal_deactivation_names_admin, C_removal_tries_again, C_removed_after_deactivation_ends, C_second_deactivation_appends, C_second_run_does_nothing, C_three_tries, C_unassigned_and_expired | connections stay, nothing is counted, no log and no event is written, and the planted busy event is never reached, so no try is ever undone |
| `M_requests_left` | C_open_request_refused | - | - |
| `M_personal_not_left_out` | C_joining_keeps, C_reactivation_keeps_own | - | - |
| `M_account_not_asked` | C_account_gone_first | - | - |
| `M_account_asked_on_profile` | C_account_gone_first | C_by_cascade | a deleted profile looks like a deleted account |
| `M_personal_deactivation` | C_personal_deactivation_keeps | - | - |
| `M_removal_up_to_deactivation` | C_removed_after_deactivation_ends | - | - |
| `M_brokerage_thought_there` | C_brokerage_delete_ends, C_job_brokerage_gone | - | - |
| `M_nothing_when_brokerage_gone` | C_brokerage_delete_ends, C_job_brokerage_gone | - | - |
| `M_every_update` | C_other_changes_keep, C_last_admin_kept_keeps | C_reactivation_keeps_own, C_second_deactivation_appends | a reactivation counts as a deactivation too, so the own connection ends and one more row is written |
| `M_only_from_active` | C_unassigned_and_expired | - | - |
| `M_only_suspended` | C_unassigned_and_expired | - | - |
| `M_column_list_and_unassigned` | C_other_changes_keep | - | - |
| `M_any_table` | C_only_as_these_triggers | - | - |
| `M_done_by_session_only` | C_portal_deactivation_names_admin, C_due_row | C_any_error_keeps_deactivation, C_cancel_keeps_deactivation, C_failed_run_keeps_the_row, C_job_event_names_admin, C_second_deactivation_appends | the header is not read, so the due rows and the job's event name nobody |
| `M_event_always` | C_no_event_for_nothing | - | - |
| `M_counts_pending` | C_event_row, C_no_event_for_nothing | C_job_event_names_admin, C_portal_deactivation_names_admin | the event of a removal, of a deactivation and of the job counts the unfinished connection |
| `M_kinds_mixed_up` | C_deactivated_ended, C_portal_deactivation_names_admin | C_directory_names_nobody | a directory's deactivation is written as a removal as well |
| `M_event_of_everyone` | C_event_row, C_nobody_told | C_by_cascade, C_by_service_role, C_multi_delete, C_removed_after_deactivation_ends | an event of everyone needs somebody who did it; removals by the service role and of several people fail or read differently |
| `M_busy_swallowed` | C_busy_undoes_removal | - | - |
| `M_one_try` | C_removal_tries_again, C_deadlock_tries_again, C_three_tries | - | - |
| `M_deadlock_not_caught` | C_deadlock_tries_again | - | - |
| `M_any_error_is_busy` | C_other_error_is_not_busy | - | - |
| `M_removal_limit_stays` | C_limit_put_back | - | - |
| `M_deactivation_limit_stays` | C_deactivation_limit_put_back | - | - |
| `M_no_lock_limit` | C_lock_limits | - | - |
| `M_locks_when_nothing` | C_nothing_there_nothing_locked | - | - |
| `M_deactivation_all_or_nothing` | C_busy_keeps_deactivation, C_cancel_keeps_deactivation, C_any_error_keeps_deactivation | C_backstop_finds_a_lost_record, C_cut_off_is_the_moment, C_due_row, C_failed_run_keeps_the_row, C_job_ends, C_job_event_names_admin, C_new_connection_after_reactivation_kept, C_no_record_keeps_deactivation, C_old_connection_ended_after_reactivation, C_second_deactivation_appends | every deactivation with a planted error fails, so nothing is recorded and the job has nothing to do |
| `M_only_busy_is_caught` | C_cancel_keeps_deactivation, C_any_error_keeps_deactivation | - | - |
| `M_cancel_not_caught` | C_cancel_keeps_deactivation | - | - |
| `M_not_recorded` | C_due_row, C_old_connection_ended_after_reactivation | C_any_error_keeps_deactivation, C_cancel_keeps_deactivation, C_cut_off_is_the_moment, C_failed_run_keeps_the_row, C_job_ends, C_job_event_names_admin, C_new_connection_after_reactivation_kept, C_second_deactivation_appends | no due row is ever written: whatever waits for one is red, and the backstop ends the connection instead, naming nobody |
| `M_no_record_raises` | C_no_record_keeps_deactivation | C_backstop_finds_a_lost_record | the deactivation fails, so the backstop has nobody to find |
| `M_unique_key` | C_second_deactivation_appends | C_at_most_50 | the 51 due rows of one person cannot be written |
| `M_cut_off_at_start` | C_cut_off_is_the_moment | C_job_ends | the connection approved within the same transaction stays, so the person still holds one after the job |
| `M_no_cut_off` | C_new_connection_after_reactivation_kept | - | - |
| `M_drops_active_people` | C_old_connection_ended_after_reactivation | C_job_brokerage_gone, C_new_connection_after_reactivation_kept | the due row of an active person is dropped and nothing ends, also where the brokerage is gone |
| `M_failure_forgets_the_row` | C_failed_run_keeps_the_row, C_backstop_failure_becomes_due | C_cut_off_is_the_moment, C_job_ends, C_job_event_names_admin | the row is gone after the first failed run, so the next run ends only what the backstop finds, naming nobody |
| `M_failure_not_dated` | C_failed_run_keeps_the_row | - | - |
| `M_row_stays` | C_job_ends, C_second_run_does_nothing | C_job_account_gone, C_job_brokerage_gone | every finished row stays due, those of a deleted account and brokerage too |
| `M_no_backstop` | C_selector_exact, C_backstop_finds_a_lost_record | C_backstop_ends_older_ones, C_backstop_failure_becomes_due, C_job_brokerage_gone, C_job_ends, C_least_recently_tried_first, C_lock_limits, C_new_connection_after_reactivation_kept, C_personal_deactivation_keeps | the list lacks SU, who was deactivated before: each list, each count and each run of the job is one person short |
| `M_backstop_personal` | C_selector_exact, C_backstop_personal_kept | C_backstop_ends_older_ones, C_backstop_failure_becomes_due, C_backstop_finds_a_lost_record, C_job_brokerage_gone, C_job_ends, C_least_recently_tried_first, C_new_connection_after_reactivation_kept, C_personal_deactivation_keeps | PS is on the list and loses the connection in every run of the job |
| `M_backstop_any_age` | C_selector_exact | C_backstop_failure_becomes_due, C_backstop_finds_a_lost_record, C_least_recently_tried_first, C_personal_deactivation_keeps, C_second_run_does_nothing | SO and RE are on the list: in each list, and in each run |
| `M_backstop_twice` | C_failed_run_keeps_the_row, C_backstop_failure_becomes_due | C_job_event_names_admin | a person with a due row is on the list twice, and the second entry names nobody |
| `M_oldest_first` | C_least_recently_tried_first | - | - |
| `M_no_cap` | C_at_most_50 | - | - |
| `M_another_schedule` | C_every_five_minutes | - | - |
| `M_run_granted` | C_no_api_role | - | - |
| `M_helper_granted` | C_no_api_role | - | - |
| `M_table_readable` | C_no_api_role | - | - |
| `M_overdue_any_caller` | C_overdue_checks_caller | - | - |
| `M_overdue_all` | C_overdue_after_an_hour | - | - |
| `M_trigger_invoker` | C_removed_ended | C_busy_undoes_removal, C_by_service_role, C_code_refused, C_colleagues_kept, C_deadlock_tries_again, C_event_row, C_lock_limits, C_log_event, C_multi_delete, C_no_event_for_nothing, C_open_request_refused, C_other_error_is_not_busy, C_refresh_refused, C_removal_tries_again, C_removed_after_deactivation_ends, C_three_tries | the admin's own role may read neither accounts nor connections: every removal by an admin or the service role fails |
| `M_rb_ignores_due` | C_rb_refuses_due | - | - |
| `M_rb_leaves_the_job` | C_rb_runs | C_rb_after_use | the same rollback after a use |
| `M_stop_leaves_the_triggers` | C_stop_file | - | - |
| `M_last_place_not_asked` | C_needs_the_last_place | - | - |
| `M_tries_without_clock` | C_no_try_after_3s | - | - |
| `M_steps_without_clock` | C_no_step_after_2s | - | - |
| `M_removal_steps_without_clock` | C_no_step_after_5s | - | - |
| `M_run_without_clock` | C_no_new_person_after_5s | - | - |
| `M_4305_not_required` | C_needs_4305 | - | - |

### Locks and tables written

Everything in the calls is rolled back. A unit takes SHARE ROW EXCLUSIVE and, for moments, ACCESS EXCLUSIVE on `organization_members`; units that plant a busy row or read a limit also lock
`org_ai_disconnect_events`, h2 and h4 `mcp_authorization_requests`. Held to the end of the call: the one `mcp_settings` row, one `mcp_rate_counters` row, and the invented rows. The committed apply takes the lock on
`organization_members` once, near its end. The before-notes name these locks.

## Two sessions

They need a committed fixture: three invented admins in one invented brokerage; the first has four connections (two in use), the second one, the third none and does the removing.

**Limited form, before the committed apply.** Session A runs the statements of the other call, cut out of the migrations. Session B runs the migration in its own transaction, sends the real DELETE or UPDATE and is rolled back.
**Full form, after the committed apply.** The real statements and functions on both sides.

Session A and session B are two connections. One call per file. **B starts 2 s after A.** A waits for its own answer, and for B's, before its next file.

### Limited form, first sitting: 20 sends

| Sitting | Step | Session | File |
|---|---|---|---|
| limited-1 | 1 | A | `race-4306-state-read.sql` |
| limited-1 | 2 | A, minute 0 to 10 | `race-4306-0-setup-COMMITS.sql` |
| limited-1 | 3 | A | `race-4306-a-approve-COMMITS.sql` |
| limited-1 | 4 | B, 2 s after the line above was sent | `race-4306-b-remove-one-try.sql` |
| limited-1 | 5 | A | `race-4306-a-exchange.sql` |
| limited-1 | 6 | B, 2 s after the line above was sent | `race-4306-b-remove-one-try.sql` |
| limited-1 | 7 | A | `race-4306-a-refresh.sql` |
| limited-1 | 8 | B, 2 s after the line above was sent | `race-4306-b-remove-one-try.sql` |
| limited-1 | 9 | A | `race-4306-a-tool-call.sql` |
| limited-1 | 10 | B, 2 s after the line above was sent | `race-4306-b-remove-one-try.sql` |
| limited-1 | 11 | A | `race-4306-a-press.sql` |
| limited-1 | 12 | B, 2 s after the line above was sent | `race-4306-b-remove-one-try.sql` |
| limited-1 | 13 | A | `race-4306-a-press.sql` |
| limited-1 | 14 | B, 2 s after the line above was sent | `race-4306-b-remove-agent-one-try.sql` |
| limited-1 | 15 | A | `race-4306-a-personal-disconnect.sql` |
| limited-1 | 16 | B, 2 s after the line above was sent | `race-4306-b-remove.sql` |
| limited-1 | 17 | A | `race-4306-a-refresh.sql` |
| limited-1 | 18 | B, 2 s after the line above was sent | `race-4306-b-deactivate-one-try.sql` |
| limited-1 | 19 | A, always, before minute 18 | `race-4306-9-teardown-COMMITS.sql` |
| limited-1 | 20 | A | `race-4306-state-read.sql` |

### Limited form, second sitting, another hour: 20 sends

| Sitting | Step | Session | File |
|---|---|---|---|
| limited-2 | 1 | A | `race-4306-state-read.sql` |
| limited-2 | 2 | A, minute 0 to 10 | `race-4306-0-setup-COMMITS.sql` |
| limited-2 | 3 | A | `race-4306-a-tool-call-held.sql` |
| limited-2 | 4 | B, 2 s after the line above was sent | `race-4306-b-deactivate.sql` |
| limited-2 | 5 | A | `race-4306-a-approve-COMMITS.sql` |
| limited-2 | 6 | B, 2 s after the line above was sent | `race-4306-b-deactivate-one-try.sql` |
| limited-2 | 7 | A | `race-4306-a-personal-disconnect.sql` |
| limited-2 | 8 | B, 2 s after the line above was sent | `race-4306-b-deactivate.sql` |
| limited-2 | 9 | A | `race-4306-a-press-held.sql` |
| limited-2 | 10 | B, 2 s after the line above was sent | `race-4306-b-deactivate-one-try.sql` |
| limited-2 | 11 | A | `race-4306-a-tool-call-held.sql` |
| limited-2 | 12 | B, 2 s after the line above was sent | `race-4306-b-job.sql` |
| limited-2 | 13 | A | `race-4306-a-refresh.sql` |
| limited-2 | 14 | B, 2 s after the line above was sent | `race-4306-b-WRONG-connections-before-tokens.sql` |
| limited-2 | 15 | A | `race-4306-a-approve-COMMITS.sql` |
| limited-2 | 16 | B, 2 s after the line above was sent | `race-4306-b-WRONG-connections-before-requests.sql` |
| limited-2 | 17 | A | `race-4306-a-tool-call-held.sql` |
| limited-2 | 18 | B, 2 s after the line above was sent | `race-4306-b-WRONG-deactivation-all-or-nothing.sql` |
| limited-2 | 19 | A, always, before minute 18 | `race-4306-9-teardown-COMMITS.sql` |
| limited-2 | 20 | A | `race-4306-state-read.sql` |

### Full form, first sitting: 20 sends

| Sitting | Step | Session | File |
|---|---|---|---|
| full-1 | 1 | A | `race-4306-state-read.sql` |
| full-1 | 2 | A, minute 0 to 10 | `race-4306-0-setup-COMMITS.sql` |
| full-1 | 3 | A | `race-4306-full-a-approve.sql` |
| full-1 | 4 | B, 2 s after the line above was sent | `race-4306-full-b-remove.sql` |
| full-1 | 5 | A | `race-4306-full-a-exchange.sql` |
| full-1 | 6 | B, 2 s after the line above was sent | `race-4306-full-b-remove.sql` |
| full-1 | 7 | A | `race-4306-full-a-refresh.sql` |
| full-1 | 8 | B, 2 s after the line above was sent | `race-4306-full-b-remove.sql` |
| full-1 | 9 | A | `race-4306-full-a-tool-call.sql` |
| full-1 | 10 | B, 2 s after the line above was sent | `race-4306-full-b-remove.sql` |
| full-1 | 11 | A | `race-4306-full-a-personal-disconnect.sql` |
| full-1 | 12 | B, 2 s after the line above was sent | `race-4306-full-b-remove.sql` |
| full-1 | 13 | A | `race-4306-full-a-press.sql` |
| full-1 | 14 | B, 2 s after the line above was sent | `race-4306-full-b-remove.sql` |
| full-1 | 15 | A | `race-4306-full-a-admin-removed.sql` |
| full-1 | 16 | B, 2 s after the line above was sent | `race-4306-full-b-press.sql` |
| full-1 | 17 | A | `race-4306-full-a-admin-removed.sql` |
| full-1 | 18 | B, 2 s after the line above was sent | `race-4306-full-b-remove-second-admin.sql` |
| full-1 | 19 | A, always, before minute 18 | `race-4306-9-teardown-COMMITS.sql` |
| full-1 | 20 | A | `race-4306-state-read.sql` |

### Full form, second sitting, another hour: 19 sends

| Sitting | Step | Session | File |
|---|---|---|---|
| full-2 | 1 | A | `race-4306-state-read.sql` |
| full-2 | 2 | A, minute 0 to 10 | `race-4306-0-setup-COMMITS.sql` |
| full-2 | 3 | A | `race-4306-full-a-tool-call-held.sql` |
| full-2 | 4 | B, 2 s after the line above was sent | `race-4306-full-b-deactivate.sql` |
| full-2 | 5 | A | `race-4306-full-a-tool-call-held.sql` |
| full-2 | 6 | B, 2 s after the line above was sent | `race-4306-full-b-job.sql` |
| full-2 | 7 | A | `race-4306-full-a-admin-removed.sql` |
| full-2 | 8 | B, 2 s after the line above was sent | `race-4306-full-b-job.sql` |
| full-2 | 9 | A | `race-4306-full-a-job.sql` |
| full-2 | 10 | B, 2 s after the line above was sent | `race-4306-full-b-remove.sql` |
| full-2 | 11 | A | `race-4306-full-a-brokerage-deleted.sql` |
| full-2 | 12 | B, 2 s after the line above was sent | `race-4306-full-b-remove-agent.sql` |
| full-2 | 13 | A | `race-4306-full-c-due-row-COMMITS.sql` |
| full-2 | 14 | A | `race-4306-full-a-due-row-held.sql` |
| full-2 | 15 | B, 2 s after the line above was sent | `race-4306-full-b-due-row.sql` |
| full-2 | 16 | A | `race-4306-full-a-due-row-held.sql` |
| full-2 | 17 | B, 2 s after the line above was sent | `race-4306-full-b-WRONG-waits-for-the-due-row.sql` |
| full-2 | 18 | A, always, before minute 18 | `race-4306-9-teardown-COMMITS.sql` |
| full-2 | 19 | A | `race-4306-state-read.sql` |

`gen.py race <answers> <sitting>` reads all answers of a sitting, in this order, in one file, and must exit 0. When it says that B did not wait for A: teardown, state read, and the sitting again in another hour.

### Rules

- Setup only in minutes 0 to 10 and not in the hour of 04 UTC; session files not after minute 16; the teardown before minute 18. The files refuse; the teardown never does for the time.
- The accounts are `race-4306@example.test`, `race-4306b@example.test` and `race-4306c@example.test`. The setup refuses while any `race-%@example.test` account is there, its own included.
- After any stop once the setup was sent: the teardown, the state read, nothing else. Lost answer of the setup, the teardown or an approval: the state read, never the same file again.
- `outside_connections` is the number of AI app connections of accounts that are not the fixture's; the judge wants one number in the whole sitting.
- The teardown counts the fixed ids in every uuid column of `public` and in every column elsewhere with a foreign key to those tables; each delete must hit exactly the fixture's rows. It refuses otherwise: report what
  it names, delete nothing by hand.

## Apply

1. 20270110100000 is in the ledger; the rolled-back calls and both limited sittings are green.
2. `precheck-20270111100000.sql`: one row, `ok`; note `deactivated_with_an_older_connection`.
3. `probe-4306-apply-limit.sql`: the apply byte for byte, then one read, always rolled back. HTTP 400 with `APPLY-PROBE-ANSWER`, `statement_timeout` 10s, `lock_timeout` 3s and `one_transaction` true. Anything else: stop.
4. `apply-20270111100000.sql` as one call. It answers nothing. It waits at most 3 s for a lock, then fails and changes nothing. A statement that hits the 10 s limit (57014) fails the whole apply: stop, tell the coordinator.
   **From its commit the job runs every 5 minutes on that database.**
5. `postcheck-20270111100000.sql`: one row, `ok`; `due_rows` 0.
6. After 5 minutes: the job has run (`cron.job_run_details`), and `deactivated_with_an_older_connection` is 0 in the post-check's report.
7. Both full sittings, on the test database.

Kits that change memberships and AI app connections in one file (`backlog-4305`, `backlog-4263-sync2-n`, `backlog-4271-m1`, `backlog-4271-s3a`) are not to be sent after this version without a new look: the triggers fire in them.
