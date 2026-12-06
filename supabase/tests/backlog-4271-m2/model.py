"""BACKLOG-4272 (K2), migration 20261203110000: the planned controls and mutants of the M2 harness (message readers),
and the stages they run in. Data only; gen.py reads it by file location.

Two separate sources, so that "an id in no stage" and "an id in two stages" can both be detected:
  PLANNED       every control, negative control and mutant the plan names for K2 (plan.md b.2, c.5, g, h.2, h.3, h.6;
                the K2 task plan's "Tests and controls"), with where it is written down
  STAGE_UNITS   which stage runs each of them, plus the pseudo-stage 'static' for checks that gen.py and jest run on the
                migration text, not on a database
gen.py check also reads the unit ids back out of the generated files and compares all three.

Stages (plan.md k, "Harness stage budget", m2 row, adjusted):
  fixtures, structure, controls-1 (list predicates), controls-2 (get predicates, deals_more), controls-3 (inert
  columns, read log, connect notice, scope trigger, inactive-computer write refusal), controls-4 (second send,
  rollback + re-apply; the name the coordinator's ruling D uses), controls-5 (the mcp_connections writer-path set,
  added by plan Rev 7 after the stage table was written; it holds the two units that call database-wide functions, so
  only this stage carries their send class), mutants-1..5, cap.
  mutants-5 holds the cap stage's mutant: a mutant may only sit in a mutants stage (the kit's partition rule), and it
  needs the cap fixture.

Cost classes are UNMEASURED estimates until the dry-run database measures each unit (the 'ms' each unit records).
"""

# kind: control | negative | mutant | fixture | static
# flags: drops_trigger (drops or disables a trigger: a table-level lock, DRY-RUN ONLY); in_call_apply (needs M2 applied or
#        rolled back inside the call)
CONJUNCTS = [
    # 01: the owner checks on message, link and deal are ONE conjunct: the composite keys
    # cloud_message_links (cloud_message_id, owner_user_id) -> cloud_messages and (cloud_deal_id, owner_user_id) ->
    # cloud_deals make each implied by the other two, so a mutant dropping one of them cannot go red (reviewer M-1);
    # its mutant drops all of them, and ST4 asserts both keys.
    ('01', 'owner', 'the message, its link and the deal belong to the caller'),
    ('04', 'message_live', 'the message is not removed'),
    ('05', 'link_live', 'the link is not removed'),
    ('06', 'link_state', "the link state is 'linked' or 'needs_review'"),
    ('07', 'deal_live', 'the deal is not removed'),
    ('08', 'deal_confirmed', 'the deal is confirmed'),
    ('09', 'deal_install_active', 'one_computer on: the deal is on the active computer'),
    ('10', 'message_install_active', 'one_computer on: the message is on the active computer'),
    ('11', 'messages_upload_gate', 'the messages_upload switch gate'),
    ('12', 'entitlement_gate', 'the entitlement gate'),
]

PLANNED = {
    # fixtures (plan.md h, the rule above h.1; k.R4.3)
    'FX1_new_writer_link_id_differs': ('fixture', 'h rule: a fixture link with id <> cloud_message_id', 'S', ()),
    'FX2_connections_read_and_todos': ('fixture', 'k.R4.3: fx4271-conn-read (mcp:read), fx4271-conn-todos', 'S', ()),
    'FX3_message_on_22_deals': ('fixture', 'h.2 deals_more fixture (22 links, 21 visible)', 'S', ()),
    # structure: reads the catalogue only
    'ST1_postcheck_passes': ('control', 'b.2 Post-check (seven bodies: md5, owner, security, volatility, config, grantees)', 'S', ()),
    'ST2_no_function_body_names_retired_tables': ('control', 'b.2 Post-check (Rev 2, M2): no exemption', 'S', ()),
    'ST3_retired_tables_no_api_role_privilege': ('control', 'b.2 Revokes (Rev 4, P3)', 'S', ()),
    'ST4_composite_owner_keys_present_and_validated': ('control', 'reviewer M-1 (Q-2): both composite keys of cloud_message_links', 'S', ()),
    'ST5_new_columns_and_triggers_present': ('control', 'b.2 Adds; a.2', 'S', ()),
    'CT1b_todo_tables_fingerprint_after_m2': ('control', 'g C-T1 (SR Q10: the M1+M2 half in m2)', 'S', ()),
    # controls-1: list predicates (h.2), the list halves of R5 and C-I1 (k.R4.1), list frame v1
    'LP00_listed_when_every_conjunct_holds': ('control', 'h.2 baseline', 'S', ()),
    **{f'LP{n}_{name}': ('control', f'h.2 list conjunct: {what}', 'S', ()) for n, name, what in CONJUNCTS},
    'R5L_soft_removed_deal_hidden_from_list': ('control', 'h.1 R5 reader half (Rev 4, P3)', 'S', ()),
    'CI1L_scope_all_linkless_message_not_listed': ('control', 'a.2 C-I1 reader half (Rev 4, P3)', 'S', ()),
    'LV1_list_frame_v1_keys_unchanged': ('control', 'b.2 Reader shapes: list frame v1', 'S', ()),
    'LW1_list_tool_logs_listed_deal': ('control', 'c.3 Read log: list unchanged (through the tool)', 'M', ()),
    # controls-2: get predicates (h.2), deals_more (Rev 2, M8), frame v3, the get halves of R5 and C-I1
    'GP00_returned_when_a_link_satisfies_every_conjunct': ('control', 'h.2 baseline', 'S', ()),
    **{f'GP{n}_{name}': ('control', f'h.2 get conjunct: {what}', 'S', ()) for n, name, what in CONJUNCTS},
    'R5G_soft_removed_deal_get_shows_other_deal_only': ('control', 'h.1 R5 reader half: not_found; deals[] = [E]', 'S', ()),
    'CI1G_scope_all_linkless_message_not_returned': ('control', 'a.2 C-I1 reader half', 'S', ()),
    'DM1_deals_more_counts_visible_links_only': ('control', 'h.2 deals_more (Rev 2, M8)', 'S', ()),
    'GV3_get_frame_v3_keys': ('control', 'b.2 Reader shapes: get frame v3', 'S', ()),
    'GW1_get_tool_answers_frame_v3': ('control', 'c.3 (through the tool)', 'M', ()),
    # controls-3: inert columns (h.3), read log (c.3, Rev 2 S1), connect notice (g W4/W9), C-W3b, C-W5d (g W5 case 4)
    'CI3_ceiling_all_answers_identical': ('control', 'a.2 C-I3 ceiling half, by INSERT (k.R4.2)', 'M', ()),
    'CI3i_ceiling_change_refused': ('control', 'a.2 C-I3 immutability half', 'S', ()),
    'CI4_read_log_never_null_deal': ('control', 'a.2 C-I4', 'S', ()),
    'RL1_get_logs_one_row_first_deal': ('control', 'c.3 Read log (Rev 2, S1)', 'M', ()),
    'RL2_reads_list_shows_removed_message': ('control', 'c.3 mcp_list_my_message_reads LEFT JOIN', 'S', ()),
    'CW3b_scope_change_refused': ('control', 'g W3 C-W3b', 'S', ()),
    'CN1_exchange_sets_can_change_todos': ('control', 'b.2 mcp_exchange_code edit; g W4', 'M', ()),
    'CW5d_refused_on_inactive_computer_deal': ('control', 'g W5 case 4 C-W5d (Rev 2, M7): refused, nothing written', 'M', ()),
    'CW5d_applied_on_active_computer_deal': ('control', 'g W5 case 4 C-W5d', 'M', ()),
    'CW5d_applied_with_one_computer_off': ('control', 'g W5 case 4 C-W5d', 'M', ()),
    'CW5d_other_accounts_item_answers_not_found': ('control', 'reviewer Q-3: an unknown or other account\'s item answers not_found, never computer_not_active', 'M', ()),
    # controls-4: second send, rollback, re-apply (b.2); the account-level half of C-I3 (k.R4.2: dry-run only)
    'SEND2_second_send_refused_23505': ('control', 'b.2 Second send (M5)', 'L', ('in_call_apply',)),
    'RB1_rollback_refuses_null_deal_id': ('control', 'b.2 Rollback; task plan acceptance', 'L', ('in_call_apply',)),
    'RBRA_rollback_restores_then_reapply': ('control', 'b.2 Rollback (seven bodies by extraction, SELECT granted back); i. ACID', 'L', ('in_call_apply',)),
    'CI3b_account_level_all_answers_identical': ('control', 'a.2 C-I3 account-level half (k.R4.2: trigger disabled)', 'M', ('drops_trigger',)),
    # controls-5: the mcp_connections writer-path set (c.5, Rev 7) and the notice claim
    'WP1_approve_inserts_ceiling_deal': ('control', 'c.5 writers: mcp_authorize_approve', 'M', ()),
    'WP2_exchange_activates': ('control', 'c.5 writers: mcp_exchange_code activation UPDATE', 'M', ()),
    'WP3_exchange_replaces_older_connection': ('control', 'c.5 writers: replace = DELETE', 'M', ()),
    'WP4_refresh_and_reuse_delete': ('control', 'c.5 writers: mcp_refresh', 'M', ()),
    'WP5_disconnect': ('control', 'c.5 writers: mcp_disconnect', 'S', ()),
    'WP6_disconnect_all': ('control', 'c.5 writers: _mcp_disconnect_all_for', 'S', ()),
    'WP7_enter_updates_last_used_at': ('control', 'c.5 writers: _mcp_enter', 'S', ()),
    'WP8_unused_client_prune': ('control', 'c.5 writers: _mcp_prune_unused_clients', 'S', ()),
    'CN2_notice_claim_carries_can_change_todos': ('control', 'b.2 ai_app_notice_claim edit', 'S', ()),
    # controls-6 (DRY-RUN ONLY; reviewer "K2 stages on committed M2 at 77fc5361c" §1-2): the readers' owner conditions and the
    # four select_own policies are two layers of one isolation property; each gets a control that goes red when only that
    # layer is removed. And each database-wide count is shown to see a foreign eligible row.
    'LP01r_owner_condition_alone': ('control', 'review 77fc5361c §2: list reader, row level security off on the four tables', 'S', ()),
    'GP01r_owner_condition_alone': ('control', 'review 77fc5361c §2: get reader, row level security off on the four tables', 'S', ()),
    'LP01p_policies_alone': ('control', 'review 77fc5361c §2: list reader without its owner conditions, policies on', 'S', ()),
    'GP01p_policies_alone': ('control', 'review 77fc5361c §2: get reader without its owner conditions, policies on', 'S', ()),
    'WP8n_prune_count_sees_foreign_client': ('control', 'review 77fc5361c §1: the WP8 precondition count sees a foreign eligible client', 'S', ()),
    'CN2n_claim_count_sees_foreign_notice': ('control', 'review 77fc5361c §1: the CN2 precondition count sees a foreign due notice', 'S', ()),
    # mutants-1 / mutants-2: one per conjunct, list and get (h.2); each proven installed by body md5
    **{f'LPm{n}_{name}_dropped': ('mutant', f'h.2 list mutant: {what} dropped', 'M', ()) for n, name, what in CONJUNCTS},
    # Conjunct mutants 04-08, 11 and 12 are UNCHECKED for equivalence until each has run on the dry-run database; one that
    # stays green there is recorded as equivalent with its reason (reviewer Q-2), never dropped silently.
    'GPm00_live_link_exists_dropped': ('mutant', 'h.2 / k.MS.5: get without the live-link EXISTS', 'M', ()),
    **{f'GPm{n}_{name}_dropped': ('mutant', f'h.2 get mutant: {what} dropped', 'M', ()) for n, name, what in CONJUNCTS},
    # mutants-3
    'DMm_deals_more_from_all_links': ('mutant', 'h.2 deals_more mutant (Rev 2, M8)', 'M', ()),
    'CI4m_get_logged_with_null_deal': ('mutant', 'a.2 C-I4 mutant', 'M', ()),
    'CW5dm_inactive_computer_check_dropped': ('mutant', 'g C-W5d mutant', 'M', ()),
    'WPm_scope_trigger_raises_on_any_update': ('mutant', 'c.5 writer-path mutant (Rev 7)', 'M', ()),
    'PC2m_function_naming_retired_table_added': ('mutant', 'b.2 Post-check (Rev 2, M2)', 'S', ()),
    # mutants-4: trigger-dropping mutants (DRY-RUN ONLY)
    'CW3bm_scope_fixed_trigger_dropped': ('mutant', 'g C-W3b mutant', 'M', ('drops_trigger',)),
    'CI3m_scope_max_fixed_trigger_dropped': ('mutant', 'a.2 C-I3 immutability-half mutant', 'M', ('drops_trigger',)),
    'ST4m_composite_owner_key_dropped': ('mutant', 'reviewer M-1: a composite key dropped -> ST4 red', 'M', ('table_lock',)),
    # capture (reviewer M-4, Q-7): the stage file is the capture SQL of the frame-v3 fixture
    'CAP1_list_and_get_answers_captured': ('control', 'SC7 fixture message-tools-4271-20261203110000.json', 'M', ()),
    # cap (h.6) and its mutant
    'CCAP_list_page_cost_independent_of_body_size': ('control', 'h.6 C-CAP', 'L', ()),
    'CCAPm_snippet_from_whole_body': ('mutant', 'h.6 C-CAP mutant', 'L', ()),
    # static: run by gen.py check and message-readers-4271.test.ts on the migration text (no database)
    'EX1_seven_bodies_extracted_each_edit_once': ('static', 'b.2 extraction + listed edits', 'S', ()),
    'PRE1_precheck_md5s_equal_replay': ('static', 'b.2 Pre-check', 'S', ()),
    'GR1_new_functions_revoked_then_granted': ('static', 'task plan acceptance (REVOKE ALL ... GRANT listed roles)', 'S', ()),
    'ABT1_about_texts_match_step1_file_facts': ('static', 'plan-sr-review attachment trace: the readers\' about texts', 'S', ()),
    'FR3_fixture_file_matches_frame_v3': ('static', 'SC7: message-tools-4271-20261203110000.json', 'S', ()),
    'RB2_rollback_restores_seven_by_extraction': ('static', 'b.2 Rollback', 'S', ()),
    'QR1_inactive_refusal_owner_scoped_before_day_count': ('static', 'reviewer Q-1, Q-3: refused outcome, own rows only, before the day count', 'S', ()),
    'PRIV1_retired_tables_no_api_privilege_any_kind': ('static', 'reviewer M2-2: every table and column privilege, three API roles', 'S', ()),
    'POL1_reader_policies_must_hold': ('static', 'the four policies the readers depend on, predicate included, must hold', 'S', ()),
    'PR1_no_incomplete_line_at_pr': ('static', 'reviewer M2-8: gen.py check --pr only', 'S', ()),
    'PR2_fixture_captured_at_pr': ('static', 'reviewer M2-8: gen.py check --pr only', 'S', ()),
    'PR3_deals_policy_measured_at_pr': ('static', 'reviewer B-c2: gen.py check --pr only', 'S', ()),
}

# The negative control the generator adds to every mutants stage (not a planned id): a no-op whose proof must read false.
NEG = 'N0_noop'

STAGES = ['fixtures', 'structure'] + [f'controls-{i}' for i in range(1, 7)] + [f'mutants-{i}' for i in range(1, 7)] + ['cap', 'capture']

STAGE_UNITS = {
    'fixtures': ['FX1_new_writer_link_id_differs', 'FX2_connections_read_and_todos', 'FX3_message_on_22_deals'],
    'structure': ['ST1_postcheck_passes', 'ST2_no_function_body_names_retired_tables', 'ST3_retired_tables_no_api_role_privilege',
                  'ST4_composite_owner_keys_present_and_validated', 'ST5_new_columns_and_triggers_present',
                  'CT1b_todo_tables_fingerprint_after_m2'],
    'controls-1': ['LP00_listed_when_every_conjunct_holds'] + [f'LP{n}_{name}' for n, name, _w in CONJUNCTS]
                  + ['R5L_soft_removed_deal_hidden_from_list', 'CI1L_scope_all_linkless_message_not_listed',
                     'LV1_list_frame_v1_keys_unchanged', 'LW1_list_tool_logs_listed_deal'],
    'controls-2': ['GP00_returned_when_a_link_satisfies_every_conjunct'] + [f'GP{n}_{name}' for n, name, _w in CONJUNCTS]
                  + ['R5G_soft_removed_deal_get_shows_other_deal_only', 'CI1G_scope_all_linkless_message_not_returned',
                     'DM1_deals_more_counts_visible_links_only', 'GV3_get_frame_v3_keys', 'GW1_get_tool_answers_frame_v3'],
    'controls-3': ['CI3_ceiling_all_answers_identical', 'CI3i_ceiling_change_refused', 'CI4_read_log_never_null_deal',
                   'RL1_get_logs_one_row_first_deal', 'RL2_reads_list_shows_removed_message', 'CW3b_scope_change_refused',
                   'CN1_exchange_sets_can_change_todos', 'CW5d_refused_on_inactive_computer_deal',
                   'CW5d_applied_on_active_computer_deal', 'CW5d_applied_with_one_computer_off',
                   'CW5d_other_accounts_item_answers_not_found'],
    'controls-4': ['SEND2_second_send_refused_23505', 'RB1_rollback_refuses_null_deal_id', 'RBRA_rollback_restores_then_reapply',
                   'CI3b_account_level_all_answers_identical'],
    'controls-5': ['WP1_approve_inserts_ceiling_deal', 'WP2_exchange_activates', 'WP3_exchange_replaces_older_connection',
                   'WP4_refresh_and_reuse_delete', 'WP5_disconnect', 'WP6_disconnect_all', 'WP7_enter_updates_last_used_at',
                   'WP8_unused_client_prune', 'CN2_notice_claim_carries_can_change_todos'],
    'controls-6': ['LP01r_owner_condition_alone', 'GP01r_owner_condition_alone',
                   'WP8n_prune_count_sees_foreign_client', 'CN2n_claim_count_sees_foreign_notice'],
    'mutants-1': [f'LPm{n}_{name}_dropped' for n, name, _w in CONJUNCTS],
    'mutants-2': ['GPm00_live_link_exists_dropped'] + [f'GPm{n}_{name}_dropped' for n, name, _w in CONJUNCTS],
    'mutants-3': ['DMm_deals_more_from_all_links', 'CI4m_get_logged_with_null_deal', 'CW5dm_inactive_computer_check_dropped',
                  'WPm_scope_trigger_raises_on_any_update', 'PC2m_function_naming_retired_table_added'],
    'mutants-4': ['CW3bm_scope_fixed_trigger_dropped', 'CI3m_scope_max_fixed_trigger_dropped', 'ST4m_composite_owner_key_dropped'],
    'mutants-5': ['CCAPm_snippet_from_whole_body'],
    # LP01p / GP01p install the owner-dropped reader bodies as their owner, mcp_reader: the kit allows pg_temp.as_reader
    # in a DRY-RUN ONLY mutants stage only, so they run here (an EXECUTE as the call's role is refused with 42501: the
    # call's role does not own the readers; first sends of controls-6's hand mutants, 2026-12-04)
    'mutants-6': ['LP01p_policies_alone', 'GP01p_policies_alone'],
    'cap': ['CCAP_list_page_cost_independent_of_body_size'],
    'capture': ['CAP1_list_and_get_answers_captured'],
    'static': ['EX1_seven_bodies_extracted_each_edit_once', 'PRE1_precheck_md5s_equal_replay', 'GR1_new_functions_revoked_then_granted',
               'ABT1_about_texts_match_step1_file_facts', 'FR3_fixture_file_matches_frame_v3', 'RB2_rollback_restores_seven_by_extraction',
               'QR1_inactive_refusal_owner_scoped_before_day_count', 'PRIV1_retired_tables_no_api_privilege_any_kind',
               'POL1_reader_policies_must_hold', 'PR1_no_incomplete_line_at_pr', 'PR2_fixture_captured_at_pr',
               'PR3_deals_policy_measured_at_pr'],
}

# DRY-RUN DATABASE ONLY by ruling (ruling D f): every mutants stage, the cap stage (bodies above 200,000 characters) and
# controls-4 (in-call apply and rollback). The kit adds every stage holding a drops_trigger unit.
DRY_RUN_ONLY_BY_RULING = {'controls-4', 'controls-6', 'cap', 'capture', *[f'mutants-{i}' for i in range(1, 7)]}

# Units that call a database-wide function. Each first counts other owners' rows (or, for OAuth clients, which have no
# owner, rows not made by the fixture) the function could act on, as a number only, and does not call it unless the count
# is 0. The counts mirror the selections of the bodies pinned in DBWIDE_SOURCE_MD5.
DBWIDE_CALLS = {
    'WP8_unused_client_prune': '_mcp_prune_unused_clients',
    'CN2_notice_claim_carries_can_change_todos': 'ai_app_notice_claim',
}
# Each count mirrors the selection of the body pinned in DBWIDE_SOURCE_MD5 (traced line by line; cited below).
# The fixture's OAuth client (made inside the call) is the only one with this ip_sha256 (sha256 of a fixture string).
FX_CLIENT_IP = "sha256(convert_to('fx4271-client-ip', 'UTF8'))"
DBWIDE_COUNT_SQL = {
    # 20261118190000:193-198, the loop's selection: k.created_at < now() - 30 days, no mcp_connections row, no
    # mcp_authorization_requests row; the DELETE at :205-209 re-checks the same three. LIMIT 500 (:198) and the early
    # RETURN 0 of /*GUARD:children*/ (:187-190) only lower what it acts on, so the count is an upper bound.
    '_mcp_prune_unused_clients': (
        "(SELECT count(*) FROM public.mcp_oauth_clients k WHERE k.created_at < now() - interval '30 days'"
        " AND NOT EXISTS (SELECT 1 FROM public.mcp_connections c WHERE c.client_id = k.client_id)"
        " AND NOT EXISTS (SELECT 1 FROM public.mcp_authorization_requests r WHERE r.client_id = k.client_id)"
        f" AND k.ip_sha256 IS DISTINCT FROM {FX_CLIENT_IP})"),
    # 20261118180000:187-212 (unchanged by M2's edit, which only adds a key to the answer): the 'skipped' UPDATE
    # (status due, older than 2 days, lease free), the 'failed' UPDATE (due, attempts >= 5, lease free), the claim (due,
    # attempts < 5, lease free, newer than 2 days) together select every due row whose lease is free; the DELETE selects
    # sent/queued/failed/skipped rows older than 30 days. All with FOR UPDATE SKIP LOCKED.
    'ai_app_notice_claim': (
        "(SELECT count(*) FROM public.ai_app_connect_notices x WHERE x.user_id <> ALL (fx_owners)"
        " AND ((x.status = 'due' AND (x.lease_until IS NULL OR x.lease_until <= now()))"
        " OR (x.status IN ('sent', 'queued', 'failed', 'skipped') AND x.connected_at < now() - interval '30 days')))"),
}
# D3: the md5 of the body each count mirrors, as the database holds it after M2. _mcp_prune_unused_clients is not
# replaced by M2; ai_app_notice_claim is (pin = M2's generated body).
DBWIDE_SOURCE_MD5 = {
    '_mcp_prune_unused_clients': '62843f08da0c36a7214698a9c0476c69',
    # M2's generated body (its edit adds can_change_todos to RETURNING and to each object only; the selection is the
    # 20261118180000 one, body md5 94ad071aff8106057ce68d6cccf40024, re-read at the edit)
    'ai_app_notice_claim': '3afa9732c3215251ec292b1cf67b70a2',
}

# C2: units that call a deployed function which catches 57014 (gen.py derives that list from the migrations). Each such
# unit records the function's outcome (the answer's 'error', or 'ok'); a 'timeout' or a missing outcome is never good.
# Predicate controls (LP, GP) and C-CAP call the inner readers (_mcp_r_list_deal_messages, _mcp_r_get_message), which
# catch nothing; only the units below go through the tools.
CALLS_TRAPPING = {
    'LW1_list_tool_logs_listed_deal': ['mcp_list_deal_messages'],
    'GW1_get_tool_answers_frame_v3': ['mcp_get_message'],
    'CI3_ceiling_all_answers_identical': ['mcp_get_message', 'mcp_list_deal_messages'],
    'RL1_get_logs_one_row_first_deal': ['mcp_get_message'],
    'CW5d_other_accounts_item_answers_not_found': ['mcp_add_todo', 'mcp_update_todo'],
    'CW5d_refused_on_inactive_computer_deal': ['mcp_add_todo', 'mcp_update_todo'],
    'CW5d_applied_on_active_computer_deal': ['mcp_update_todo'],
    'CW5d_applied_with_one_computer_off': ['mcp_update_todo'],
    'CI3b_account_level_all_answers_identical': ['mcp_get_message', 'mcp_list_deal_messages'],
    'CAP1_list_and_get_answers_captured': ['mcp_list_deal_messages', 'mcp_get_message'],
    'CI4m_get_logged_with_null_deal': ['mcp_get_message'],
    'CW5dm_inactive_computer_check_dropped': ['mcp_update_todo'],
}

# What each stage may lock (until its final RAISE), in words, for the README and the file header. Durations are
# measured on the dry-run database (k.R4.2); none is measured yet.
LOCKS = {
    'reads': 'ACCESS SHARE on the relations it reads (the guard\'s, the catalogue, the ledger)',
    'fixture_rows': 'ROW EXCLUSIVE on the tables it inserts its own fixture rows into, and row locks on those rows only',
    'switch_rows': ('row locks on the single-row settings it sets for this call only (mcp_settings, mcp_write_settings, '
                    'cloud_release_switches), until the call ends: a writer of those rows waits, and so does cloud_blob_erase_scrub, '
                    'which reads cloud_release_switches FOR SHARE (20261123110000; the hourly erase job at :23); no function body '
                    'locks the other two'),
    'dbwide': 'as fixture rows; the database-wide function is called only when its count of other rows is 0',
    'apply': 'the M2 apply and rollback locks (k.R4.2: ACCESS EXCLUSIVE on mcp_connections, mcp_message_reads, ai_app_connect_notices; SHARE ROW EXCLUSIVE on mcp_connections for its two triggers)',
    'pg_proc': 'the pg_proc rows of the functions it re-creates',
    'trigger_drop': 'ACCESS EXCLUSIVE (DROP TRIGGER) or SHARE ROW EXCLUSIVE (DISABLE TRIGGER) on the table whose trigger it drops or disables',
    'rls_off': ('ACCESS EXCLUSIVE on cloud_deals, cloud_messages, cloud_message_links and cloud_message_files (ALTER TABLE ... DISABLE '
                'ROW LEVEL SECURITY inside a unit) until the call ends'),
    'cap_rows': 'ROW EXCLUSIVE on the message tables for the cap fixture (one deal with 50 messages of 1,000,000-character bodies, one with 50 short ones)',
}
STAGE_LOCKS = {
    'fixtures': ['reads', 'fixture_rows', 'switch_rows'],
    'structure': ['reads'],
    'controls-1': ['reads', 'fixture_rows', 'switch_rows'],
    'controls-2': ['reads', 'fixture_rows', 'switch_rows'],
    'controls-3': ['reads', 'fixture_rows', 'switch_rows'],
    'controls-4': ['reads', 'fixture_rows', 'switch_rows', 'apply', 'pg_proc', 'trigger_drop'],
    'controls-5': ['reads', 'fixture_rows', 'switch_rows', 'dbwide'],
    'controls-6': ['reads', 'fixture_rows', 'switch_rows', 'pg_proc', 'rls_off'],
    'mutants-1': ['reads', 'fixture_rows', 'switch_rows', 'pg_proc', 'rls_off'],
    'mutants-2': ['reads', 'fixture_rows', 'switch_rows', 'pg_proc', 'rls_off'],
    'mutants-3': ['reads', 'fixture_rows', 'switch_rows', 'pg_proc'],
    'mutants-4': ['reads', 'fixture_rows', 'switch_rows', 'pg_proc', 'trigger_drop'],
    'mutants-5': ['reads', 'cap_rows', 'pg_proc'],
    'mutants-6': ['reads', 'fixture_rows', 'switch_rows', 'pg_proc'],
    'cap': ['reads', 'cap_rows'],
    'capture': ['reads', 'fixture_rows', 'switch_rows'],
}

# Measured dry-run time of each stage: (ms, calls.log line, sent md5) (ruling F): t_end - t_start of the stage's result on
# the dry-run database with M1 (migration 215c37e4e8a0b3a787fd7d6f7294264a) and M2 (78b4c31b20eea145f0c4d60315309b0d)
# committed; MEASURED_FIXTURE_MS holds the result's fixture.ms of the same call. A hosted-bound
# stage measured above 3,000 ms is split until each part measures at most 3,000 ms (its units are listed so that a split is
# a change of STAGES / STAGE_UNITS only), or declared in UNSPLITTABLE with its reason.
MEASURED_MS = {
    'fixtures': (232, '2026-12-04T01:49:11Z\t30.6s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-fixtures.sql\trepo f8d568bed7abf3ac337cbe8c684f1989\tsent 8a1c0a47dbe5f62c5458612fcb2a69a5\tkt-sql: HTTP 400\ts-fixtures', '8a1c0a47dbe5f62c5458612fcb2a69a5'),
    'structure': (78, '2026-12-04T01:51:41Z\t1.6s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-structure.sql\trepo 6ce61fbf3cfc9fa7e42946ed068904ea\tsent 1f6f2996f0bd232630951fd2a7bf8bb2\tkt-sql: HTTP 400\ts-structure', '1f6f2996f0bd232630951fd2a7bf8bb2'),
    'controls-1': (324, '2026-12-04T01:52:08Z\t2.2s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-controls-1.sql\trepo fd75235b2aa7d02d1a8adbdedc0613cc\tsent dbee1d7a67dfd6907f301499cd2b2ec2\tkt-sql: HTTP 400\ts-controls-1', 'dbee1d7a67dfd6907f301499cd2b2ec2'),
    'controls-2': (265, '2026-12-04T01:53:08Z\t2.4s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-controls-2.sql\trepo 102f13cd3d665d6eea092d4a4149243c\tsent dfeae191922d9680bd8804f085b9ca13\tkt-sql: HTTP 400\ts-controls-2', 'dfeae191922d9680bd8804f085b9ca13'),
    'controls-3': (270, '2026-12-04T01:54:02Z\t2.1s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-controls-3.sql\trepo fbf728fd000da0ca9e2ed3f7154220b0\tsent b6949e4931170907fea1119aac28eed7\tkt-sql: HTTP 400\ts-controls-3', 'b6949e4931170907fea1119aac28eed7'),
    'controls-5': (185, '2026-12-04T02:42:47Z\t1.7s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-controls-5.sql\trepo afd74eb00146d0dda21a4e5668127dc8\tsent 49712ef86459dde6bcdc10831a38ed05\tkt-sql: HTTP 400\ts-controls-5b', '49712ef86459dde6bcdc10831a38ed05'),
}
MEASURED_FIXTURE_MS = {
    'fixtures': (215, '2026-12-04T01:49:11Z\t30.6s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-fixtures.sql\trepo f8d568bed7abf3ac337cbe8c684f1989\tsent 8a1c0a47dbe5f62c5458612fcb2a69a5\tkt-sql: HTTP 400\ts-fixtures', '8a1c0a47dbe5f62c5458612fcb2a69a5'),
    'structure': (42, '2026-12-04T01:51:41Z\t1.6s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-structure.sql\trepo 6ce61fbf3cfc9fa7e42946ed068904ea\tsent 1f6f2996f0bd232630951fd2a7bf8bb2\tkt-sql: HTTP 400\ts-structure', '1f6f2996f0bd232630951fd2a7bf8bb2'),
    'controls-1': (198, '2026-12-04T01:52:08Z\t2.2s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-controls-1.sql\trepo fd75235b2aa7d02d1a8adbdedc0613cc\tsent dbee1d7a67dfd6907f301499cd2b2ec2\tkt-sql: HTTP 400\ts-controls-1', 'dbee1d7a67dfd6907f301499cd2b2ec2'),
    'controls-2': (217, '2026-12-04T01:53:08Z\t2.4s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-controls-2.sql\trepo 102f13cd3d665d6eea092d4a4149243c\tsent dfeae191922d9680bd8804f085b9ca13\tkt-sql: HTTP 400\ts-controls-2', 'dfeae191922d9680bd8804f085b9ca13'),
    'controls-3': (154, '2026-12-04T01:54:02Z\t2.1s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-controls-3.sql\trepo fbf728fd000da0ca9e2ed3f7154220b0\tsent b6949e4931170907fea1119aac28eed7\tkt-sql: HTTP 400\ts-controls-3', 'b6949e4931170907fea1119aac28eed7'),
    'controls-5': (149, '2026-12-04T02:42:47Z\t1.7s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-controls-5.sql\trepo afd74eb00146d0dda21a4e5668127dc8\tsent 49712ef86459dde6bcdc10831a38ed05\tkt-sql: HTTP 400\ts-controls-5b', '49712ef86459dde6bcdc10831a38ed05'),
}
UNSPLITTABLE = {}

# Why each DRY-RUN ONLY stage is (the README's stage sentences are generated from these and the stage table)
DRY_RUN_REASONS = {
    'controls-4': 'second send, rollback and re-apply of M2 inside the call (ruling D)',
    'controls-6': 'row level security disabled on four message tables inside units: ACCESS EXCLUSIVE until the call ends (review 77fc5361c §2)',
    **{f'mutants-{i}': 'every mutants stage (ruling D)' for i in range(1, 7)},
    'cap': 'bodies above 200,000 characters (ruling D)',
    'capture': 'it captures the frame-v3 fixture on the dry-run database (reviewer M-4)',
}

# B-c2: cloud_deals_select_own's predicate as the dry-run database prints it (pg_get_expr of polqual and polwithcheck),
# transcribed by scratchpad k2/nas/transcribe.py from the measurement call's output:
# {'qual': ..., 'with_check': ..., 'calls_log_line': ..., 'sent_md5': ...}. None until measured (UNTRACED).
MEASURED_DEALS_POLICY = {'qual': '(owner_user_id = ( SELECT auth.uid() AS uid))', 'with_check': None, 'calls_log_line': '2026-12-04T01:27:08Z m-a-policy sent=e0873a37d12476eb51d40cfc198ee939 wall=0.548 rc=0 status=[kt-sql: HTTP 400 ]', 'sent_md5': 'e0873a37d12476eb51d40cfc198ee939'}

# ---------------------------------------------------------------- fixture section, rollback part, ledger (kit ruling
# "fixture section, rollback part, scaffold flag"). No FIXTURE_BODY yet: it waits for the kit's helper library slot.

# FP0: the objects M2 changes. Functions: the seven it replaces and its two trigger functions; tables: the three it alters
# and the two retired tables whose privileges it changes.
FINGERPRINT_OBJECTS = [
    'function:public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamp with time zone,uuid)',
    'function:public._mcp_r_get_message(uuid,integer)',
    'function:public.mcp_get_message(text,bytea,text,text,integer)',
    'function:public.mcp_list_my_message_reads(text,integer)',
    'function:public.mcp_exchange_code(text,bytea,text,text,text,text,bytea,bytea)',
    'function:public.ai_app_notice_claim(integer)',
    'function:public._mcp_todo_call(text,bytea,text,text,jsonb)',
    'function:public._mcp_connection_scope_fixed()',
    'function:public._mcp_connection_scope_max_fixed()',
    'table:public.mcp_connections', 'table:public.mcp_message_reads', 'table:public.ai_app_connect_notices',
    'table:public.cloud_deal_messages', 'table:public.cloud_deal_files',
]
# FP1: the fixture's rows, by owner column (rows of fx_owners only)
FIXTURE_TABLES = {
    'public.cloud_autosave_settings': 'user_id',
    'public.cloud_deals': 'owner_user_id',
    'public.cloud_messages': 'owner_user_id',
    'public.cloud_message_links': 'owner_user_id',
    'public.cloud_message_files': 'owner_user_id',
    'public.cloud_deal_checklist_items': 'owner_user_id',
    'public.cloud_todo_history': 'owner_user_id',
    'public.mcp_connections': 'user_id',
    'public.mcp_message_reads': 'user_id',
    'public.mcp_call_log': 'user_id',
    'public.ai_app_connect_notices': 'user_id',
}
# Every stage runs on the committed state: M1 and M2 both applied (controls-4 rolls M2 back and re-applies it inside its
# call, from that state). A stage on a database without either ledger row answers not_applicable.
REQUIRES_LEDGER = {s: ['20261203100000', '20261203110000'] for s in STAGES}
EXCLUDES_LEDGER = {}
# Rows the FIXTURE writes directly, each because its real producer is not a SQL function the fixture can call (fixture
# only: rows units write directly are the README's substitute table, S4-S7, S9). The users and org rows are written under
# SET LOCAL session_replication_role = replica, which skips EVERY user trigger on those tables (including the one that
# creates public.users, written here instead); whether the hosted test database lets the harness role set it is
# UNTRACED, and it decides whether these stages can ever run there as written (the dry-run runner: one line at its first
# call settles it).
DIRECT_TABLES = {
    'auth.users': 'GoTrue writes it; no SQL producer (written with session_replication_role replica: its user triggers skipped)',
    'public.users': 'written with the account by the app; no SQL producer (replica: triggers skipped)',
    'public.organizations': 'org rows: written by the admin and billing flows, no SQL producer for a fixture (replica: triggers skipped)',
    'public.organization_members': 'membership rows: as organizations (replica: triggers skipped)',
    'public.organization_plans': 'plan rows: the Stripe webhook writes them (replica: triggers skipped)',
    'public.cloud_release_switches': 'the coordinator\'s UPDATE is the only writer (messages_upload, one_computer for this call)',
    'public.mcp_write_settings': 'the coordinator\'s UPDATE is the only writer (writes_enabled for this call)',
    'public.mcp_settings': 'the portal secret and enabled for this call only (the portal holds the real secret)',
    'public.mcp_rate_counters': 'the fixture\'s own per-minute buckets, cleared so repeated calls are not rate limited',
    'public.cloud_messages': 'SUBSTITUTE S1, S2, S8, S10: a message on a computer other than its deal\'s (both ways), a scope_reason \'all\', a removed message with a live link: no real producer makes these rows',
    'public.cloud_message_links': 'SUBSTITUTE S3: a link in state \'suggested\': the upload writer refuses review-queue rows',
}
# The real producers the fixture will call, pinned at the body the committed database holds (M1's and M2's where they
# replace one); the kit asserts each md5 before the fixture runs.
FIXTURE_PRODUCERS = {
    'public.assign_member_addon(uuid,uuid,text,boolean,timestamp with time zone)': 'bb7adef0e33e289adb26588ab2bacc73',
    'public.set_my_cloud_autosave(uuid,boolean,integer,uuid)': '4af58ae42a0b2bb90deec5793599f704',
    'public.cloud_claim_install(uuid,uuid,boolean)': '93fe1f5c48855e5f70950dcb7b5fca09',
    'public.cloud_upsert_deal(uuid,jsonb)': '49fe9c6b681dadbc5311c30f4d2f472d',
    'public.cloud_upsert_messages(uuid,uuid,uuid,jsonb)': '59c5fa90b6ddf25d566e210503b4faac',
    'public.cloud_tombstone(uuid,uuid,text,uuid[])': 'dbbeb05a945a1a0bebb638db8254f37c',
    'public.cloud_delete_deal(uuid,uuid)': '8890663b333c5bfe6ef6d79dd8174cb4',
    'public.cloud_todo_push(uuid,uuid,text,jsonb)': '300de7ee13eeffb029773b1c41a900b7',
    'public.mcp_register_client(text,text,text,text[],bytea)': 'ac3e98941cd2f5ef50a16d6409438fb4',
    'public.mcp_authorize_begin(text,text,text,text,text,text,text,text,bytea,bytea)': '98521f85e9e1d42c38f3f2e4f5fa743b',
    'public.mcp_authorize_approve(text,bytea,text,bytea)': 'bddeb78139828a444715cc77d4482d78',
    'public.mcp_exchange_code(text,bytea,text,text,text,text,bytea,bytea)': '74eec35a352a096604b882aa24255e05',
    'public.mcp_authorize_view(text,bytea)': '18bd5cc8788ff45288733b57ce9d4d65',
    'public.mcp_add_todo(text,bytea,text,text,text,text,text,text)': '95e1d7688be6adbfdf2d15a2d65a46af',
    'public.mcp_get_message(text,bytea,text,text,integer)': 'c21687cefc90936d3fc61702a120b0a1',
}
# Fixture calls to functions that catch the cancel: the read-log rows controls-3 reads are written by the get tool.
# every stage built on the base fixture: add_todo (the todo items) and get_message (one read-log row)
FIXTURE_CALLS_TRAPPING = {s: ['mcp_add_todo', 'mcp_get_message'] for s in STAGES if s not in ('structure', 'cap', 'mutants-5')}

# CT1b's pin: the catalogue fingerprint of the five todo tables, transcribed from M1's C-T1 result on the dry-run database
# (with its calls.log line). None until then: the structure stage is HELD out of the send list (nas-plan.md).
# measured: 2026-12-04T01:27:16Z m-t-todofp sent=0cf7531758d9d4208b9a637224c98d38 wall=0.555 rc=0 status=[kt-sql: HTTP 400 ] (sent md5 0cf7531758d9d4208b9a637224c98d38; ledger_m2 False)
TODO_TABLES_FINGERPRINT = 'f37dc81b69f167c4ba8b8b3658287c40'


# Dry-run sends of the stages added or changed after review 77fc5361c (M1 215c37e4e8a0b3a787fd7d6f7294264a and M2
# 78b4c31b20eea145f0c4d60315309b0d committed; DRY-RUN ONLY stages, so no MEASURED_MS entry; calls.log in the K2 runner folder):
#   2026-12-04T03:55:48Z mutants-1  a1a3eefeef2c5b562ce96c2bbf0b4463  OK mutants-1: units=11 (LPm01 CAUGHT with row level security off)
#   2026-12-04T03:55:57Z mutants-2  a2626bce800360071fd62a5cdde1b90a  OK mutants-2: units=12 (GPm01 CAUGHT with row level security off)
#   2026-12-04T04:08:05Z controls-6 f0933ceec374ca26f6886c066cacee5c  OK controls-6: units=4
#   2026-12-04T04:08:13Z mutants-6  124e9f9010a18db6e74db6d4d99f978b  OK mutants-6: units=3 (installed prosrc md5s printed)
# Each controls-6 / mutants-6 control was turned red once by a hand mutant on a scratch copy first (h2-* in calls.log):
# only the named unit went FAIL each time; every other unit of its stage stayed GOOD.

# PR1 (review 77fc5361c §6.2): the texts that ran on the dry-run database (C2 at 01:47 UTC, R2 at 04:22 UTC, 2026-12-04, and
# every stage that embeds them), recoverable from git: git show <RUN_TEXTS_COMMIT>:<path> (the last commit that changed
# them; unchanged up to 7e1e3fe49). RUN_CODE_MD5 = md5 of gen.code_only of each, taken from those git texts.
RUN_TEXTS_COMMIT = 'f418d4cb53a8d9f010f194c15a6b6a4ad11fac20'
RUN_CODE_MD5 = {'migration': 'c4758c534fd4653242b8a50e0ae6322d', 'apply': 'fbedd7ac8ed649fde9df3c28b0411d0a', 'rollback': '9fc18f5e29269e673f79923c10b72973'}
RUN_TEXTS_MD5 = {'migration': '78b4c31b20eea145f0c4d60315309b0d', 'apply': 'af8a8ada6e5554ae4dc6b624fc83a634', 'rollback': 'bd78d571e9e1607d3981ea7860f2e522'}

# The last dry-run send of each DRY-RUN ONLY stage (its calls.log line, which names the repo md5 of the text sent). The
# measured-text check compares that md5 with the stage text, as it does for MEASURED_MS (review 77fc5361c, the standing
# rule: every generator commit proves every measured stage byte-identical).
SENT_DRYRUN = {
    # controls-4: re-sent by the lane's holder in cycle 3 (lane decision 14) on its new bytes (the apply file with the two
    # anon markers, cbc2ef465d1b032f5fce894aa8ce4e8c): OK controls-4: units=4 problems=0 (k2/nas/calls.log; cycle 2's send was
    # 4fc0e2bc8e5161c4b80f6a5346644cfd at 2026-12-04T05:00:00Z on apply 926ba828f06f7bdce384501f41731942)
    'controls-4': '2026-12-06T14:42:36Z\t1.0s\tMad/scratchpad/4271/k2/nas-cycle3-m2/files/harness-m2-controls-4.sql\trepo 40817a167d7e1cc29e3195ddc5ef9137\tsent 40817a167d7e1cc29e3195ddc5ef9137\tkt-sql: HTTP 400\ts-controls-4-c3',
    'controls-6': '2026-12-04T04:08:05Z\t1.1s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-controls-6.sql\trepo f0933ceec374ca26f6886c066cacee5c\tsent f0933ceec374ca26f6886c066cacee5c\tkt-sql: HTTP 400\ts-controls-6',
    'mutants-1': '2026-12-04T03:55:48Z\t2.7s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-mutants-1.sql\trepo a1a3eefeef2c5b562ce96c2bbf0b4463\tsent a1a3eefeef2c5b562ce96c2bbf0b4463\tkt-sql: HTTP 400\ts-mutants-1-c',
    'mutants-2': '2026-12-04T03:55:57Z\t1.9s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-mutants-2.sql\trepo a2626bce800360071fd62a5cdde1b90a\tsent a2626bce800360071fd62a5cdde1b90a\tkt-sql: HTTP 400\ts-mutants-2-c',
    'mutants-3': '2026-12-04T02:55:09Z\t1.0s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-mutants-3.sql\trepo fe668f7c5452a90a52b375af24b8f7bb\tsent fe668f7c5452a90a52b375af24b8f7bb\tkt-sql: HTTP 400\ts-mutants-3',
    'mutants-4': '2026-12-04T02:55:16Z\t0.8s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-mutants-4.sql\trepo 4f87afc1c21a9cad9b70e9255031a2a1\tsent 4f87afc1c21a9cad9b70e9255031a2a1\tkt-sql: HTTP 400\ts-mutants-4',
    'mutants-5': '2026-12-04T02:55:24Z\t6.7s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-mutants-5.sql\trepo 3087e88225ef6904df201b6b92cf3863\tsent 3087e88225ef6904df201b6b92cf3863\tkt-sql: HTTP 400\ts-mutants-5',
    'mutants-6': '2026-12-04T04:08:13Z\t0.9s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-mutants-6.sql\trepo 124e9f9010a18db6e74db6d4d99f978b\tsent 124e9f9010a18db6e74db6d4d99f978b\tkt-sql: HTTP 400\ts-mutants-6',
    'cap': '2026-12-04T02:55:41Z\t4.7s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-cap.sql\trepo 3477a89810270b267f4005294e1fc2a2\tsent 3477a89810270b267f4005294e1fc2a2\tkt-sql: HTTP 400\ts-cap',
    'capture': '2026-12-04T02:56:31Z\t1.3s\tMad-4272-k2/supabase/tests/backlog-4271-m2/harness-m2-capture.sql\trepo 5f10af02b36c8580321d2cb99aecc87d\tsent 5f10af02b36c8580321d2cb99aecc87d\tkt-sql: HTTP 400\ts-capture',
}

# Stages whose text changed after their last send, each with the reason. check prints each as STALE; check --pr is red
# while this is not empty; an entry whose text still equals its sent text is itself red. M2 was rolled back on the dry-run
# database at 04:22 UTC 2026-12-04, so these cannot be re-sent there until the lane applies M2 again.
RESEND = {}
