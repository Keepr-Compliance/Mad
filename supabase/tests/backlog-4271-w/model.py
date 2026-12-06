"""BACKLOG-4273 (K5): the database-side controls of the four todo write tools (update_todo, add_todo, remove_todo,
restore_todo), as planned by scratchpad k5/plan.md Revision 2 (the senior review applied). Data only; gen.py reads it
by file location.

No migration belongs to this folder. Every stage runs on the committed state of three migrations: 20261119100000 (the
part provider columns and trigger), 20261203100000 (M1) and 20261203110000 (M2, which replaced _mcp_todo_call). The
stage guard is order-independent: the ledger rows (REQUIRES_LEDGER: a missing one answers not_applicable) and the pinned
function bodies (FIXTURE_PRODUCERS: a differing one fails the fixture before any unit), whatever order they were applied
in.

  PLANNED       every control, mutant and static check of RUN A, with where the plan writes it down
  STAGE_UNITS   the stage of each; the pseudo-stage 'static' for checks gen.py runs offline
  MUTANT_RESULTS  every mutant's expected result and the unit it must turn red; all UNEXECUTED until the dry-run window

RUN B adds: the busy-bound controls C-WB1..3 and the two-session pair WB-P, the lock-order observers C-W5a-o and
C-W5e-o, the purged-item unit (S-W1 plus the database-wide purge), the jest control C-W5b, the CI part and the call-shape
entry (plan Revision 2, R2.8).
"""

# kind: control | mutant | equivalent (a mutant expected to stay green: its unit PASSes when the control still passes
#       under it) | fixture | static
# cost: S | M | L (UNMEASURED estimate classes of the kit)
PLANNED = {
    # fixtures (R2.7: two live connections per user at most, one per provider)
    'FXW1_connections_through_the_real_path': ('fixture', 'plan 2.1, R2.7: KR read (approved with the switch off), KT todos, KX revoked, KF, KG', 'S', ()),
    'FXW2_deals_and_todos_through_producers': ('fixture', 'plan 2.1: deals by cloud_upsert_deal, todos by cloud_todo_push as the desktop', 'S', ()),
    # structure: reads the catalogue only
    'OW4_reader_role_layer': ('control', 'review M1: mcp_reader cannot log in, no API role is a member of it, postgres INHERIT FALSE', 'S', ()),
    'CW4bT_write_set_trigger_pin': ('control', 'review M6.3: the non-internal triggers of every write-set table equal the traced list', 'S', ()),
    # controls-1: who may write
    'CW3_read_scope_all_tools_read_only': ('control', 'plan C-W3', 'M', ()),
    'CW8_switch_off_read_only': ('control', 'plan C-W8', 'M', ()),
    'CW8_matrix': ('control', 'plan C-W8 boundary sweep (switch x scope)', 'M', ()),
    'CW8_mcp_off_disabled': ('control', 'plan C-W8 (MCP off)', 'M', ()),
    'CB_revoked': ('control', 'plan C-W3x', 'S', ()),
    'CB_wrong_secret': ('control', 'plan C-W3x; OW3', 'S', ()),
    'CB_resource_mismatch': ('control', 'plan C-W3x', 'S', ()),
    'CB_expired_token': ('control', 'review M4 (substitute S-W3)', 'S', ()),
    'CB_refresh_token_as_access': ('control', 'review M4', 'S', ()),
    'CB_foreign_item_three_tools': ('control', 'plan C-W3x', 'M', ()),
    'CB_foreign_token_on_own_item': ('control', 'plan C-W3x', 'M', ()),
    'CB_org_member_not_owner': ('control', 'review M3 (user G)', 'M', ()),
    'OW5_core_refuses_other_owner': ('control', 'plan OW5 (as postgres with F\'s claims, R2.D2)', 'S', ()),
    # controls-2: what a write writes
    'CW4_one_history_row_per_part': ('control', 'plan C-W4', 'M', ()),
    'CW4_label_from_provider_not_client': ('control', 'plan C-W4', 'M', ()),
    'CW4_two_apps_two_refs': ('control', 'plan C-W4 (former C-W5c ii)', 'M', ()),
    'CW4_pull_carries_app': ('control', 'plan C-W4 (needs 20261119100000)', 'M', ()),
    'CW4b_no_write_outside_set_update': ('control', 'plan C-W4b, review M6', 'M', ()),
    'CW4b_no_write_outside_set_add': ('control', 'plan C-W4b, review M6', 'M', ()),
    'CW4b_no_write_outside_set_remove': ('control', 'plan C-W4b, review M6', 'M', ()),
    'CW4b_no_write_outside_set_restore': ('control', 'plan C-W4b, review M6', 'M', ()),
    'CW4b_no_write_outside_set_refused': ('control', 'plan C-W4b, review M6', 'M', ()),
    'CWA_partial_refusal_writes_nothing': ('control', 'plan C-WA (ACID A)', 'M', ()),
    # controls-3: replay, removal, the computer, turn-off, entitlement
    'CWR_replay_same_request_id': ('control', 'plan C-WR', 'M', ()),
    'CWR_changed_arguments_new_write': ('control', 'review M9 (pinned as today)', 'M', ()),
    'CWR_replay_uses_day_budget': ('control', 'review M9 (pinned as today)', 'M', ()),
    'CWD_deleted_deal_is_removed': ('control', 'plan C-WD', 'M', ()),
    'CWD_remove_restore_sweep': ('control', 'plan C-WD', 'M', ()),
    'CWD_purged_deal_not_found': ('control', 'review S1 (R2.D5)', 'M', ()),
    'CW5dx_remove_restore_inactive': ('control', 'plan C-W5d-x (Q1)', 'M', ()),
    'CW5e_write_then_turn_off': ('control', 'plan C-W5e-r', 'M', ()),
    'CWE_not_entitled': ('control', 'review S2', 'M', ()),
    # controls-4: bounds and the AI-only refusals
    'CW7_title_edges_add': ('control', 'plan C-W7 (R2.D1)', 'M', ()),
    'CW7_title_edges_update': ('control', 'plan C-W7 (R2.D1)', 'M', ()),
    'CW7_title_multibyte': ('control', 'review S3 (R2.D1)', 'M', ()),
    'CW7_title_empty_and_blank': ('control', 'review S3', 'M', ()),
    'CW7_note_edges': ('control', 'plan C-W7 (R2.D1)', 'M', ()),
    'CW7_day_cap_sweep': ('control', 'plan C-W7', 'M', ()),
    'CW7_day_cap_counts_parts': ('control', 'plan C-W7', 'M', ()),
    'CWL_locked_deal_four_tools': ('control', 'review M3 C-WL', 'M', ()),
    'CWL_lock_state_sweep': ('control', 'review M3 C-WL (substitute S-W4)', 'M', ()),
    'CWU_unconfirmed_deal': ('control', 'review M3 C-WU', 'M', ()),
    'CWN_note_shortened': ('control', 'review M3 C-WN', 'M', ()),
    # controls-5 (DRY-RUN ONLY): the claim side of C-W4b (review M6.4; never in a hosted-bound stage)
    'CW4bC_notice_claim_after_write': ('control', 'review M6.4: after an applied write the global notice claim returns no row the write made or changed', 'M', ()),
    # controls-6 (DRY-RUN ONLY, RUN B): the busy bounds (review §2 C-WB1..3, substitute S-W2), the lock order (C-W5a-o,
    # C-W5e-o with substitute S-W6) and the purged item (review M5, substitute S-W1 + the database-wide daily purge)
    'CWB1_block_lock_timeout_in_force': ('control', 'review §2 C-WB1: every item and head write inside the block runs under lock_timeout 2s; the caller\'s own value is back after the call', 'M', ()),
    'CWB2_block_lock_wait_answers_busy': ('control', 'review §2 C-WB2 (S-W2): a lock error at the item write -> exactly busy for all four tools, nothing written, call log busy', 'M', ()),
    'CWB3_counter_wait_answers_busy': ('control', 'review §2 C-WB3 (S-W2): the day counter upsert runs under 1s; a lock error there -> busy, nothing counted or written', 'M', ()),
    'CW5a_head_taken_before_item_write': ('control', 'plan C-W5a-o: an item row that takes a feed number finds the head already advanced to it', 'M', ()),
    'CW5e_settings_locked_before_connection_row': ('control', 'plan C-W5e-o (S-W6): the caller\'s settings row is locked before _mcp_enter updates the connection row', 'M', ()),
    'CWP_purged_item_not_restorable': ('control', 'review M5, S1 (S-W1 + the daily purge): a purged item answers not_restorable to restore and not_found to update and remove; 29 d 23 h is restored', 'M', ()),
    # mutants (DRY-RUN ONLY); MUTANT_RESULTS names the unit each must turn red
    **{m: ('mutant', f'plan 2.3 / review: {m}', 'M', ()) for m in (
        'W3m_gate_ignores_scope', 'W3m2_call_gate_dropped', 'W8m_writes_on_true', 'W8m2_enter_enabled_dropped',
        'OWm_secret_ignored', 'CORE_owner_item2', 'EXPm2_expiry_dropped_both', 'EXPm_expiry_dropped_enter_only',
        'KINDm2_kind_dropped_both', 'OW5m_core_owner', 'W4m_kind_cloud_user', 'W4m_label_client_name',
        'W4m_ref_first_connection', 'W5am_ai_base_null', 'W4m_part_app_null', 'W4bm_notice_insert', 'W4bm2_history_trigger_notice',
        'ATm_partial_kept', 'RPm_op_id_random', 'CWDm_ai_on_removed', 'W5dxm_inactive_skips_removed', 'CWEm_entitled_dropped',
        'W7m_add_title_cap', 'W7m_upd_title_cap', 'W7m_add_title_bytes', 'W7m_core_title_300', 'W7m_core_note_4000',
        'W7m_day_bump_removed', 'W7m_day_counts_calls', 'CWLm_lock_ai_dropped', 'CWLm_add_lock_dropped', 'CWLm_submission_order',
        'CWUm_confirmed_op_dropped', 'CWUm_confirmed_create_dropped', 'CWNm_note_shortened_dropped', 'OW4m_reader_granted_to_anon',
        'WBm_block_timeout_dropped', 'WBm_block_restore_dropped', 'WBm_busy_handler_dropped', 'WBm_counter_handler_dropped',
        'WBm_counter_timeout_dropped', 'W5am2_head_bypassed', 'W5em_settings_first_dropped', 'CWPm_purged_dropped',
        # fix-up round (build review B1): new mutants, and units repeating an existing mutant's install (mutants.SAME_INSTALL)
        'CBm_resource_dropped_both', 'W4bm_refused_notice', 'RPm_args_dropped', 'CW5em_turnoff_disconnect_dropped', 'W7m_core_title_empty',
        'CORE_owner_item2_on_KF', 'CORE_owner_item2_on_KG', 'W8m_writes_on_true_matrix', 'W4bm_notice_insert_add',
        'W4bm_notice_insert_remove', 'W4bm_notice_insert_restore', 'W4bm2_history_trigger_notice_pin')},
    # expected to stay green (each unit PASSes when its control still passes under it); run, then recorded
    'CORE_owner_item_single': ('equivalent', 'Q-2: the item owner conjunct alone is implied by the deal owner check', 'M', ()),
    'EXPm_expiry_dropped_call_only': ('equivalent', 'review M4: layered (_mcp_enter still refuses)', 'M', ()),
    'WBm_core_head_timeout_dropped': ('equivalent', 'review §2: layered (M2 :827 still bounds the head wait)', 'M', ()),
    'W5am_seq_lock_dropped': ('equivalent', 'review M8: not separable by C-W5a-o (classification run)', 'M', ()),
    # static: gen.py check (no database)
    'OW2_anon_markers_above_the_five_functions': ('static', 'plan OW2', 'S', ()),
    'PIN1_guard_pins_equal_derivation': ('static', 'R2.4: the guard\'s pinned bodies equal the last bodies of the migrations', 'S', ()),
    'MUT1_every_mutant_applies_once': ('static', 'plan 2.3: each anchor matches exactly once in its last body', 'S', ()),
    'AL1_no_table_alias_is_a_variable': ('static', 'RUN A issue 4: no table alias equals a PL/pgSQL variable in scope (a run-time ambiguity)', 'S', ()),
    'MUT2_every_control_has_a_mutant_or_pin': ('static', 'build review B1: every control unit is named by a built mutant unit, or recorded in PINNED_NO_MUTANT with a reason (at most 5)', 'S', ()),
}

# The negative control the kit adds to every mutants stage: nothing installed; every object a mutant touches as committed.
NEG = 'N0_noop'

STAGES = ['fixtures', 'structure', 'controls-1', 'controls-2', 'controls-3', 'controls-4', 'controls-5', 'controls-6', 'mutants-1', 'mutants-2', 'mutants-3', 'mutants-4', 'mutants-5']

STAGE_UNITS = {
    'fixtures': ['FXW1_connections_through_the_real_path', 'FXW2_deals_and_todos_through_producers'],
    'structure': ['OW4_reader_role_layer', 'CW4bT_write_set_trigger_pin'],
    'controls-1': ['CW3_read_scope_all_tools_read_only', 'CW8_switch_off_read_only', 'CW8_matrix', 'CW8_mcp_off_disabled',
                   'CB_revoked', 'CB_wrong_secret', 'CB_resource_mismatch', 'CB_expired_token', 'CB_refresh_token_as_access',
                   'CB_foreign_item_three_tools', 'CB_foreign_token_on_own_item', 'CB_org_member_not_owner',
                   'OW5_core_refuses_other_owner'],
    'controls-2': ['CW4_one_history_row_per_part', 'CW4_label_from_provider_not_client', 'CW4_two_apps_two_refs',
                   'CW4_pull_carries_app', 'CW4b_no_write_outside_set_update', 'CW4b_no_write_outside_set_add',
                   'CW4b_no_write_outside_set_remove', 'CW4b_no_write_outside_set_restore', 'CW4b_no_write_outside_set_refused',
                   'CWA_partial_refusal_writes_nothing'],
    'controls-3': ['CWR_replay_same_request_id', 'CWR_changed_arguments_new_write', 'CWR_replay_uses_day_budget',
                   'CWD_deleted_deal_is_removed', 'CWD_remove_restore_sweep', 'CWD_purged_deal_not_found',
                   'CW5dx_remove_restore_inactive', 'CW5e_write_then_turn_off', 'CWE_not_entitled'],
    'controls-4': ['CW7_title_edges_add', 'CW7_title_edges_update', 'CW7_title_multibyte', 'CW7_title_empty_and_blank',
                   'CW7_note_edges', 'CW7_day_cap_sweep', 'CW7_day_cap_counts_parts', 'CWL_locked_deal_four_tools',
                   'CWL_lock_state_sweep', 'CWU_unconfirmed_deal', 'CWN_note_shortened'],
    'controls-5': ['CW4bC_notice_claim_after_write'],
    'controls-6': ['CWB1_block_lock_timeout_in_force', 'CWB2_block_lock_wait_answers_busy', 'CWB3_counter_wait_answers_busy',
                   'CW5a_head_taken_before_item_write', 'CW5e_settings_locked_before_connection_row', 'CWP_purged_item_not_restorable'],
    'mutants-1': ['W3m_gate_ignores_scope', 'W3m2_call_gate_dropped', 'W8m_writes_on_true', 'W8m2_enter_enabled_dropped',
                  'OWm_secret_ignored', 'CORE_owner_item_single', 'CORE_owner_item2', 'EXPm2_expiry_dropped_both',
                  'EXPm_expiry_dropped_call_only', 'EXPm_expiry_dropped_enter_only', 'KINDm2_kind_dropped_both', 'OW5m_core_owner',
                  'CORE_owner_item2_on_KF', 'CORE_owner_item2_on_KG', 'CBm_resource_dropped_both'],
    'mutants-2': ['W4m_kind_cloud_user', 'W4m_label_client_name', 'W4m_ref_first_connection', 'W5am_ai_base_null',
                  'W4m_part_app_null', 'W4bm_notice_insert', 'W4bm2_history_trigger_notice', 'ATm_partial_kept',
                  'RPm_op_id_random', 'W4bm_notice_insert_add', 'W4bm_notice_insert_remove', 'W4bm_notice_insert_restore',
                  'W4bm_refused_notice', 'W4bm2_history_trigger_notice_pin'],
    'mutants-3': ['CWDm_ai_on_removed', 'W5dxm_inactive_skips_removed', 'CWEm_entitled_dropped', 'W7m_add_title_cap',
                  'W7m_upd_title_cap', 'W7m_add_title_bytes', 'W7m_core_title_300', 'W7m_core_note_4000',
                  'W7m_day_bump_removed', 'W7m_day_counts_calls', 'RPm_args_dropped', 'CW5em_turnoff_disconnect_dropped',
                  'W7m_core_title_empty'],
    'mutants-4': ['CWLm_lock_ai_dropped', 'CWLm_add_lock_dropped', 'CWLm_submission_order', 'CWUm_confirmed_op_dropped',
                  'CWUm_confirmed_create_dropped', 'CWNm_note_shortened_dropped', 'OW4m_reader_granted_to_anon',
                  'W8m_writes_on_true_matrix'],
    'mutants-5': ['WBm_block_timeout_dropped', 'WBm_block_restore_dropped', 'WBm_core_head_timeout_dropped', 'WBm_busy_handler_dropped',
                  'WBm_counter_handler_dropped', 'WBm_counter_timeout_dropped', 'W5am2_head_bypassed', 'W5am_seq_lock_dropped',
                  'W5em_settings_first_dropped', 'CWPm_purged_dropped'],
    'static': ['OW2_anon_markers_above_the_five_functions', 'PIN1_guard_pins_equal_derivation', 'MUT1_every_mutant_applies_once',
               'AL1_no_table_alias_is_a_variable', 'MUT2_every_control_has_a_mutant_or_pin'],
}

# DRY-RUN DATABASE ONLY by ruling (ruling D f): every mutants stage.
DRY_RUN_ONLY_BY_RULING = {'controls-5', 'controls-6', *{f'mutants-{i}' for i in range(1, 6)}}
DRY_RUN_REASONS = {'controls-5': 'it calls the global notice claim ai_app_notice_claim (review M6.4: never on the hosted test database)',
                   'controls-6': ('its units create observer triggers on cloud_deal_checklist_items, cloud_todo_feed_head, mcp_rate_counters and '
                                  'mcp_connections (substitute S-W2 raises lock errors), and CWP_purged_item_not_restorable calls the daily purge '
                                  '_cloud_todo_purge(), which purges EVERY user\'s eligible rows inside the rolled-back call (review M5): never hosted'),
                   **{f'mutants-{i}': 'every mutants stage (ruling D); it re-creates function bodies, and mutants-2 creates a trigger' for i in range(1, 5)},
                   'mutants-5': 'every mutants stage (ruling D); it re-creates function bodies, creates controls-6\'s observer triggers and calls the daily purge (every user\'s rows)'}

# C2: every unit that calls a write tool (or mcp_write_access, which catches nothing, is not listed). The list of
# functions that catch 57014 is derived by the kit; a unit calling one undeclared is red.
_T = ['mcp_update_todo', 'mcp_add_todo', 'mcp_remove_todo', 'mcp_restore_todo']
CALLS_TRAPPING = {
    'CW3_read_scope_all_tools_read_only': _T,
    'CW8_switch_off_read_only': ['mcp_update_todo'],
    'CW8_matrix': ['mcp_update_todo'],
    'CW8_mcp_off_disabled': ['mcp_update_todo'],
    'CB_revoked': ['mcp_update_todo'],
    'CB_wrong_secret': ['mcp_update_todo'],
    'CB_resource_mismatch': ['mcp_update_todo'],
    'CB_expired_token': ['mcp_update_todo'],
    'CB_refresh_token_as_access': ['mcp_update_todo'],
    'CB_foreign_item_three_tools': _T,
    'CB_foreign_token_on_own_item': _T,
    'CB_org_member_not_owner': _T,
    'CW4_one_history_row_per_part': ['mcp_update_todo'],
    'CW4_label_from_provider_not_client': ['mcp_add_todo'],
    'CW4_two_apps_two_refs': ['mcp_update_todo'],
    'CW4_pull_carries_app': ['mcp_update_todo'],
    'CW4b_no_write_outside_set_update': ['mcp_update_todo'],
    'CW4b_no_write_outside_set_add': ['mcp_add_todo'],
    'CW4b_no_write_outside_set_remove': ['mcp_remove_todo'],
    'CW4b_no_write_outside_set_restore': ['mcp_restore_todo'],
    'CW4b_no_write_outside_set_refused': ['mcp_update_todo'],
    'CWA_partial_refusal_writes_nothing': ['mcp_update_todo'],
    'CWR_replay_same_request_id': ['mcp_update_todo', 'mcp_add_todo'],
    'CWR_changed_arguments_new_write': ['mcp_update_todo'],
    'CWR_replay_uses_day_budget': ['mcp_update_todo'],
    'CWD_deleted_deal_is_removed': _T,
    'CWD_remove_restore_sweep': ['mcp_remove_todo', 'mcp_restore_todo'],
    'CWD_purged_deal_not_found': _T,
    'CW5dx_remove_restore_inactive': ['mcp_remove_todo', 'mcp_restore_todo'],
    'CW5e_write_then_turn_off': ['mcp_update_todo'],
    'CWE_not_entitled': _T,
    'CW7_title_edges_add': ['mcp_add_todo'],
    'CW7_title_edges_update': ['mcp_update_todo'],
    'CW7_title_multibyte': ['mcp_add_todo'],
    'CW7_title_empty_and_blank': ['mcp_add_todo', 'mcp_update_todo'],
    'CW7_note_edges': ['mcp_update_todo'],
    'CW7_day_cap_sweep': ['mcp_update_todo'],
    'CW7_day_cap_counts_parts': ['mcp_update_todo'],
    'CWL_locked_deal_four_tools': _T,
    'CWL_lock_state_sweep': ['mcp_update_todo'],
    'CWU_unconfirmed_deal': _T,
    'CWN_note_shortened': ['mcp_update_todo'],
    'CWB1_block_lock_timeout_in_force': ['mcp_update_todo'],
    'CWB2_block_lock_wait_answers_busy': _T,
    'CWB3_counter_wait_answers_busy': _T,
    'CW5a_head_taken_before_item_write': ['mcp_update_todo'],
    'CW5e_settings_locked_before_connection_row': ['mcp_update_todo'],
    'CWP_purged_item_not_restorable': ['mcp_remove_todo', 'mcp_restore_todo', 'mcp_update_todo'],
}

# The one database-wide unit (review M6.4, DRY-RUN ONLY): it first counts other owners' notices the claim could act on and
# calls the claim only when that count is 0. The count and its pin are m2's (backlog-4271-m2/model.py, CN2), unchanged: the
# selection of 20261118180000:187-212, the body M2 deploys (md5 below = the last body, derived).
DBWIDE_CALLS = {'CW4bC_notice_claim_after_write': 'ai_app_notice_claim'}
DBWIDE_COUNT_SQL = {
    'ai_app_notice_claim': (
        "(SELECT count(*) FROM public.ai_app_connect_notices nt WHERE nt.user_id <> ALL (fx_owners)"
        " AND ((nt.status = 'due' AND (nt.lease_until IS NULL OR nt.lease_until <= now()))"
        " OR (nt.status IN ('sent', 'queued', 'failed', 'skipped') AND nt.connected_at < now() - interval '30 days')))"),
}
DBWIDE_SOURCE_MD5 = {'ai_app_notice_claim': '3afa9732c3215251ec292b1cf67b70a2'}

# What each stage may lock (until its final RAISE), in words, for the README and the file header. UNMEASURED.
LOCKS = {
    'reads': 'ACCESS SHARE on the relations it reads (the guard\'s, the catalogue, the ledger)',
    'fixture_rows': 'ROW EXCLUSIVE on the tables it inserts its own fixture rows into, and row locks on those rows only',
    'switch_rows': ('row locks on the single-row settings it sets for this call only (mcp_settings, mcp_write_settings, '
                    'cloud_release_switches), until the call ends: a writer of those rows waits, and so does cloud_blob_erase_scrub, '
                    'which reads cloud_release_switches FOR SHARE (20261123110000); the write tools read mcp_settings and '
                    'mcp_write_settings without a lock'),
    'pg_proc': 'the pg_proc rows of the functions it re-creates (each undone by its unit)',
    'trigger_ddl': 'SHARE ROW EXCLUSIVE on cloud_todo_history while one unit creates a trigger there (undone by the unit; the lock is held to the final RAISE)',
    'dbwide': 'as fixture rows; the global notice claim is called only when its count of other owners\' rows is 0 (it then locks and leases the fixture\'s own due notices only)',
    'role_grant': 'the pg_auth_members row of a GRANT mcp_reader TO anon tried inside one unit (undone by the unit)',
    'observer_ddl': ('SHARE ROW EXCLUSIVE on cloud_deal_checklist_items, cloud_todo_feed_head, mcp_rate_counters and mcp_connections while '
                     'units create observer triggers there (undone by each unit; the locks are held to the final RAISE): every other writer of '
                     'those tables waits for the whole call'),
    'purge': ('the daily purge _cloud_todo_purge() inside one unit: it locks and scrubs EVERY owner\'s eligible rows (removed more than 30 '
              'days ago, old history and ledger rows) and their feed heads, undone by the unit; the row locks are held to the final RAISE'),
}
STAGE_LOCKS = {
    'fixtures': ['reads', 'fixture_rows', 'switch_rows'],
    'structure': ['reads'],
    'controls-1': ['reads', 'fixture_rows', 'switch_rows'],
    'controls-2': ['reads', 'fixture_rows', 'switch_rows'],
    'controls-3': ['reads', 'fixture_rows', 'switch_rows'],
    'controls-4': ['reads', 'fixture_rows', 'switch_rows'],
    'controls-5': ['reads', 'fixture_rows', 'switch_rows', 'dbwide'],
    'mutants-1': ['reads', 'fixture_rows', 'switch_rows', 'pg_proc'],
    'mutants-2': ['reads', 'fixture_rows', 'switch_rows', 'pg_proc', 'trigger_ddl'],
    'mutants-3': ['reads', 'fixture_rows', 'switch_rows', 'pg_proc'],
    'mutants-4': ['reads', 'fixture_rows', 'switch_rows', 'pg_proc', 'role_grant'],
    'controls-6': ['reads', 'fixture_rows', 'switch_rows', 'pg_proc', 'observer_ddl', 'purge'],
    'mutants-5': ['reads', 'fixture_rows', 'switch_rows', 'pg_proc', 'observer_ddl', 'purge'],
}

# Measured dry-run time of each hosted-bound stage: (ms, calls.log line, sent md5). EMPTY: RUN A sends nothing. RUN B's
# dry-run window fills it; `gen.py check --pr` stays red until every hosted-bound stage with real units has an entry.
MEASURED_MS = {}
MEASURED_FIXTURE_MS = {}
UNSPLITTABLE = {}
SENT_DRYRUN = {}
RESEND = {}

# FP0: the objects a stage may re-create (every mutant's function, each undone by its unit) and the tables it writes.
FINGERPRINT_OBJECTS = [
    'function:public._mcp_todo_call(text,bytea,text,text,jsonb)',
    'function:public._mcp_conn_can_write(uuid)',
    'function:public._mcp_writes_on()',
    'function:public._mcp_enter(bytea,text,text)',
    'function:public._cloud_todo_apply(uuid,jsonb,jsonb)',
    'function:public._cloud_todo_apply_op(uuid,jsonb,text,uuid,jsonb,timestamp with time zone)',
    'function:public._cloud_todo_norm(text,text,jsonb,boolean,timestamp with time zone)',
    'function:public._cloud_todo_deal_locked(uuid,uuid)',
    'function:public._cloud_todo_part_app()',
    'function:public._mcp_bump_n(text,interval,integer,integer)',
    'function:public._cloud_todo_take_seq(uuid,integer)',
    'table:public.mcp_connections', 'table:public.mcp_tokens', 'table:public.mcp_call_log', 'table:public.cloud_todo_history',
    'table:public.cloud_deal_checklist_items', 'table:public.cloud_deal_checklists',
]
# FP1: the fixture's rows, by owner column (rows of fx_owners only)
FIXTURE_TABLES = {
    'public.cloud_autosave_settings': 'user_id',
    'public.cloud_deals': 'owner_user_id',
    'public.cloud_deal_checklists': 'owner_user_id',
    'public.cloud_deal_checklist_items': 'owner_user_id',
    'public.cloud_todo_history': 'owner_user_id',
    'public.cloud_todo_ops': 'owner_user_id',
    'public.mcp_connections': 'user_id',
    'public.mcp_call_log': 'user_id',
}
# The guard, part 1: every stage requires the three migrations by their ledger rows.
REQUIRES_LEDGER = {s: ['20261119100000', '20261203100000', '20261203110000'] for s in STAGES}
EXCLUDES_LEDGER = {}

# Rows the FIXTURE writes directly, each because its real producer is not a SQL function the fixture can call. Units
# write the declared substitutes only (README: S-W3, S-W4) and the per-unit switches.
DIRECT_TABLES = {
    'auth.users': 'GoTrue writes it; no SQL producer (written with session_replication_role replica: its user triggers skipped)',
    'public.users': 'written with the account by the app; no SQL producer (replica: triggers skipped)',
    'public.organizations': 'org rows: written by the admin and billing flows, no SQL producer for a fixture (replica: triggers skipped)',
    'public.organization_members': 'membership rows: as organizations (replica: triggers skipped)',
    'public.organization_plans': 'plan rows: the Stripe webhook writes them (replica: triggers skipped)',
    'public.cloud_release_switches': 'the coordinator\'s UPDATE is the only writer (one_computer for this call)',
    'public.mcp_write_settings': 'the coordinator\'s UPDATE is the only writer (writes_enabled for this call)',
    'public.mcp_settings': 'the portal secret and enabled for this call only (the portal holds the real secret)',
    'public.mcp_rate_counters': 'the fixture\'s own per-minute buckets, cleared by the kit helper before each tool call',
}
# The guard, part 2: the pinned bodies (the fixture refuses before any unit unless each is at this md5). The fixture's
# producers, and the write path the controls run against (R2.4). Each pin equals the last body of the migrations up to
# 20261203110000 (the kit checks the derivation: K-F).
FIXTURE_PRODUCERS = {
    # producers the fixture calls
    'public.assign_member_addon(uuid,uuid,text,boolean,timestamp with time zone)': 'bb7adef0e33e289adb26588ab2bacc73',
    'public.set_my_cloud_autosave(uuid,boolean,integer,uuid)': '4af58ae42a0b2bb90deec5793599f704',
    'public.cloud_claim_install(uuid,uuid,boolean)': '93fe1f5c48855e5f70950dcb7b5fca09',
    'public.cloud_upsert_deal(uuid,jsonb)': '49fe9c6b681dadbc5311c30f4d2f472d',
    'public.cloud_delete_deal(uuid,uuid)': '8890663b333c5bfe6ef6d79dd8174cb4',
    'public.cloud_todo_push(uuid,uuid,text,jsonb)': '300de7ee13eeffb029773b1c41a900b7',
    'public.mcp_register_client(text,text,text,text[],bytea)': 'ac3e98941cd2f5ef50a16d6409438fb4',
    'public.mcp_authorize_begin(text,text,text,text,text,text,text,text,bytea,bytea)': '98521f85e9e1d42c38f3f2e4f5fa743b',
    'public.mcp_authorize_view(text,bytea)': '18bd5cc8788ff45288733b57ce9d4d65',
    'public.mcp_authorize_approve(text,bytea,text,bytea)': 'bddeb78139828a444715cc77d4482d78',
    'public.mcp_exchange_code(text,bytea,text,text,text,text,bytea,bytea)': '74eec35a352a096604b882aa24255e05',
    'public.mcp_disconnect(uuid)': '29bf3d968318bf5d74c5c6002816be7a',
    # the write path (M2's _mcp_todo_call; 20261119100000's two; the core; the tools and their helpers)
    'public._mcp_todo_call(text,bytea,text,text,jsonb)': '24dc57e7e421bf61eb49e5a51a14436a',
    'public._cloud_todo_item_json(public.cloud_deal_checklist_items)': 'b931d25ccca30e23f3098b35b8b9e1b3',
    'public._cloud_todo_part_app()': '73b8a7401e2535dd978a0921feada6ff',
    'public._cloud_todo_apply(uuid,jsonb,jsonb)': '015f9e647e988e6c81791d9ee4e6750f',
    'public._cloud_todo_apply_op(uuid,jsonb,text,uuid,jsonb,timestamp with time zone)': '5b0df6658b9681c281bc64fd8fbc7846',
    'public._cloud_todo_take_seq(uuid,integer)': '6e14cd3db1cac8afc87b8f44ca80816e',
    'public._cloud_todo_deal_locked(uuid,uuid)': '3fa102177ec1ec56ae5915bc7d58e675',
    'public._cloud_todo_norm(text,text,jsonb,boolean,timestamp with time zone)': '96433e825f3415515eb6fdaa237625bd',
    'public._mcp_enter(bytea,text,text)': 'f7add9ef223d29ebc1324bcf5ba93cd9',
    'public._mcp_bump_n(text,interval,integer,integer)': 'ee9a6777820f6fc4433ef97660a1b701',
    'public._mcp_writes_on()': '577abf8a7102c05a6bb43196cc254de2',
    'public._mcp_conn_can_write(uuid)': 'b5ca801bf23e9cc20046c36b82efe416',
    'public.mcp_update_todo(text,bytea,text,text,jsonb,text)': '6e1b1653dea3374900d9a1cf8587323b',
    'public.mcp_add_todo(text,bytea,text,text,text,text,text,text)': '95e1d7688be6adbfdf2d15a2d65a46af',
    'public.mcp_remove_todo(text,bytea,text,text,text)': '87ba918ce134bd6b38902b87dbce5643',
    'public.mcp_restore_todo(text,bytea,text,text,text)': 'd2a773ec97e68b82ca267a21bd44cf2c',
    'public.mcp_write_access(text,bytea,text)': '7729e001d5bcfec47fba3abf79897d24',
}
# The base fixture calls no function that catches 57014 (its todos and removals come from the desktop push); controls-5's
# fixture makes one write through the tool.
FIXTURE_CALLS_TRAPPING = {'controls-5': ['mcp_update_todo']}   # the one applied write before the claim (CLAIM_FX)

# CW4bT: the non-internal triggers of every table in the traced write set (R2.7), as the migrations up to 20261203110000
# create and drop them (a scan of every CREATE / DROP TRIGGER in version order; scratchpad k5/build/trg.py). A claim
# until the first dry-run send reads the catalogue.
WRITE_SET_TRIGGERS = {
    'public.mcp_connections': ['mcp_connections_scope_fixed', 'mcp_connections_scope_max_fixed', 'mcp_connections_version_fixed'],
    'public.mcp_call_log': [],
    'public.mcp_rate_counters': [],
    'public.cloud_todo_feed_head': [],
    'public.cloud_deal_checklists': [],
    'public.cloud_deal_checklist_items': ['cloud_deal_checklist_items_part_app'],
    'public.cloud_todo_history': [],
    'public.cloud_todo_ops': [],
}

# Every mutant and equivalence unit: (the unit(s) it must turn red, expected result, status). Status is UNEXECUTED for
# every one: no mutant has run on a database (RUN A sends nothing). The dry-run window replaces each status with
# 'CAUGHT <calls.log line>', 'MISSED ...', 'NOT_INSTALLED ...' or, for an equivalent, 'PASS ...'. `gen.py check --pr`
# prints one line per UNEXECUTED entry and stays red until none is left (review M10).
MUTANT_RESULTS = {
    'W3m_gate_ignores_scope': ('CW3_read_scope_all_tools_read_only', 'red: the read-scope connection writes', 'UNEXECUTED'),
    'W3m2_call_gate_dropped': ('CW3_read_scope_all_tools_read_only', 'red: no read_only answer', 'UNEXECUTED'),
    'W8m_writes_on_true': ('CW8_switch_off_read_only', 'red: the write applies with the switch off', 'UNEXECUTED'),
    'W8m2_enter_enabled_dropped': ('CW8_mcp_off_disabled', 'red: MCP off still writes', 'UNEXECUTED'),
    'OWm_secret_ignored': ('CB_wrong_secret', 'red: a wrong portal secret writes', 'UNEXECUTED'),
    'CORE_owner_item_single': ('CB_foreign_item_three_tools', 'equivalent: the deal owner check (core :756) still answers not_found', 'UNEXECUTED'),
    'CORE_owner_item2': ('CB_foreign_item_three_tools', 'red: the foreign item is answered as found', 'UNEXECUTED'),
    'EXPm2_expiry_dropped_both': ('CB_expired_token', 'red: an expired token writes', 'UNEXECUTED'),
    'EXPm_expiry_dropped_call_only': ('CB_expired_token', 'layered: _mcp_enter still answers not_connected, no call-log row', 'UNEXECUTED'),
    'EXPm_expiry_dropped_enter_only': ('CB_expired_token', 'red by the call-log row /*LOCK:same_user*/ writes (R2.D4)', 'UNEXECUTED'),
    'KINDm2_kind_dropped_both': ('CB_refresh_token_as_access', 'red: the refresh token writes', 'UNEXECUTED'),
    'OW5m_core_owner': ('OW5_core_refuses_other_owner', 'red: no 42501 for another owner', 'UNEXECUTED'),
    'W4m_kind_cloud_user': ('CW4_one_history_row_per_part', 'red: actor_kind cloud_user', 'UNEXECUTED'),
    'W4m_label_client_name': ('CW4_label_from_provider_not_client', 'red: label You', 'UNEXECUTED'),
    'W4m_ref_first_connection': ('CW4_two_apps_two_refs', 'red: one actor_ref for two apps', 'UNEXECUTED'),
    'W5am_ai_base_null': ('CW4_one_history_row_per_part', 'red: a conflict row', 'UNEXECUTED'),
    'W4m_part_app_null': ('CW4_pull_carries_app', 'red: parts.done.app null', 'UNEXECUTED'),
    'W4bm_notice_insert': ('CW4b_no_write_outside_set_update', 'red: ai_app_connect_notices insert (RUN FIRST: settles the counter mechanism and the TOAST mapping)', 'UNEXECUTED'),
    'W4bm2_history_trigger_notice': ('CW4b_no_write_outside_set_update', 'red: a trigger-borne notice insert', 'UNEXECUTED'),
    'ATm_partial_kept': ('CWA_partial_refusal_writes_nothing', 'red: the done part kept', 'UNEXECUTED'),
    'RPm_op_id_random': ('CWR_replay_same_request_id', 'red: the replay writes an unchanged row', 'UNEXECUTED'),
    'CWDm_ai_on_removed': ('CWD_deleted_deal_is_removed', 'red: error instead of is_removed', 'UNEXECUTED'),
    'W5dxm_inactive_skips_removed': ('CW5dx_remove_restore_inactive', 'red: the removed item is restored on the inactive computer', 'UNEXECUTED'),
    'CWEm_entitled_dropped': ('CWE_not_entitled', 'red: the write applies without the add-on', 'UNEXECUTED'),
    'W7m_add_title_cap': ('CW7_title_edges_add', 'red: day +1 at 2,001', 'UNEXECUTED'),
    'W7m_upd_title_cap': ('CW7_title_edges_update', 'red: day +1 at 2,001', 'UNEXECUTED'),
    'W7m_add_title_bytes': ('CW7_title_multibyte', 'red: day +0 for 2,000 two-byte letters', 'UNEXECUTED'),
    'W7m_core_title_300': ('CW7_title_edges_add', 'red: a 301-character title added', 'UNEXECUTED'),
    'W7m_core_note_4000': ('CW7_note_edges', 'red: a 4,001-character note applied', 'UNEXECUTED'),
    'W7m_day_bump_removed': ('CW7_day_cap_sweep', 'red: no rate_limited at 500', 'UNEXECUTED'),
    'W7m_day_counts_calls': ('CW7_day_cap_counts_parts', 'red: a four-part update at 497 applies', 'UNEXECUTED'),
    'CWLm_lock_ai_dropped': ('CWL_locked_deal_four_tools', 'red: a change on a locked deal applies', 'UNEXECUTED'),
    'CWLm_add_lock_dropped': ('CWL_locked_deal_four_tools', 'red: an add on a locked deal applies', 'UNEXECUTED'),
    'CWLm_submission_order': ('CWL_lock_state_sweep', 'red: an older submitted row wins over a newer uploading one', 'UNEXECUTED'),
    'CWUm_confirmed_op_dropped': ('CWU_unconfirmed_deal', 'red: a change on an unconfirmed deal applies', 'UNEXECUTED'),
    'CWUm_confirmed_create_dropped': ('CWU_unconfirmed_deal', 'red: an add on an unconfirmed deal applies', 'UNEXECUTED'),
    'CWNm_note_shortened_dropped': ('CWN_note_shortened', 'red: a note the app saw shortened is replaced', 'UNEXECUTED'),
    'OW4m_reader_granted_to_anon': ('OW4_reader_role_layer', 'red, or NOT_INSTALLED if the stage role may not grant mcp_reader (then OW4 rests on its catalogue read)', 'UNEXECUTED'),
    # RUN B (mutants-5)
    'WBm_block_timeout_dropped': ('CWB1_block_lock_timeout_in_force', 'red: the item and head writes run under the caller\'s 7s', 'UNEXECUTED'),
    'WBm_block_restore_dropped': ('CWB1_block_lock_timeout_in_force', 'red: 2s left in force after the call', 'UNEXECUTED'),
    'WBm_core_head_timeout_dropped': ('CWB1_block_lock_timeout_in_force', 'layered: M2 :827 still sets 2s before the core (run and record)', 'UNEXECUTED'),
    'WBm_busy_handler_dropped': ('CWB2_block_lock_wait_answers_busy', 'red: error instead of busy', 'UNEXECUTED'),
    'WBm_counter_handler_dropped': ('CWB3_counter_wait_answers_busy', 'red: a raw 55P03 instead of busy', 'UNEXECUTED'),
    'WBm_counter_timeout_dropped': ('CWB3_counter_wait_answers_busy', 'red: the counter upsert runs under the caller\'s 7s, not 1s', 'UNEXECUTED'),
    'W5am2_head_bypassed': ('CW5a_head_taken_before_item_write', 'red: the item takes a number the head does not hold', 'UNEXECUTED'),
    'W5am_seq_lock_dropped': ('CW5a_head_taken_before_item_write', 'not separable by C-W5a-o (review M8): the head UPDATE still locks and advances the head; the cross-deal feed order is pinned only by take_seq\'s body md5 (postcheck-final-m2.sql:12), UNPROVEN under contention', 'UNEXECUTED'),
    'W5em_settings_first_dropped': ('CW5e_settings_locked_before_connection_row', 'red: the connection row is updated before the settings row is locked', 'UNEXECUTED'),
    'CWPm_purged_dropped': ('CWP_purged_item_not_restorable', 'red: the purged item is restored', 'UNEXECUTED'),
    # fix-up round (build review B1). Each entry says WHY the mutant turns its control red (read from the control's
    # assertion in fixture.controls() and the mutant's edit in mutants.py); the *_on_* / *_add ... units repeat an existing
    # mutant's install (mutants.SAME_INSTALL) against another control
    'CORE_owner_item2_on_KF': ('CB_foreign_token_on_own_item', 'red: the item and deal lookups of the core drop the owner, so F\'s own connection KF finds A\'s iM1 and A\'s deal, the update is no longer not_found and A\'s row iM1 changes', 'UNEXECUTED'),
    'CORE_owner_item2_on_KG': ('CB_org_member_not_owner', 'red: as on KF; G (A\'s organisation, not the owner) writes A\'s iM1 through KG instead of not_found', 'UNEXECUTED'),
    'CBm_resource_dropped_both': ('CB_resource_mismatch', 'red: both lookups (_mcp_todo_call :703, _mcp_enter 20261112170000:345) drop c.resource = p_resource, so KT\'s token with another resource is connected and the update applies instead of not_connected', 'UNEXECUTED'),
    'W8m_writes_on_true_matrix': ('CW8_matrix', 'red: _mcp_writes_on() answers true with the switch off, so KT\'s update of iM2 applies (the sweep wants read_only) and write access reads write:true', 'UNEXECUTED'),
    'W4bm_notice_insert_add': ('CW4b_no_write_outside_set_add', 'red: the notice insert sits before v_frame, which every applied tool reaches, so the add moves public.ai_app_connect_notices, outside the traced set', 'UNEXECUTED'),
    'W4bm_notice_insert_remove': ('CW4b_no_write_outside_set_remove', 'red: as for add; the remove reaches v_frame and the notice insert', 'UNEXECUTED'),
    'W4bm_notice_insert_restore': ('CW4b_no_write_outside_set_restore', 'red: as for add; the restore reaches v_frame and the notice insert', 'UNEXECUTED'),
    'W4bm_refused_notice': ('CW4b_no_write_outside_set_refused', 'red: a notice insert on the read_only refusal (M2 :724) moves ai_app_connect_notices, outside the three tables a refusal may touch', 'UNEXECUTED'),
    'W4bm2_history_trigger_notice_pin': ('CW4bT_write_set_trigger_pin', 'red: the planted trigger zz_fx4273_hist_notice on cloud_todo_history is a non-internal trigger the pin does not list', 'UNEXECUTED'),
    'RPm_args_dropped': ('CWR_changed_arguments_new_write', 'red: a::text dropped from the /*REPLAY:op_id*/ hash, so the second update with the same request id and a new title gets the first op id and is a replay: one title history row and the title stays Title one', 'UNEXECUTED'),
    'CW5em_turnoff_disconnect_dropped': ('CW5e_write_then_turn_off', 'red: set_my_cloud_autosave /*SET:mcp*/ (M1 :689) never disconnects, so A\'s connections survive the turn-off (the control asserts none is left)', 'UNEXECUTED'),
    'W7m_core_title_empty': ('CW7_title_empty_and_blank', 'red: the core title rule BETWEEN 1 AND 300 becomes BETWEEN 0 AND 300 (the only empty-title refusal on the path: the outer check is <= 2000 only), so the empty and blank titles are added or applied, not invalid_input', 'UNEXECUTED'),
}
# Controls recorded as a pin of current behaviour with NO mutant (build review B1: at most five, each with its reason).
# gen.py check (MUT2) is red when a control has neither a built mutant unit naming it nor an entry here.
PINNED_NO_MUTANT = {
    'CB_revoked': ('the fixture disconnects KX through mcp_disconnect before any unit installs a body, and the disconnect DELETEs the '
                   'connection with its tokens by cascade (20261112170000:980-982); no body the unit can re-create is consulted between '
                   'the fixture and the call that could find a deleted row, so no mutant can turn it red (a status mutant changes nothing)'),
    'CWR_replay_uses_day_budget': ('pins today\'s behaviour (review M9): a replayed request still bumps the day counter; the bump precedes the '
                                   'replay lookup by design, and the property pinned is a cost, not a guard a mutant could remove'),
    'CWD_remove_restore_sweep': ('a sweep of answers already guarded by mutants of their own branches (CWDm_ai_on_removed, the template rule via '
                                 'ATm_partial_kept); its added value is the answer table for repeated and template calls, today\'s behaviour'),
    'CWD_purged_deal_not_found': ('pins today\'s behaviour (review S1): a purged deal has no row left, so every tool answers not_found from the '
                                  'absence of the row itself; no branch exists whose removal would find a purged deal'),
    'CW4bC_notice_claim_after_write': ('DRY-RUN ONLY claim side (review M6.4); on this database it may answer NOT_CALLED_OTHER_OWNERS_ROWS (no '
                                       'evidence); a mutant of the global claim would act on every owner\'s rows and is not run'),
}
# C2 for the mutant and equivalence units: each runs its control's own statements, so it calls what its control calls
CALLS_TRAPPING.update({m: list(CALLS_TRAPPING[v[0]]) for m, v in MUTANT_RESULTS.items() if v[0] in CALLS_TRAPPING})
# Classification runs of RUN B's controls (review §5), listed so that none is forgotten: recorded there.
RUN_B_CLASSIFICATIONS = ['W5am_seq_lock_dropped (not separable by C-W5a-o)', 'WBm_core_head_timeout_dropped (layered)']   # built in mutants-5 (RUN B)
