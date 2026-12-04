"""BACKLOG-4272 (K1), migration 20261203100000: the planned controls and mutants of the M1 harness, and the stages they
run in. Data only; gen.py reads it by file location.

Two separate sources, so that "an id in no stage" and "an id in two stages" can both be detected:
  PLANNED       every control, negative control, race and mutant the plan names for K1 (plan.md section h, the
                K1 task plan's "Tests and controls"), with where it is written down
  STAGE_UNITS   which stage runs each of them (plan.md k, "Harness stage budget", stage table), plus the pseudo-stage
                'static' for checks that gen.py and jest run on the migration text, not on a database
gen.py check also reads the unit ids back out of the generated files and compares all three.

Cost classes are UNMEASURED estimates until the dry-run database measures each unit (the 'ms' each unit records).
"""

# kind: control | negative | race | mutant | fixture | static | equivalent (a mutant the reviewer ruled equivalent: its unit
#       installs it and runs its control under it; PASS = the ruled equivalence observed, FAIL = it does not hold)
# flags: drops_trigger (the mutant drops a trigger: ACCESS EXCLUSIVE on that table, DRY-RUN ONLY);
#        table_lock (the mutant takes a table-level lock beyond pg_proc rows); in_call_apply (needs M1 rolled back and
#        re-applied inside the call)
PLANNED = {
    # fixtures (plan.md h, the rule above h.1): a link written by the new writer has an id other than its message's
    'FX1_new_writer_link_id_differs': ('fixture', 'h rule: fixture asserts a link with id <> cloud_message_id', 'S', ()),
    # structure: reads the catalogue only
    'ST1_postcheck_passes': ('control', 'b.1 Post-check', 'S', ()),
    'ST2_retired_tables_named_by_the_three_readers_only': ('control', 'b.1 Post-check (Rev 2, M2)', 'S', ()),
    'ST3_cross_table_keys_present_and_validated': ('control', 'b.1 cross-table keys last (Rev 5)', 'S', ()),
    # h.1 removal paths x 0/1/2 links, each run on converted rows and on new-writer rows
    'R1_turn_off': ('control', 'h.1 R1', 'M', ()),
    'R2_daily_purge': ('control', 'h.1 R2', 'M', ()),
    'R2b_purge_keeps_message_with_other_live_link': ('control', 'h.1 R2b', 'M', ()),
    'R3_delete_for_good': ('control', 'h.1 R3', 'M', ()),
    'R4_account_deletion': ('control', 'h.1 R4; k.R4.3 fx4271-deleted', 'M', ()),
    'R5_soft_remove_restore_table_half': ('control', 'h.1 R5 (Rev 4 split: table half in m1)', 'M', ()),
    'R6_erase_claim_live': ('control', 'h.1 R6', 'M', ()),
    'R6b_erase_blobs_fence_message_files': ('control', 'h.1 R6b', 'M', ()),
    'R6c_erase_scrub_one_computer': ('control', 'h.1 R6c', 'M', ()),
    'R7_orphan_sweep': ('control', 'h.1 R7', 'S', ()),
    'R7n1_links_without_live_message_inverted': ('negative', 'h.1 R7 negatives', 'S', ()),
    'R7n2_links_to_missing_deal_inverted': ('negative', 'h.1 R7 negatives', 'S', ()),
    'R7n3_files_of_gone_message_inverted': ('negative', 'h.1 R7 negatives', 'S', ()),
    'R7n4_unfenced_unreferenced_blobs_inverted': ('negative', 'h.1 R7 negatives', 'S', ()),
    'R7n5_live_linkless_scope_none_inverted': ('negative', 'h.1 R7 negatives', 'S', ()),
    'R7n6_retired_tables_rows_inverted': ('negative', 'h.1 R7 negatives', 'S', ()),
    'R9_unlink_tombstone': ('control', 'h.1 R9', 'M', ()),
    # h.3 / a.2 inert columns, the settings writer paths, the todo tables, the retired tables
    'CI1_scope_all_message_kept_orphan_half': ('control', 'a.2 C-I1 (Rev 4: orphan-rule half in m1)', 'S', ()),
    'CI2_message_scope_all_people_refused': ('control', 'a.2 C-I2', 'S', ()),
    'CI2b_settings_writer_paths_green': ('control', 'c.5 C-I2b (Rev 7)', 'M', ()),
    'CI5_upsert_files_feature_off': ('control', 'a.2 C-I5', 'S', ()),
    'CT1_todo_tables_fingerprint_and_purge': ('control', 'g C-T1', 'M', ()),
    'S3_retired_tables_refuse_writes': ('control', 'a.2 / b.1 S3 refusing triggers', 'S', ()),
    # h.4 conversion (needs M1 rolled back and re-applied inside the call)
    'CC1_counts_per_owner': ('control', 'h.4 C-C1', 'S', ('in_call_apply',)),
    'CC2_content_hashes_per_owner': ('control', 'h.4 C-C2', 'S', ('in_call_apply',)),
    'CC3_ids_and_read_log': ('control', 'h.4 C-C3', 'S', ('in_call_apply',)),
    'CC4_apply_rollback_compare': ('control', 'h.4 C-C4', 'L', ('in_call_apply',)),
    'CC5_content_mismatch_refused': ('control', 'h.4 C-C5 (Q-CNT answer 0)', 'L', ('in_call_apply',)),
    # R1 ruling (c): a removed copy differing from the representative makes the in-call apply refuse; expected answer:
    # the conversion check failure (the apply raises 'conversion check failed'). DRY-RUN ONLY with its stage.
    'CC6_removed_copy_divergence_refuses': ('control', 'h.4 C-C6 (R1 ruling c): expected conversion check failed', 'L', ('in_call_apply',)),
    'CD2_list_install_rows_after_conversion': ('control', 'c.5 C-D2 (Rev 7)', 'M', ('in_call_apply',)),
    # reviewer, K1 hosted-bound stages at e47f0deac, change K1-6: controls-5 with the conversion, M0 and C-T1's catalogue half
    'M0_zero_link_message_converted': ('control', 'h.1 M0 on converted rows (K1-6)', 'M', ('in_call_apply',)),
    'CT1c_todo_tables_catalogue_unchanged_by_m1': ('control', 'g C-T1 catalogue half (reviewer c4.2: before = after = the M-T pin)', 'S', ('in_call_apply',)),
    # b.1 second send, rollback and re-apply
    'SEND2_second_send_refused_23505': ('control', 'b.1 Second send (Rev 2, M5); task plan acceptance', 'L', ('in_call_apply',)),
    'RBRA_rollback_then_reapply': ('control', 'b.1 Rollback; i. ACID', 'L', ('in_call_apply',)),
    # h.5 races: R8e is the one two-session pair (session 1 commits; m1-sr-review.md "K1 at 662c5646c" 1); R8a-R8d are
    # recorded in RACE_RULINGS (structural or not run), not run as pairs
    'R8e_tombstone_vs_upsert_other_link': ('race', 'h.5 R8e; ruling "K1 at 662c5646c" 1 (session 1 commits)', 'M', ()),
    'R8em2_tombstone_and_orphan_locks_dropped': ('mutant', 'h.5 R8e twin: TOMB:lockmessages and ORPHAN:keyorder FOR UPDATE both dropped (double mutant)', 'M', ()),
    # mutants (each proven installed; every control of its stage run under it)
    'R1m_explicit_message_delete_dropped': ('mutant', 'h.1 R1 mutant', 'M', ()),
    'R2m_orphans_call_dropped_from_purge': ('mutant', 'h.1 R2/R3 mutant', 'M', ()),
    'R2bm_orphan_helper_without_other_link_test': ('mutant', 'h.1 R2b mutant', 'M', ()),
    'R4m_owner_key_removed_from_messages': ('mutant', 'h.1 R4 mutant', 'M', ('table_lock',)),
    'R6bm_fence_checks_deal_files': ('mutant', 'h.1 R6b mutant', 'M', ()),
    'R6cm_scrub_finds_computer_through_deal': ('equivalent', 'h.1 R6c mutant (ruled equivalent, MUTANT_RULINGS)', 'M', ()),
    'R9m_tombstone_without_orphan_call': ('mutant', 'h.1 R9 mutant', 'M', ()),
    'CC2m_representative_removed_row': ('mutant', 'h.4 mutant (plan: C-C2 red; traced: M1\'s own conversion check refuses it first, C-C2 is not reached)', 'L', ('in_call_apply',)),
    'CC3m_links_given_new_ids': ('mutant', 'h.4 mutant (plan: C-C3 red; traced: M1\'s own conversion check refuses it first, C-C3 is not reached)', 'L', ('in_call_apply',)),
    'CC4m_reverse_keeps_content_on_removed_links': ('mutant', 'h.4 mutant (C-C4 red)', 'L', ('in_call_apply',)),
    'CC2m2_representative_removed_assert_neutered': ('mutant', 'h.4 double mutant: CC2m plus the conversion check neutered (C-C2 red)', 'L', ('in_call_apply',)),
    'CC3m2_links_new_ids_assert_neutered': ('mutant', 'h.4 double mutant: CC3m plus the conversion check neutered (C-C3 red)', 'L', ('in_call_apply',)),
    'CD2m_list_install_rows_left_at_130000': ('mutant', 'c.5 C-D2 mutant', 'M', ('in_call_apply',)),
    'CI2m_scope_gate_trigger_dropped': ('mutant', 'a.2 C-I2 mutant; k.R4.2', 'M', ('drops_trigger', 'table_lock')),
    'CI2bm_gate_checks_old_on_insert': ('mutant', 'c.5 C-I2b mutant', 'M', ()),
    'CT1m_todo_history_delete_dropped': ('equivalent', 'g C-T1 mutant (ruled equivalent, MUTANT_RULINGS)', 'M', ()),
    'PCm_fourth_function_names_retired_table': ('mutant', 'b.1 Post-check; task plan K1', 'S', ()),
    'S3m_refusing_trigger_dropped_messages': ('mutant', 'k.R4.2 refusing triggers mutants', 'M', ('drops_trigger', 'table_lock')),
    'S3m_refusing_trigger_dropped_files': ('mutant', 'k.R4.2 refusing triggers mutants', 'M', ('drops_trigger', 'table_lock')),
    # static: run by gen.py check and message-layout-4271.test.ts on the migration text (no database)
    'FKL_cross_table_keys_last': ('static', 'b.1 structure check (Rev 5)', 'S', ()),
    'FKLm_inline_references_red': ('static', 'b.1 structure check mutation (Rev 5)', 'S', ()),
    'CI1m_writer_copies_scope_reason_red': ('static', 'a.2 C-I1 mutant', 'S', ()),
    'GR1_new_functions_revoked_then_granted': ('static', 'task plan acceptance (REVOKE ALL ... GRANT listed roles)', 'S', ()),
}

# The negative control the generator adds to every mutants stage (not a planned id): a no-op whose proof must read false.
NEG = 'N0_noop'

# The stage calls, in the order they are listed and generated.
# races-e: the race R8e as a pair whose session 1 commits (plain); races-e-m: its twin, the double mutant installed in
# session 2 only. Both DRY-RUN ONLY (a committing session runs on the dry-run database only).
STAGES = ['fixtures', 'structure'] + [f'controls-{i}' for i in range(1, 8)] + [f'mutants-{i}' for i in range(1, 8)] \
    + ['races-e', 'races-e-m']

STAGE_UNITS = {
    'fixtures': ['FX1_new_writer_link_id_differs'],
    'structure': ['ST1_postcheck_passes', 'ST2_retired_tables_named_by_the_three_readers_only',
                  'ST3_cross_table_keys_present_and_validated'],
    'controls-1': ['R1_turn_off', 'R2_daily_purge', 'R2b_purge_keeps_message_with_other_live_link'],
    'controls-2': ['R3_delete_for_good', 'R4_account_deletion'],
    'controls-3': ['R5_soft_remove_restore_table_half', 'R6_erase_claim_live', 'R6b_erase_blobs_fence_message_files',
                   'R6c_erase_scrub_one_computer', 'R7_orphan_sweep', 'R7n1_links_without_live_message_inverted',
                   'R7n2_links_to_missing_deal_inverted', 'R7n3_files_of_gone_message_inverted',
                   'R7n4_unfenced_unreferenced_blobs_inverted', 'R7n5_live_linkless_scope_none_inverted',
                   'R7n6_retired_tables_rows_inverted'],
    'controls-4': ['R9_unlink_tombstone', 'CI1_scope_all_message_kept_orphan_half', 'CI2_message_scope_all_people_refused',
                   'CI2b_settings_writer_paths_green', 'CI5_upsert_files_feature_off', 'CT1_todo_tables_fingerprint_and_purge',
                   'S3_retired_tables_refuse_writes'],
    # controls-5: M1 applied once in the fixture (the committed text), rolled back by the rollback part
    'controls-5': ['CC1_counts_per_owner', 'CC2_content_hashes_per_owner', 'CC3_ids_and_read_log', 'CD2_list_install_rows_after_conversion',
                   'M0_zero_link_message_converted', 'CT1c_todo_tables_catalogue_unchanged_by_m1'],
    # controls-7: the apply or rollback INSIDE a unit (CC4 round trip; CC5 and CC6 expect the apply to refuse). Split from
    # controls-5 (its estimate with M0 and CT1c was 15,300 ms, over the 15,000 ms budget) and NOT WRITTEN: no kit slot lets
    # a unit EXECUTE the migration or rollback text (U1 reads the conversion's RETURN, the database-wide rule reads the
    # erase claim's re-creation); a reviewer question (handover-phase-a.md).
    'controls-7': ['CC4_apply_rollback_compare', 'CC5_content_mismatch_refused', 'CC6_removed_copy_divergence_refuses'],
    'controls-6': ['SEND2_second_send_refused_23505', 'RBRA_rollback_then_reapply'],
    'mutants-1': ['R1m_explicit_message_delete_dropped', 'R2m_orphans_call_dropped_from_purge', 'R2bm_orphan_helper_without_other_link_test'],
    # R6m (MUTANT_RULINGS): equivalent, recorded (no stage)
    'mutants-2': ['R4m_owner_key_removed_from_messages', 'R6bm_fence_checks_deal_files'],
    'mutants-3': ['R6cm_scrub_finds_computer_through_deal', 'R9m_tombstone_without_orphan_call'],
    'mutants-4': ['CI2m_scope_gate_trigger_dropped', 'CI2bm_gate_checks_old_on_insert', 'S3m_refusing_trigger_dropped_messages',
                  'S3m_refusing_trigger_dropped_files'],
    'mutants-5': ['CC2m_representative_removed_row', 'CC3m_links_given_new_ids', 'CC4m_reverse_keeps_content_on_removed_links',
                  'CD2m_list_install_rows_left_at_130000'],
    'mutants-6': ['CT1m_todo_history_delete_dropped', 'PCm_fourth_function_names_retired_table'],
    'mutants-7': ['CC2m2_representative_removed_assert_neutered', 'CC3m2_links_new_ids_assert_neutered'],
    'races-e': ['R8e_tombstone_vs_upsert_other_link'],
    'races-e-m': ['R8em2_tombstone_and_orphan_locks_dropped'],
    'static': ['FKL_cross_table_keys_last', 'FKLm_inline_references_red', 'CI1m_writer_copies_scope_reason_red',
               'GR1_new_functions_revoked_then_granted'],
}

# Stages that are DRY-RUN DATABASE ONLY by ruling, whatever they contain (ruling D f): every mutants stage, controls-6.
# gen.py adds every stage holding a drops_trigger unit or a body literal above 200,000 characters.
# controls-5 (in-call rollback and re-apply of M1): coordinator rulings 2026-12-03. The race pairs: ruling "K1 at 662c5646c" 1.
DRY_RUN_ONLY_BY_RULING = {'controls-5', 'controls-6', 'controls-7', *[f'mutants-{i}' for i in range(1, 8)], 'races-e', 'races-e-m'}

# Units that call the database-wide erase claim. Each first counts other owners' rows the claim could act on (a number
# only) and does not call it unless the count is 0 (coordinator ruling on controls-3). The count mirrors the claim's
# selection of M1's own claim body (pinned below).
DBWIDE_CALLS = {
    'R6_erase_claim_live': 'cloud_blob_erase_claim',
    'R6b_erase_blobs_fence_message_files': 'cloud_blob_erase_claim',
    'R6bm_fence_checks_deal_files': 'cloud_blob_erase_claim',   # its control R6b calls the claim, under the mutant
}
DBWIDE_COUNT_SQL = {
    'cloud_blob_erase_claim': (
        "(SELECT count(*) FROM public.cloud_messages m WHERE m.removed_at < now() - interval '24 hours' AND m.owner_user_id <> ALL (fx_owners))"
        " + (SELECT count(*) FROM public.cloud_message_links l WHERE l.removed_at < now() - interval '24 hours' AND l.owner_user_id <> ALL (fx_owners))"
        " + (SELECT count(*) FROM public.cloud_message_files f WHERE f.removed_at < now() - interval '24 hours' AND f.owner_user_id <> ALL (fx_owners))"
        " + (SELECT count(*) FROM public.cloud_blobs b WHERE b.owner_user_id <> ALL (fx_owners)"
        " AND NOT EXISTS (SELECT 1 FROM public.cloud_message_files f WHERE f.blob_id = b.id)"
        " AND (b.purge_requested_at IS NOT NULL OR greatest(b.created_at, coalesce(b.uploaded_at, b.created_at)) < now() - interval '24 hours'))"
        " + (SELECT count(*) FROM storage.objects o WHERE o.bucket_id = 'cloud-deal-files' AND o.created_at < now() - interval '24 hours'"
        " AND NOT EXISTS (SELECT 1 FROM public.cloud_blobs b WHERE b.storage_path = o.name))"),
}

# D3: the md5 of the claim body the count above was derived from: M1's own claim body (migration.py NEW_CLAIM: messages,
# links and files removed more than 24 h ago; blobs no file row references, fenced or older than 24 h; objects with no
# blob row). gen.py check fails when the claim body M1 deploys has another md5: the count and this pin change together.
DBWIDE_SOURCE_MD5 = {'cloud_blob_erase_claim': '3ddf2b6857085524aca99bbc2ee5a7b6'}

# Units that call a deployed function which catches 57014 (gen.py derives that list from the migrations): none in M1.
CALLS_TRAPPING = {}

# What each stage may lock (until its final RAISE), in words, for the README and the file header. Durations are
# measured on the dry-run database (k.R4.2); none is measured yet.
LOCKS = {
    'reads': 'ACCESS SHARE on the relations it reads (the guard\'s, the catalogue, the ledger)',
    'fixture_rows': 'ROW EXCLUSIVE on the tables it inserts its own fixture rows into, and row locks on those rows only',
    'erase': 'as fixture rows, plus the row locks the erase functions take (FOR UPDATE SKIP LOCKED on claimable rows)',
    'apply': 'the M1 apply and rollback locks (k.R4.2: ACCESS EXCLUSIVE on cloud_autosave_settings and the new tables, SHARE ROW EXCLUSIVE on auth.users, cloud_deals, cloud_blobs and the retired tables)',
    'pg_proc': 'the pg_proc rows of the functions it re-creates',
    'trigger_drop': 'ACCESS EXCLUSIVE on the table whose trigger a mutant drops',
    'race_pair': ('session 1 holds the message row M (and the switch row, E and E\'s new link) until it sees session 2 blocked '
                  'on M, at most 15 s after its upsert, then COMMITS; session 2 waits on M under lock_timeout 20s; each pair on '
                  'its own copy of the race rows (dry-run database only)'),
}
STAGE_LOCKS = {
    'fixtures': ['reads', 'fixture_rows'],
    'structure': ['reads'],
    'controls-1': ['reads', 'fixture_rows'],
    'controls-2': ['reads', 'fixture_rows'],
    'controls-3': ['reads', 'fixture_rows', 'erase'],
    'controls-4': ['reads', 'fixture_rows'],
    'controls-5': ['reads', 'fixture_rows', 'apply', 'pg_proc'],
    'controls-6': ['reads', 'fixture_rows', 'apply', 'pg_proc'],
    'controls-7': ['reads', 'fixture_rows', 'apply', 'pg_proc'],
    **{f'mutants-{i}': ['reads', 'fixture_rows', 'pg_proc'] for i in (1, 2, 3, 6)},
    'mutants-4': ['reads', 'fixture_rows', 'pg_proc', 'trigger_drop'],
    'mutants-5': ['reads', 'fixture_rows', 'apply', 'pg_proc'],
    'mutants-7': ['reads', 'fixture_rows', 'apply', 'pg_proc'],
    'races-e': ['reads', 'race_pair'],
    'races-e-m': ['reads', 'race_pair', 'pg_proc'],
}

# Measured dry-run time of each stage in ms (ruling F reads it; check enforces the 15 s budget on the estimate). Filled
# from the dry-run database as each stage gets its real units. DRY-RUN ONLY stages are recorded here too (their sent
# text equals the stage file, so the measured-text rule also holds their bytes).
MEASURED_MS = {
    # dry-run database with M1 committed (migration md5 215c37e4e8a0b3a787fd7d6f7294264a); stage time t_start..t_end of the
    # result; each entry was taken at the stage file whose substituted text has the sent md5 given
    'structure': (75, '2026-12-03T22:49:00Z\t1.0s\tMad/scratchpad/4271/k1/nas/k1c-structure.sql\trepo 95d917281fe75ebcc12b8da6ecc72c4a\tsent c365e2241166dfb31b98fc3ba37e4ea4\tkt-sql: HTTP 400\tk1c-structure', 'c365e2241166dfb31b98fc3ba37e4ea4'),
    # window D1, 2026-12-04 (M1 committed, M2 absent): re-sends D1-1..D1-5 and the D1 mutant stages D1-9..D1-13, each read OK with gen.py report; replaces the earlier k1c entries of the same stages
    'fixtures': (108, '2026-12-04T05:55:51Z\t0.9s\tMad/scratchpad/4271/k1/nas/d1-1-fixtures.sent.sql\trepo 3414cf0a\tsent e983da579db86330861cb6316f8ee894\tkt-sql: HTTP 400\td1-1-fixtures\trepo 3414cf0a9bc3bbc4a489f12bfb470724\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', 'e983da579db86330861cb6316f8ee894'),
    'controls-1': (166, '2026-12-04T05:55:56Z\t0.9s\tMad/scratchpad/4271/k1/nas/d1-2-controls-1.sent.sql\trepo 89b934e5\tsent 9181dbe6ad26119f324f89cad1906cf6\tkt-sql: HTTP 400\td1-2-controls-1\trepo 89b934e5fcf1e17aad16c144443426bf\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', '9181dbe6ad26119f324f89cad1906cf6'),
    'controls-2': (209, '2026-12-04T05:55:57Z\t0.8s\tMad/scratchpad/4271/k1/nas/d1-3-controls-2.sent.sql\trepo 94980849\tsent 8844485f732d2e94edfcefb8a37fe647\tkt-sql: HTTP 400\td1-3-controls-2\trepo 9498084997a4fa4e693e23fb25b0e774\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', '8844485f732d2e94edfcefb8a37fe647'),
    'controls-3': (145, '2026-12-04T05:56:04Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-4-controls-3.sent.sql\trepo 6028f974\tsent ce5491ba7f42efc41fcc303ae6ccdf65\tkt-sql: HTTP 400\td1-4-controls-3\trepo 6028f974928eaaa0f15f9b9b64a5de35\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', 'ce5491ba7f42efc41fcc303ae6ccdf65'),
    'controls-4': (163, '2026-12-04T05:56:11Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-5-controls-4.sent.sql\trepo 4c3f5824\tsent 0617253a8097d1f618dfa16aab01c263\tkt-sql: HTTP 400\td1-5-controls-4\trepo 4c3f5824e9f797dc4b8341a46edea927\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', '0617253a8097d1f618dfa16aab01c263'),
    'mutants-1': (129, '2026-12-04T05:56:28Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-9-mutants-1.sent.sql\trepo -\tsent fe25ff2de094e2fad69f9652eb5a2f48\tkt-sql: HTTP 400\td1-9-mutants-1\trepo fe25ff2de094e2fad69f9652eb5a2f48\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', 'fe25ff2de094e2fad69f9652eb5a2f48'),
    'mutants-2': (116, '2026-12-04T05:56:29Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-10-mutants-2.sent.sql\trepo -\tsent c57c665f484afdc469d717635812b699\tkt-sql: HTTP 400\td1-10-mutants-2\trepo c57c665f484afdc469d717635812b699\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', 'c57c665f484afdc469d717635812b699'),
    'mutants-3': (112, '2026-12-04T05:56:30Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-11-mutants-3.sent.sql\trepo -\tsent 0353485c256d4252b67f4588f321b26e\tkt-sql: HTTP 400\td1-11-mutants-3\trepo 0353485c256d4252b67f4588f321b26e\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', '0353485c256d4252b67f4588f321b26e'),
    'mutants-4': (111, '2026-12-04T05:56:30Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-12-mutants-4.sent.sql\trepo -\tsent 8f61fd4759d3d488dcdc4a01d2de6d3d\tkt-sql: HTTP 400\td1-12-mutants-4\trepo 8f61fd4759d3d488dcdc4a01d2de6d3d\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', '8f61fd4759d3d488dcdc4a01d2de6d3d'),
    'mutants-6': (134, '2026-12-04T05:56:31Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-13-mutants-6.sent.sql\trepo -\tsent d83e26630c5f61dfcebe0c8511fbde76\tkt-sql: HTTP 400\td1-13-mutants-6\trepo d83e26630c5f61dfcebe0c8511fbde76\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', 'd83e26630c5f61dfcebe0c8511fbde76'),
    # phase A, 2026-12-04 (pre-M1 layout; M1 applied inside the call): A-1 (after the fixture fix 429d5694c), A-3, A-4, each read OK with gen.py report
    'controls-5': (530, '2026-12-04T10:33:35Z\t1.7s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-controls-5.sql\trepo 5b0801aa1dcd190bf5a738d71e7712a1\tsent 5b0801aa1dcd190bf5a738d71e7712a1\tkt-sql: HTTP 400\ta-1b-controls-5', '5b0801aa1dcd190bf5a738d71e7712a1'),
    'controls-7': (470, '2026-12-04T10:34:11Z\t2.5s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-controls-7.sql\trepo cc0429abd60f989bef5f7a6e56a94493\tsent cc0429abd60f989bef5f7a6e56a94493\tkt-sql: HTTP 400\ta-3-controls-7', 'cc0429abd60f989bef5f7a6e56a94493'),
    'mutants-5': (688, '2026-12-04T10:34:25Z\t1.8s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-mutants-5.sql\trepo e253af265a4e751b08e18ac2317b95ec\tsent e253af265a4e751b08e18ac2317b95ec\tkt-sql: HTTP 400\ta-4-mutants-5', 'e253af265a4e751b08e18ac2317b95ec'),
    # A-2 (after SEND2 956f188a6), read OK with gen.py report
    'controls-6': (526, '2026-12-04T13:14:45Z\t2.2s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-controls-6.sql\trepo 94e7c2c472a346368e322e614b250fef\tsent 94e7c2c472a346368e322e614b250fef\tkt-sql: HTTP 400\ta-2-controls-6', '94e7c2c472a346368e322e614b250fef'),
    # A-5 (mutants-7 at de2bfe0b1), read OK with gen.py report (CC2m2, CC3m2 CAUGHT by C-C2, C-C3)
    'mutants-7': (323, '2026-12-04T14:14:12Z\t2.2s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-mutants-7.sql\trepo 73d1c054044436d696a66c493a761276\tsent 73d1c054044436d696a66c493a761276\tkt-sql: HTTP 400\ta-5-mutants-7', '73d1c054044436d696a66c493a761276'),
}
MEASURED_FIXTURE_MS = {
    'structure': (31, '2026-12-03T22:49:00Z\t1.0s\tMad/scratchpad/4271/k1/nas/k1c-structure.sql\trepo 95d917281fe75ebcc12b8da6ecc72c4a\tsent c365e2241166dfb31b98fc3ba37e4ea4\tkt-sql: HTTP 400\tk1c-structure', 'c365e2241166dfb31b98fc3ba37e4ea4'),
    # window D1, 2026-12-04 (M1 committed, M2 absent): re-sends D1-1..D1-5 and the D1 mutant stages D1-9..D1-13, each read OK with gen.py report; replaces the earlier k1c entries of the same stages
    'fixtures': (93, '2026-12-04T05:55:51Z\t0.9s\tMad/scratchpad/4271/k1/nas/d1-1-fixtures.sent.sql\trepo 3414cf0a\tsent e983da579db86330861cb6316f8ee894\tkt-sql: HTTP 400\td1-1-fixtures\trepo 3414cf0a9bc3bbc4a489f12bfb470724\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', 'e983da579db86330861cb6316f8ee894'),
    'controls-1': (128, '2026-12-04T05:55:56Z\t0.9s\tMad/scratchpad/4271/k1/nas/d1-2-controls-1.sent.sql\trepo 89b934e5\tsent 9181dbe6ad26119f324f89cad1906cf6\tkt-sql: HTTP 400\td1-2-controls-1\trepo 89b934e5fcf1e17aad16c144443426bf\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', '9181dbe6ad26119f324f89cad1906cf6'),
    'controls-2': (149, '2026-12-04T05:55:57Z\t0.8s\tMad/scratchpad/4271/k1/nas/d1-3-controls-2.sent.sql\trepo 94980849\tsent 8844485f732d2e94edfcefb8a37fe647\tkt-sql: HTTP 400\td1-3-controls-2\trepo 9498084997a4fa4e693e23fb25b0e774\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', '8844485f732d2e94edfcefb8a37fe647'),
    'controls-3': (83, '2026-12-04T05:56:04Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-4-controls-3.sent.sql\trepo 6028f974\tsent ce5491ba7f42efc41fcc303ae6ccdf65\tkt-sql: HTTP 400\td1-4-controls-3\trepo 6028f974928eaaa0f15f9b9b64a5de35\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', 'ce5491ba7f42efc41fcc303ae6ccdf65'),
    'controls-4': (112, '2026-12-04T05:56:11Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-5-controls-4.sent.sql\trepo 4c3f5824\tsent 0617253a8097d1f618dfa16aab01c263\tkt-sql: HTTP 400\td1-5-controls-4\trepo 4c3f5824e9f797dc4b8341a46edea927\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', '0617253a8097d1f618dfa16aab01c263'),
    'mutants-1': (91, '2026-12-04T05:56:28Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-9-mutants-1.sent.sql\trepo -\tsent fe25ff2de094e2fad69f9652eb5a2f48\tkt-sql: HTTP 400\td1-9-mutants-1\trepo fe25ff2de094e2fad69f9652eb5a2f48\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', 'fe25ff2de094e2fad69f9652eb5a2f48'),
    'mutants-2': (76, '2026-12-04T05:56:29Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-10-mutants-2.sent.sql\trepo -\tsent c57c665f484afdc469d717635812b699\tkt-sql: HTTP 400\td1-10-mutants-2\trepo c57c665f484afdc469d717635812b699\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', 'c57c665f484afdc469d717635812b699'),
    'mutants-3': (79, '2026-12-04T05:56:30Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-11-mutants-3.sent.sql\trepo -\tsent 0353485c256d4252b67f4588f321b26e\tkt-sql: HTTP 400\td1-11-mutants-3\trepo 0353485c256d4252b67f4588f321b26e\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', '0353485c256d4252b67f4588f321b26e'),
    'mutants-4': (87, '2026-12-04T05:56:30Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-12-mutants-4.sent.sql\trepo -\tsent 8f61fd4759d3d488dcdc4a01d2de6d3d\tkt-sql: HTTP 400\td1-12-mutants-4\trepo 8f61fd4759d3d488dcdc4a01d2de6d3d\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', '8f61fd4759d3d488dcdc4a01d2de6d3d'),
    'mutants-6': (104, '2026-12-04T05:56:31Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-13-mutants-6.sent.sql\trepo -\tsent d83e26630c5f61dfcebe0c8511fbde76\tkt-sql: HTTP 400\td1-13-mutants-6\trepo d83e26630c5f61dfcebe0c8511fbde76\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', 'd83e26630c5f61dfcebe0c8511fbde76'),
    # phase A, 2026-12-04 (pre-M1 layout; M1 applied inside the call): A-1 (after the fixture fix 429d5694c), A-3, A-4, each read OK with gen.py report
    'controls-5': (414, '2026-12-04T10:33:35Z\t1.7s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-controls-5.sql\trepo 5b0801aa1dcd190bf5a738d71e7712a1\tsent 5b0801aa1dcd190bf5a738d71e7712a1\tkt-sql: HTTP 400\ta-1b-controls-5', '5b0801aa1dcd190bf5a738d71e7712a1'),
    'controls-7': (188, '2026-12-04T10:34:11Z\t2.5s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-controls-7.sql\trepo cc0429abd60f989bef5f7a6e56a94493\tsent cc0429abd60f989bef5f7a6e56a94493\tkt-sql: HTTP 400\ta-3-controls-7', 'cc0429abd60f989bef5f7a6e56a94493'),
    'mutants-5': (124, '2026-12-04T10:34:25Z\t1.8s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-mutants-5.sql\trepo e253af265a4e751b08e18ac2317b95ec\tsent e253af265a4e751b08e18ac2317b95ec\tkt-sql: HTTP 400\ta-4-mutants-5', 'e253af265a4e751b08e18ac2317b95ec'),
    # A-2 (after SEND2 956f188a6), read OK with gen.py report
    'controls-6': (197, '2026-12-04T13:14:45Z\t2.2s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-controls-6.sql\trepo 94e7c2c472a346368e322e614b250fef\tsent 94e7c2c472a346368e322e614b250fef\tkt-sql: HTTP 400\ta-2-controls-6', '94e7c2c472a346368e322e614b250fef'),
    # A-5 (mutants-7 at de2bfe0b1), read OK with gen.py report (CC2m2, CC3m2 CAUGHT by C-C2, C-C3)
    'mutants-7': (136, '2026-12-04T14:14:12Z\t2.2s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-mutants-7.sql\trepo 73d1c054044436d696a66c493a761276\tsent 73d1c054044436d696a66c493a761276\tkt-sql: HTTP 400\ta-5-mutants-7', '73d1c054044436d696a66c493a761276'),
}

# Why each DRY-RUN ONLY stage is (the README's stage sentences are generated from these and the stage table)
DRY_RUN_REASONS = {
    'controls-5': 'in-call rollback and re-apply of M1 (coordinator ruling)',
    'controls-6': 'second send, rollback and re-apply inside the call (ruling D)',
    'controls-7': 'M1 applied and rolled back inside its units (split from controls-5)',
    **{f'mutants-{i}': 'every mutants stage (ruling D)' for i in range(1, 8)},
    'races-e': 'session 1 commits (ruling "K1 at 662c5646c" 1)',
    'races-e-m': 'session 1 commits; the twin\'s double mutant in session 2 (ruling "K1 at 662c5646c" 1)',
}
# Hosted-bound stages measured over 3,000 ms on the dry-run database that cannot be split, with the reason (none)
UNSPLITTABLE = {}

# Mutants ruled by the reviewer (m1-sr-review.md "## K1 hosted-bound stages at e47f0deac", section 3). Recorded, not
# counted as caught: status 'race' = must be run against its race in phase A; 'equivalent' = no reachable state separates
# it from the deployed body. Each stays in its stage in STAGE_UNITS; the stage that runs it reads this entry.
MUTANT_RULINGS = {
    'R6m_cut_dropped_inside_delete': (
        'equivalent (structural, no stage; ruling "K1 at 662c5646c" 1 R8a)', 'the erase claim selects its candidates with '
        '`WHERE m.removed_at < v_cut ... FOR UPDATE SKIP LOCKED` (M1:851-854) and keeps those locks to its DELETE (:871): a held '
        'row is skipped, a row revived and committed after the snapshot is re-checked at lock time (EvalPlanQual on the newest '
        'version), and nobody can change a row the claim holds between selection and DELETE, so the re-check inside the DELETE is '
        'redundant. The md5 pin on cloud_blob_erase_claim (post-check :1192; production post-check) turns red on any edit of it.'),
    'R8bm_messages_locked_before_deal': (
        'equivalent (structural, no stage; ruling "K1 at 662c5646c" 1 R8b)', 'the upsert accepts only a live deal (`removed_at IS NULL` '
        'in the same statement as `FOR NO KEY UPDATE`, M1:366-370); the purge acts only on a removed deal (`not_removed` :744 after '
        'its `FOR UPDATE` :742); the only transition is the soft delete, which takes the deal FOR UPDATE (:714-716). An upsert '
        'against a removed deal answers not_found without waiting, so messages locked before the deal cannot deadlock here.'),
    'R8cm_no_settings_lock': (
        'equivalent for safety (structural, no stage; ruling "K1 at 662c5646c" 1 R8c)', 'the turn-off deletes in separate statements '
        '(settings FOR UPDATE :641, cloud_deals :681, cloud_messages :682, each a fresh snapshot); the upsert locks its deal (:366-370) '
        'before its first message write (:383). Without the settings FOR SHARE (:353) both orders still leave nothing of the owner; '
        'the lock only decides which refusal string the waiting upsert returns (not_entitled instead of not_found).'),
    'CT1m_todo_history_delete_dropped': ('equivalent', 'g C-T1 mutant (ruled equivalent, MUTANT_RULINGS)', 'M', ()),
    'PCm_fourth_function_names_retired_table': ('mutant', 'b.1 Post-check; task plan K1', 'S', ()),
    'S3m_refusing_trigger_dropped_messages': ('mutant', 'k.R4.2 refusing triggers mutants', 'M', ('drops_trigger', 'table_lock')),
    'S3m_refusing_trigger_dropped_files': ('mutant', 'k.R4.2 refusing triggers mutants', 'M', ('drops_trigger', 'table_lock')),
    # static: run by gen.py check and message-layout-4271.test.ts on the migration text (no database)
    'FKL_cross_table_keys_last': ('static', 'b.1 structure check (Rev 5)', 'S', ()),
    'FKLm_inline_references_red': ('static', 'b.1 structure check mutation (Rev 5)', 'S', ()),
    'CI1m_writer_copies_scope_reason_red': ('static', 'a.2 C-I1 mutant', 'S', ()),
    'GR1_new_functions_revoked_then_granted': ('static', 'task plan acceptance (REVOKE ALL ... GRANT listed roles)', 'S', ()),
}

# The negative control the generator adds to every mutants stage (not a planned id): a no-op whose proof must read false.
NEG = 'N0_noop'

# The stage calls, in the order they are listed and generated.
# races-e: the race R8e as a pair whose session 1 commits (plain); races-e-m: its twin, the double mutant installed in
# session 2 only. Both DRY-RUN ONLY (a committing session runs on the dry-run database only).
STAGES = ['fixtures', 'structure'] + [f'controls-{i}' for i in range(1, 8)] + [f'mutants-{i}' for i in range(1, 8)] \
    + ['races-e', 'races-e-m']

STAGE_UNITS = {
    'fixtures': ['FX1_new_writer_link_id_differs'],
    'structure': ['ST1_postcheck_passes', 'ST2_retired_tables_named_by_the_three_readers_only',
                  'ST3_cross_table_keys_present_and_validated'],
    'controls-1': ['R1_turn_off', 'R2_daily_purge', 'R2b_purge_keeps_message_with_other_live_link'],
    'controls-2': ['R3_delete_for_good', 'R4_account_deletion'],
    'controls-3': ['R5_soft_remove_restore_table_half', 'R6_erase_claim_live', 'R6b_erase_blobs_fence_message_files',
                   'R6c_erase_scrub_one_computer', 'R7_orphan_sweep', 'R7n1_links_without_live_message_inverted',
                   'R7n2_links_to_missing_deal_inverted', 'R7n3_files_of_gone_message_inverted',
                   'R7n4_unfenced_unreferenced_blobs_inverted', 'R7n5_live_linkless_scope_none_inverted',
                   'R7n6_retired_tables_rows_inverted'],
    'controls-4': ['R9_unlink_tombstone', 'CI1_scope_all_message_kept_orphan_half', 'CI2_message_scope_all_people_refused',
                   'CI2b_settings_writer_paths_green', 'CI5_upsert_files_feature_off', 'CT1_todo_tables_fingerprint_and_purge',
                   'S3_retired_tables_refuse_writes'],
    # controls-5: M1 applied once in the fixture (the committed text), rolled back by the rollback part
    'controls-5': ['CC1_counts_per_owner', 'CC2_content_hashes_per_owner', 'CC3_ids_and_read_log', 'CD2_list_install_rows_after_conversion',
                   'M0_zero_link_message_converted', 'CT1c_todo_tables_catalogue_unchanged_by_m1'],
    # controls-7: the apply or rollback INSIDE a unit (CC4 round trip; CC5 and CC6 expect the apply to refuse). Split from
    # controls-5 (its estimate with M0 and CT1c was 15,300 ms, over the 15,000 ms budget) and NOT WRITTEN: no kit slot lets
    # a unit EXECUTE the migration or rollback text (U1 reads the conversion's RETURN, the database-wide rule reads the
    # erase claim's re-creation); a reviewer question (handover-phase-a.md).
    'controls-7': ['CC4_apply_rollback_compare', 'CC5_content_mismatch_refused', 'CC6_removed_copy_divergence_refuses'],
    'controls-6': ['SEND2_second_send_refused_23505', 'RBRA_rollback_then_reapply'],
    'mutants-1': ['R1m_explicit_message_delete_dropped', 'R2m_orphans_call_dropped_from_purge', 'R2bm_orphan_helper_without_other_link_test'],
    # R6m (MUTANT_RULINGS): equivalent, recorded (no stage)
    'mutants-2': ['R4m_owner_key_removed_from_messages', 'R6bm_fence_checks_deal_files'],
    'mutants-3': ['R6cm_scrub_finds_computer_through_deal', 'R9m_tombstone_without_orphan_call'],
    'mutants-4': ['CI2m_scope_gate_trigger_dropped', 'CI2bm_gate_checks_old_on_insert', 'S3m_refusing_trigger_dropped_messages',
                  'S3m_refusing_trigger_dropped_files'],
    'mutants-5': ['CC2m_representative_removed_row', 'CC3m_links_given_new_ids', 'CC4m_reverse_keeps_content_on_removed_links',
                  'CD2m_list_install_rows_left_at_130000'],
    'mutants-6': ['CT1m_todo_history_delete_dropped', 'PCm_fourth_function_names_retired_table'],
    'mutants-7': ['CC2m2_representative_removed_assert_neutered', 'CC3m2_links_new_ids_assert_neutered'],
    'races-e': ['R8e_tombstone_vs_upsert_other_link'],
    'races-e-m': ['R8em2_tombstone_and_orphan_locks_dropped'],
    'static': ['FKL_cross_table_keys_last', 'FKLm_inline_references_red', 'CI1m_writer_copies_scope_reason_red',
               'GR1_new_functions_revoked_then_granted'],
}

# Stages that are DRY-RUN DATABASE ONLY by ruling, whatever they contain (ruling D f): every mutants stage, controls-6.
# gen.py adds every stage holding a drops_trigger unit or a body literal above 200,000 characters.
# controls-5 (in-call rollback and re-apply of M1): coordinator rulings 2026-12-03. The race pairs: ruling "K1 at 662c5646c" 1.
DRY_RUN_ONLY_BY_RULING = {'controls-5', 'controls-6', 'controls-7', *[f'mutants-{i}' for i in range(1, 8)], 'races-e', 'races-e-m'}

# Units that call the database-wide erase claim. Each first counts other owners' rows the claim could act on (a number
# only) and does not call it unless the count is 0 (coordinator ruling on controls-3). The count mirrors the claim's
# selection of M1's own claim body (pinned below).
DBWIDE_CALLS = {
    'R6_erase_claim_live': 'cloud_blob_erase_claim',
    'R6b_erase_blobs_fence_message_files': 'cloud_blob_erase_claim',
    'R6bm_fence_checks_deal_files': 'cloud_blob_erase_claim',   # its control R6b calls the claim, under the mutant
}
DBWIDE_COUNT_SQL = {
    'cloud_blob_erase_claim': (
        "(SELECT count(*) FROM public.cloud_messages m WHERE m.removed_at < now() - interval '24 hours' AND m.owner_user_id <> ALL (fx_owners))"
        " + (SELECT count(*) FROM public.cloud_message_links l WHERE l.removed_at < now() - interval '24 hours' AND l.owner_user_id <> ALL (fx_owners))"
        " + (SELECT count(*) FROM public.cloud_message_files f WHERE f.removed_at < now() - interval '24 hours' AND f.owner_user_id <> ALL (fx_owners))"
        " + (SELECT count(*) FROM public.cloud_blobs b WHERE b.owner_user_id <> ALL (fx_owners)"
        " AND NOT EXISTS (SELECT 1 FROM public.cloud_message_files f WHERE f.blob_id = b.id)"
        " AND (b.purge_requested_at IS NOT NULL OR greatest(b.created_at, coalesce(b.uploaded_at, b.created_at)) < now() - interval '24 hours'))"
        " + (SELECT count(*) FROM storage.objects o WHERE o.bucket_id = 'cloud-deal-files' AND o.created_at < now() - interval '24 hours'"
        " AND NOT EXISTS (SELECT 1 FROM public.cloud_blobs b WHERE b.storage_path = o.name))"),
}

# D3: the md5 of the claim body the count above was derived from: M1's own claim body (migration.py NEW_CLAIM: messages,
# links and files removed more than 24 h ago; blobs no file row references, fenced or older than 24 h; objects with no
# blob row). gen.py check fails when the claim body M1 deploys has another md5: the count and this pin change together.
DBWIDE_SOURCE_MD5 = {'cloud_blob_erase_claim': '3ddf2b6857085524aca99bbc2ee5a7b6'}

# Units that call a deployed function which catches 57014 (gen.py derives that list from the migrations): none in M1.
CALLS_TRAPPING = {}

# What each stage may lock (until its final RAISE), in words, for the README and the file header. Durations are
# measured on the dry-run database (k.R4.2); none is measured yet.
LOCKS = {
    'reads': 'ACCESS SHARE on the relations it reads (the guard\'s, the catalogue, the ledger)',
    'fixture_rows': 'ROW EXCLUSIVE on the tables it inserts its own fixture rows into, and row locks on those rows only',
    'erase': 'as fixture rows, plus the row locks the erase functions take (FOR UPDATE SKIP LOCKED on claimable rows)',
    'apply': 'the M1 apply and rollback locks (k.R4.2: ACCESS EXCLUSIVE on cloud_autosave_settings and the new tables, SHARE ROW EXCLUSIVE on auth.users, cloud_deals, cloud_blobs and the retired tables)',
    'pg_proc': 'the pg_proc rows of the functions it re-creates',
    'trigger_drop': 'ACCESS EXCLUSIVE on the table whose trigger a mutant drops',
    'race_pair': ('session 1 holds the message row M (and the switch row, E and E\'s new link) until it sees session 2 blocked '
                  'on M, at most 15 s after its upsert, then COMMITS; session 2 waits on M under lock_timeout 20s; each pair on '
                  'its own copy of the race rows (dry-run database only)'),
}
STAGE_LOCKS = {
    'fixtures': ['reads', 'fixture_rows'],
    'structure': ['reads'],
    'controls-1': ['reads', 'fixture_rows'],
    'controls-2': ['reads', 'fixture_rows'],
    'controls-3': ['reads', 'fixture_rows', 'erase'],
    'controls-4': ['reads', 'fixture_rows'],
    'controls-5': ['reads', 'fixture_rows', 'apply', 'pg_proc'],
    'controls-6': ['reads', 'fixture_rows', 'apply', 'pg_proc'],
    'controls-7': ['reads', 'fixture_rows', 'apply', 'pg_proc'],
    **{f'mutants-{i}': ['reads', 'fixture_rows', 'pg_proc'] for i in (1, 2, 3, 6)},
    'mutants-4': ['reads', 'fixture_rows', 'pg_proc', 'trigger_drop'],
    'mutants-5': ['reads', 'fixture_rows', 'apply', 'pg_proc'],
    'mutants-7': ['reads', 'fixture_rows', 'apply', 'pg_proc'],
    'races-e': ['reads', 'race_pair'],
    'races-e-m': ['reads', 'race_pair', 'pg_proc'],
}

# Measured dry-run time of each stage in ms (ruling F reads it; check enforces the 15 s budget on the estimate). Filled
# from the dry-run database as each stage gets its real units. DRY-RUN ONLY stages are recorded here too (their sent
# text equals the stage file, so the measured-text rule also holds their bytes).
MEASURED_MS = {
    # dry-run database with M1 committed (migration md5 215c37e4e8a0b3a787fd7d6f7294264a); stage time t_start..t_end of the
    # result; each entry was taken at the stage file whose substituted text has the sent md5 given
    'structure': (75, '2026-12-03T22:49:00Z\t1.0s\tMad/scratchpad/4271/k1/nas/k1c-structure.sql\trepo 95d917281fe75ebcc12b8da6ecc72c4a\tsent c365e2241166dfb31b98fc3ba37e4ea4\tkt-sql: HTTP 400\tk1c-structure', 'c365e2241166dfb31b98fc3ba37e4ea4'),
    # window D1, 2026-12-04 (M1 committed, M2 absent): re-sends D1-1..D1-5 and the D1 mutant stages D1-9..D1-13, each read OK with gen.py report; replaces the earlier k1c entries of the same stages
    'fixtures': (108, '2026-12-04T05:55:51Z\t0.9s\tMad/scratchpad/4271/k1/nas/d1-1-fixtures.sent.sql\trepo 3414cf0a\tsent e983da579db86330861cb6316f8ee894\tkt-sql: HTTP 400\td1-1-fixtures\trepo 3414cf0a9bc3bbc4a489f12bfb470724\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', 'e983da579db86330861cb6316f8ee894'),
    'controls-1': (166, '2026-12-04T05:55:56Z\t0.9s\tMad/scratchpad/4271/k1/nas/d1-2-controls-1.sent.sql\trepo 89b934e5\tsent 9181dbe6ad26119f324f89cad1906cf6\tkt-sql: HTTP 400\td1-2-controls-1\trepo 89b934e5fcf1e17aad16c144443426bf\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', '9181dbe6ad26119f324f89cad1906cf6'),
    'controls-2': (209, '2026-12-04T05:55:57Z\t0.8s\tMad/scratchpad/4271/k1/nas/d1-3-controls-2.sent.sql\trepo 94980849\tsent 8844485f732d2e94edfcefb8a37fe647\tkt-sql: HTTP 400\td1-3-controls-2\trepo 9498084997a4fa4e693e23fb25b0e774\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', '8844485f732d2e94edfcefb8a37fe647'),
    'controls-3': (145, '2026-12-04T05:56:04Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-4-controls-3.sent.sql\trepo 6028f974\tsent ce5491ba7f42efc41fcc303ae6ccdf65\tkt-sql: HTTP 400\td1-4-controls-3\trepo 6028f974928eaaa0f15f9b9b64a5de35\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', 'ce5491ba7f42efc41fcc303ae6ccdf65'),
    'controls-4': (163, '2026-12-04T05:56:11Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-5-controls-4.sent.sql\trepo 4c3f5824\tsent 0617253a8097d1f618dfa16aab01c263\tkt-sql: HTTP 400\td1-5-controls-4\trepo 4c3f5824e9f797dc4b8341a46edea927\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', '0617253a8097d1f618dfa16aab01c263'),
    'mutants-1': (129, '2026-12-04T05:56:28Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-9-mutants-1.sent.sql\trepo -\tsent fe25ff2de094e2fad69f9652eb5a2f48\tkt-sql: HTTP 400\td1-9-mutants-1\trepo fe25ff2de094e2fad69f9652eb5a2f48\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', 'fe25ff2de094e2fad69f9652eb5a2f48'),
    'mutants-2': (116, '2026-12-04T05:56:29Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-10-mutants-2.sent.sql\trepo -\tsent c57c665f484afdc469d717635812b699\tkt-sql: HTTP 400\td1-10-mutants-2\trepo c57c665f484afdc469d717635812b699\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', 'c57c665f484afdc469d717635812b699'),
    'mutants-3': (112, '2026-12-04T05:56:30Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-11-mutants-3.sent.sql\trepo -\tsent 0353485c256d4252b67f4588f321b26e\tkt-sql: HTTP 400\td1-11-mutants-3\trepo 0353485c256d4252b67f4588f321b26e\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', '0353485c256d4252b67f4588f321b26e'),
    'mutants-4': (111, '2026-12-04T05:56:30Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-12-mutants-4.sent.sql\trepo -\tsent 8f61fd4759d3d488dcdc4a01d2de6d3d\tkt-sql: HTTP 400\td1-12-mutants-4\trepo 8f61fd4759d3d488dcdc4a01d2de6d3d\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', '8f61fd4759d3d488dcdc4a01d2de6d3d'),
    'mutants-6': (134, '2026-12-04T05:56:31Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-13-mutants-6.sent.sql\trepo -\tsent d83e26630c5f61dfcebe0c8511fbde76\tkt-sql: HTTP 400\td1-13-mutants-6\trepo d83e26630c5f61dfcebe0c8511fbde76\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', 'd83e26630c5f61dfcebe0c8511fbde76'),
    # phase A, 2026-12-04 (pre-M1 layout; M1 applied inside the call): A-1 (after the fixture fix 429d5694c), A-3, A-4, each read OK with gen.py report
    'controls-5': (530, '2026-12-04T10:33:35Z\t1.7s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-controls-5.sql\trepo 5b0801aa1dcd190bf5a738d71e7712a1\tsent 5b0801aa1dcd190bf5a738d71e7712a1\tkt-sql: HTTP 400\ta-1b-controls-5', '5b0801aa1dcd190bf5a738d71e7712a1'),
    'controls-7': (470, '2026-12-04T10:34:11Z\t2.5s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-controls-7.sql\trepo cc0429abd60f989bef5f7a6e56a94493\tsent cc0429abd60f989bef5f7a6e56a94493\tkt-sql: HTTP 400\ta-3-controls-7', 'cc0429abd60f989bef5f7a6e56a94493'),
    'mutants-5': (688, '2026-12-04T10:34:25Z\t1.8s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-mutants-5.sql\trepo e253af265a4e751b08e18ac2317b95ec\tsent e253af265a4e751b08e18ac2317b95ec\tkt-sql: HTTP 400\ta-4-mutants-5', 'e253af265a4e751b08e18ac2317b95ec'),
    # A-2 (after SEND2 956f188a6), read OK with gen.py report
    'controls-6': (526, '2026-12-04T13:14:45Z\t2.2s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-controls-6.sql\trepo 94e7c2c472a346368e322e614b250fef\tsent 94e7c2c472a346368e322e614b250fef\tkt-sql: HTTP 400\ta-2-controls-6', '94e7c2c472a346368e322e614b250fef'),
    # A-5 (mutants-7 at de2bfe0b1), read OK with gen.py report (CC2m2, CC3m2 CAUGHT by C-C2, C-C3)
    'mutants-7': (323, '2026-12-04T14:14:12Z\t2.2s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-mutants-7.sql\trepo 73d1c054044436d696a66c493a761276\tsent 73d1c054044436d696a66c493a761276\tkt-sql: HTTP 400\ta-5-mutants-7', '73d1c054044436d696a66c493a761276'),
}
MEASURED_FIXTURE_MS = {
    'structure': (31, '2026-12-03T22:49:00Z\t1.0s\tMad/scratchpad/4271/k1/nas/k1c-structure.sql\trepo 95d917281fe75ebcc12b8da6ecc72c4a\tsent c365e2241166dfb31b98fc3ba37e4ea4\tkt-sql: HTTP 400\tk1c-structure', 'c365e2241166dfb31b98fc3ba37e4ea4'),
    # window D1, 2026-12-04 (M1 committed, M2 absent): re-sends D1-1..D1-5 and the D1 mutant stages D1-9..D1-13, each read OK with gen.py report; replaces the earlier k1c entries of the same stages
    'fixtures': (93, '2026-12-04T05:55:51Z\t0.9s\tMad/scratchpad/4271/k1/nas/d1-1-fixtures.sent.sql\trepo 3414cf0a\tsent e983da579db86330861cb6316f8ee894\tkt-sql: HTTP 400\td1-1-fixtures\trepo 3414cf0a9bc3bbc4a489f12bfb470724\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', 'e983da579db86330861cb6316f8ee894'),
    'controls-1': (128, '2026-12-04T05:55:56Z\t0.9s\tMad/scratchpad/4271/k1/nas/d1-2-controls-1.sent.sql\trepo 89b934e5\tsent 9181dbe6ad26119f324f89cad1906cf6\tkt-sql: HTTP 400\td1-2-controls-1\trepo 89b934e5fcf1e17aad16c144443426bf\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', '9181dbe6ad26119f324f89cad1906cf6'),
    'controls-2': (149, '2026-12-04T05:55:57Z\t0.8s\tMad/scratchpad/4271/k1/nas/d1-3-controls-2.sent.sql\trepo 94980849\tsent 8844485f732d2e94edfcefb8a37fe647\tkt-sql: HTTP 400\td1-3-controls-2\trepo 9498084997a4fa4e693e23fb25b0e774\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', '8844485f732d2e94edfcefb8a37fe647'),
    'controls-3': (83, '2026-12-04T05:56:04Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-4-controls-3.sent.sql\trepo 6028f974\tsent ce5491ba7f42efc41fcc303ae6ccdf65\tkt-sql: HTTP 400\td1-4-controls-3\trepo 6028f974928eaaa0f15f9b9b64a5de35\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', 'ce5491ba7f42efc41fcc303ae6ccdf65'),
    'controls-4': (112, '2026-12-04T05:56:11Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-5-controls-4.sent.sql\trepo 4c3f5824\tsent 0617253a8097d1f618dfa16aab01c263\tkt-sql: HTTP 400\td1-5-controls-4\trepo 4c3f5824e9f797dc4b8341a46edea927\t(full repo md5 added by the engineer: the sent file with the marker substitution reversed; the calls.log line itself carries the short form)', '0617253a8097d1f618dfa16aab01c263'),
    'mutants-1': (91, '2026-12-04T05:56:28Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-9-mutants-1.sent.sql\trepo -\tsent fe25ff2de094e2fad69f9652eb5a2f48\tkt-sql: HTTP 400\td1-9-mutants-1\trepo fe25ff2de094e2fad69f9652eb5a2f48\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', 'fe25ff2de094e2fad69f9652eb5a2f48'),
    'mutants-2': (76, '2026-12-04T05:56:29Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-10-mutants-2.sent.sql\trepo -\tsent c57c665f484afdc469d717635812b699\tkt-sql: HTTP 400\td1-10-mutants-2\trepo c57c665f484afdc469d717635812b699\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', 'c57c665f484afdc469d717635812b699'),
    'mutants-3': (79, '2026-12-04T05:56:30Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-11-mutants-3.sent.sql\trepo -\tsent 0353485c256d4252b67f4588f321b26e\tkt-sql: HTTP 400\td1-11-mutants-3\trepo 0353485c256d4252b67f4588f321b26e\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', '0353485c256d4252b67f4588f321b26e'),
    'mutants-4': (87, '2026-12-04T05:56:30Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-12-mutants-4.sent.sql\trepo -\tsent 8f61fd4759d3d488dcdc4a01d2de6d3d\tkt-sql: HTTP 400\td1-12-mutants-4\trepo 8f61fd4759d3d488dcdc4a01d2de6d3d\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', '8f61fd4759d3d488dcdc4a01d2de6d3d'),
    'mutants-6': (104, '2026-12-04T05:56:31Z\t0.7s\tMad/scratchpad/4271/k1/nas/d1-13-mutants-6.sent.sql\trepo -\tsent d83e26630c5f61dfcebe0c8511fbde76\tkt-sql: HTTP 400\td1-13-mutants-6\trepo d83e26630c5f61dfcebe0c8511fbde76\t(full repo md5 added by the engineer: equals the sent file (dry-run file sent unchanged); the calls.log line itself carries the short form)', 'd83e26630c5f61dfcebe0c8511fbde76'),
    # phase A, 2026-12-04 (pre-M1 layout; M1 applied inside the call): A-1 (after the fixture fix 429d5694c), A-3, A-4, each read OK with gen.py report
    'controls-5': (414, '2026-12-04T10:33:35Z\t1.7s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-controls-5.sql\trepo 5b0801aa1dcd190bf5a738d71e7712a1\tsent 5b0801aa1dcd190bf5a738d71e7712a1\tkt-sql: HTTP 400\ta-1b-controls-5', '5b0801aa1dcd190bf5a738d71e7712a1'),
    'controls-7': (188, '2026-12-04T10:34:11Z\t2.5s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-controls-7.sql\trepo cc0429abd60f989bef5f7a6e56a94493\tsent cc0429abd60f989bef5f7a6e56a94493\tkt-sql: HTTP 400\ta-3-controls-7', 'cc0429abd60f989bef5f7a6e56a94493'),
    'mutants-5': (124, '2026-12-04T10:34:25Z\t1.8s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-mutants-5.sql\trepo e253af265a4e751b08e18ac2317b95ec\tsent e253af265a4e751b08e18ac2317b95ec\tkt-sql: HTTP 400\ta-4-mutants-5', 'e253af265a4e751b08e18ac2317b95ec'),
    # A-2 (after SEND2 956f188a6), read OK with gen.py report
    'controls-6': (197, '2026-12-04T13:14:45Z\t2.2s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-controls-6.sql\trepo 94e7c2c472a346368e322e614b250fef\tsent 94e7c2c472a346368e322e614b250fef\tkt-sql: HTTP 400\ta-2-controls-6', '94e7c2c472a346368e322e614b250fef'),
    # A-5 (mutants-7 at de2bfe0b1), read OK with gen.py report (CC2m2, CC3m2 CAUGHT by C-C2, C-C3)
    'mutants-7': (136, '2026-12-04T14:14:12Z\t2.2s\tMad-4272-k1/supabase/tests/backlog-4271-m1/harness-m1-mutants-7.sql\trepo 73d1c054044436d696a66c493a761276\tsent 73d1c054044436d696a66c493a761276\tkt-sql: HTTP 400\ta-5-mutants-7', '73d1c054044436d696a66c493a761276'),
}

# Why each DRY-RUN ONLY stage is (the README's stage sentences are generated from these and the stage table)
DRY_RUN_REASONS = {
    'controls-5': 'in-call rollback and re-apply of M1 (coordinator ruling)',
    'controls-6': 'second send, rollback and re-apply inside the call (ruling D)',
    'controls-7': 'M1 applied and rolled back inside its units (split from controls-5)',
    **{f'mutants-{i}': 'every mutants stage (ruling D)' for i in range(1, 8)},
    'races-e': 'session 1 commits (ruling "K1 at 662c5646c" 1)',
    'races-e-m': 'session 1 commits; the twin\'s double mutant in session 2 (ruling "K1 at 662c5646c" 1)',
}
# Hosted-bound stages measured over 3,000 ms on the dry-run database that cannot be split, with the reason (none)
UNSPLITTABLE = {}

# Mutants ruled by the reviewer (m1-sr-review.md "## K1 hosted-bound stages at e47f0deac", section 3). Recorded, not
# counted as caught: status 'race' = must be run against its race in phase A; 'equivalent' = no reachable state separates
# it from the deployed body. Each stays in its stage in STAGE_UNITS; the stage that runs it reads this entry.
MUTANT_RULINGS = {
    'R6m_cut_dropped_inside_delete': (
        'race (stage races-1-m)', 'the re-check inside the erase claim\'s message DELETE only matters when a row is revived between the '
                'selection and the DELETE, which one session cannot produce (k1c-controls-3-r6m: R6 stays PASS). Phase A runs '
                'race R8a with R6m installed (the same edit as R8am_recheck_dropped); if R8a cannot separate it either, it is '
                'recorded as "equivalent within one transaction, guards a concurrent revival" with that run as the evidence.'),
    'CT1m_todo_history_delete_dropped': (
        'equivalent (kind equivalent: run in mutants-6, PASS = CT1 passes under it)', 'cloud_todo_history_deal_fk is ON DELETE CASCADE (20261118110000:181), so the deal DELETE removes the '
                      'same rows (k1c-controls-4-ct1m: CT1 stays PASS). The explicit DELETE already exists in 20261118110000\'s '
                      'body and M1 carries it over (M1:754); it is harmless. M1 is not edited for it; it goes on the todo '
                      'server owner\'s cleanup list.'),
    'R6cm_scrub_finds_computer_through_deal': (
        'equivalent (kind equivalent: run in mutants-3, PASS = R6c passes under it)', 'no reachable state separates it: no migration updates source_install_id of a deal or a message; both '
                      'message INSERTs take the deal-gated computer (M1:368 /*INSTALL:messages*/); the conversion groups by the '
                      'deal\'s computer. A message\'s computer always equals its deals\' computer.'),
}

# The races of plan h.5 other than R8e, ruled by reading M1 (m1-sr-review.md "K1 at 662c5646c" 1): C = structural, the
# protection pinned by the body md5s of the post-check; D = not run, with the consequence in plain words. R8am and R8dm and
# their race stages are removed (no stage can separate them); R6m, R8bm and R8cm are equivalent (MUTANT_RULINGS).
RACE_RULINGS = {
    'R8a_relink_upsert_vs_erase_claim': (
        'C (upsert holds the message), D (claim holds it)',
        'first order: the claim selects FOR UPDATE SKIP LOCKED (:851-854), so a message the upsert holds is skipped and one revived '
        'after its snapshot is re-checked at lock time; pinned by the claim body md5. Second order not run: it needs a committing '
        'session that runs the database-wide claim. Traced: the waiting upsert (:398-403) re-inserts the message on a fresh snapshot '
        '(:428-430) and locks it (:431-432); were that path ever wrong, the link INSERT fails on cloud_message_id NOT NULL (:108), the '
        'call rolls back whole and the desktop retries: an error and a retry, not lost data.'),
    'R8b_upsert_link_vs_purge_deal': (
        'C (cannot occur as written)', 'the upsert takes only a live deal and the purge only a removed one; the soft delete between them '
        'takes the deal FOR UPDATE (:714-716, :366-370, :742-744). The nearby hazard (a message shared with a live deal while the other '
        'deal is purged) is R8e\'s mechanism on the shared orphan helper; its serial order is R2b.'),
    'R8c_upsert_vs_turn_off': (
        'C', 'both orders leave nothing of the owner (:641, :681-682 after :366-370); the settings lock (:353) changes only the refusal '
        'string. Serial orders: R1.'),
    'R8d_two_upserts_opposite_order': (
        'C, D (the twin not run)', 'every message lock of one call is taken in one statement in key order (:398-403) after the '
        'key-ordered INSERT (:383-392): a total order, no cycle. The twin needs four sessions and is not built for step 1. Were the '
        'order ever broken, PostgreSQL detects the deadlock within deadlock_timeout and aborts one call whole (40P01); the desktop '
        'retries: an error and a retry, not lost data.'),
}

# Window D2 results of the race pairs (filled after the holder's sends): {stage: {'a_md5', 'b_md5', 'a_call', 'b_call',
# 'verdict'}}. `check --pr` is red until each pair reads OK here at its files' md5s (the plain pair also needs its twin OK).
RACE_RESULTS = {}

# Stages whose text changed after their measurement (MEASURED_MS names the measured repo md5 in its calls.log line). Each is
# re-sent and re-measured in window D1 (nas-plan.md); plain check prints them as STALE and stays honest about it;
# check --pr is red while this is not empty. An entry whose text still equals its measured text is itself red.
RESEND_D1 = {}

# Composed dry-run sends (the runner's compose kind: a declared fragment, then the stage, in ONE call), each with the hand
# mutant that showed its silence is not blindness (m1-sr-review.md "K1 delta at 4e26dbf59" 1: D1-8 counts only if D1-8m
# reads NOT OK naming the touch). gen.py check is red when the fragment or the stage text no longer has the md5 recorded.
COMPOSED_RUNS = {
    'controls-3+dryrun-eligible-rows.sql': {
        'fragment': ('dryrun-eligible-rows.sql', 'c176ec316233d7e8fc7c7800da842146'),
        'stage': ('controls-3', '6028f974928eaaa0f15f9b9b64a5de35'),
        'call': '2026-12-04T06:47:35Z\t1.4s\tMad-4272-k1/supabase/tests/backlog-4271-m1/dryrun-eligible-rows.sql\trepo c176ec316233d7e8fc7c7800da842146\tsent 420a30fbb2e8a8626e273f935e648bd7\tkt-sql: HTTP 400\td1-8c-eligible-controls-3\tfragment c176ec316233d7e8fc7c7800da842146 stage 6028f974928eaaa0f15f9b9b64a5de35',
        'sent': '420a30fbb2e8a8626e273f935e648bd7',
        'ms': 281, 'fixture_ms': 201,
        'report': "OK controls-3: units=11 problems=0 (R6, R6b not called: other owners' rows 3; R6c PASS; no FR4263_TOUCHED)",
        'mutant': {
            'what': "scratch D1-8m: controls-3 + ONE statement in R5's unit, DELETE FROM public.cloud_messages WHERE owner_user_id = F2 (stage as sent 1806731b4e8769963071c80aabd9d337)",
            'call': '2026-12-04T06:47:51Z\t0.9s\tMad-4272-k1/supabase/tests/backlog-4271-m1/dryrun-eligible-rows.sql\trepo c176ec316233d7e8fc7c7800da842146\tsent b22c6fc5ddf7a462e8fd3cebb9abbd57\tkt-sql: HTTP 400\td1-8mc-eligible-controls-3-touch\tfragment c176ec316233d7e8fc7c7800da842146 stage 947d4bb780aa1d412e7530cd116a180c',
            'sent': 'b22c6fc5ddf7a462e8fd3cebb9abbd57',
            'report': 'NOT OK controls-3: units=11 problems=5 not_run=0',
            'touched': 'FR4263_TOUCHED public.cloud_messages DELETE x2, public.cloud_message_links DELETE x2, public.cloud_message_files DELETE x1 '
                       '(F2 has g1, g2, kg1, kg2 and one file row of g1; links and files go by ON DELETE CASCADE, migration :126-127, :153-154)',
        },
    },
}
