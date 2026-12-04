"""BACKLOG-4271 M1 harness: the mutant units of window D1 (m1-sr-review.md "K1 delta at dc8bc71f9", ruling 2). Each mutant
is installed inside its unit on COMMITTED M1 (a function body replaced by CREATE OR REPLACE, or a key or trigger dropped),
proven installed (the body's prosrc md5, or the object's absence), then the control it must turn red runs with the
control's own statements and condition, read out of the control's unit text (not retyped). Its answer is CAUGHT when the
condition is false, MISSED when it holds, NOT_INSTALLED when the install proof fails. Every edit is an exact-string
anchor that must match exactly once (build() raises otherwise). Loaded by gen.py, which passes the fixture module, the
migration module, the kit and the structure units."""
import hashlib
import re

md5 = lambda t: hashlib.md5(t.encode('utf-8')).hexdigest()
TAG = '$mut4271m1$'
M1_FILE = '20261203100000_backlog_4271_message_layout.sql'

# (mutant id, function, [(anchor, replacement)], its control, kind of install) -- function body mutants
FN_MUTANTS = [
    ('R1m_explicit_message_delete_dropped', 'set_my_cloud_autosave',
     [('DELETE FROM public.cloud_messages WHERE owner_user_id = v_uid;', 'PERFORM 1;')], 'R1_turn_off'),
    ('R2m_orphans_call_dropped_from_purge', '_cloud_todo_purge_deal',
     [('v_blobs := public._cloud_message_orphans(p_owner, v_msgs);', "v_blobs := '{}'::uuid[];")], 'R2_daily_purge'),
    ('R2bm_orphan_helper_without_other_link_test', '_cloud_message_orphans',
     [('\n     AND NOT EXISTS (SELECT 1 FROM public.cloud_message_links l\n                      WHERE l.cloud_message_id = m.id AND l.removed_at IS NULL);',
       ';')], 'R2b_purge_keeps_message_with_other_live_link'),
    ('R6bm_fence_checks_deal_files', '_cloud_fence_unreferenced',
     [('AND NOT EXISTS (SELECT 1 FROM public.cloud_message_files f WHERE f.blob_id = b.id);    /*FENCE:unreferenced*/',
       'AND NOT EXISTS (SELECT 1 FROM public.cloud_deal_files f WHERE f.blob_id = b.id);    /*FENCE:unreferenced*/')],
     'R6b_erase_blobs_fence_message_files'),
    ('R9m_tombstone_without_orphan_call', 'cloud_tombstone',
     [('v_fence := v_fence || public._cloud_message_orphans(v_uid,\n                   ARRAY(SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.id = v_row_id));',
       'NULL;')], 'R9_unlink_tombstone'),
    ('CI2bm_gate_checks_old_on_insert', '_cloud_message_scope_gate',
     [('IF NEW.message_scope IS DISTINCT FROM', 'IF OLD.message_scope IS DISTINCT FROM')], 'CI2b_settings_writer_paths_green'),
]
# (mutant id, the statement that installs it, its install proof, its control) -- key and trigger drops
DROP_MUTANTS = [
    ('R4m_owner_key_removed_from_messages', 'ALTER TABLE public.cloud_messages DROP CONSTRAINT cloud_messages_owner_fk;',
     "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conname = 'cloud_messages_owner_fk' AND k.conrelid = 'public.cloud_messages'::regclass)",
     'R4_account_deletion'),
    ('CI2m_scope_gate_trigger_dropped', 'DROP TRIGGER cloud_autosave_settings_scope_gate ON public.cloud_autosave_settings;',
     "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgname = 'cloud_autosave_settings_scope_gate' AND t.tgrelid = 'public.cloud_autosave_settings'::regclass)",
     'CI2_message_scope_all_people_refused'),
    ('S3m_refusing_trigger_dropped_messages', 'DROP TRIGGER cloud_deal_messages_retired ON public.cloud_deal_messages;',
     "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgname = 'cloud_deal_messages_retired' AND t.tgrelid = 'public.cloud_deal_messages'::regclass)",
     'S3_retired_tables_refuse_writes'),
    ('S3m_refusing_trigger_dropped_files', 'DROP TRIGGER cloud_deal_files_retired ON public.cloud_deal_files;',
     "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgname = 'cloud_deal_files_retired' AND t.tgrelid = 'public.cloud_deal_files'::regclass)",
     'S3_retired_tables_refuse_writes'),
]
# PCm: a fourth public function naming a retired table; its control is the structure unit ST2
PROBE_BODY = "\nBEGIN\n  PERFORM count(*) FROM public.cloud_deal_messages;\nEND\n"
PROBE_STMT = f"CREATE FUNCTION public.zz_fx4271_probe() RETURNS void LANGUAGE plpgsql AS $f${PROBE_BODY}$f$;"
# The two mutants ruled equivalent (MUTANT_RULINGS): kind 'equivalent' in the model. Each is installed and its control
# run under it; the ruling is checked, not assumed: the answer is PASS when the control still passes under the mutant (the
# ruled equivalence observed), FAIL otherwise (a finding: the ruling does not hold).
EQUIV_MUTANTS = [
    ('CT1m_todo_history_delete_dropped', '_cloud_todo_purge_deal',
     [('DELETE FROM public.cloud_todo_history h WHERE h.cloud_deal_id = p_deal AND h.owner_user_id = p_owner;', 'PERFORM 1;')],
     'CT1_todo_tables_fingerprint_and_purge'),
    ('R6cm_scrub_finds_computer_through_deal', 'cloud_blob_erase_scrub',
     'SCRUB_THROUGH_DEAL', 'R6c_erase_scrub_one_computer'),
]

# the control each mutant unit runs (gen.py check: a mutant unit may write what its control is declared to write)
CONTROL_OF = {**{u: c for u, _f, _e, c in FN_MUTANTS + EQUIV_MUTANTS}, **{u: c for u, _s, _p, c in DROP_MUTANTS},
              'PCm_fourth_function_names_retired_table': 'ST2_retired_tables_named_by_the_three_readers_only'}


def split_control(K, text):
    """(statements, condition) of a control unit: everything before its 'res := pg_temp.pass(', and that call's first
    argument (the kit's top-level argument split, quotes and dollar quotes respected)"""
    i = text.rindex('      res := pg_temp.pass(')
    args = K.top_args(text, i + len('      res := pg_temp.pass('))
    if len(args) < 2 or not text.rstrip().endswith(');'):
        raise ValueError(f'control text does not end in one pg_temp.pass(cond, detail): {len(args)} arguments')
    # the detail is the last top-level argument; a comma inside ARRAY[...] of the condition is not a separator
    return text[:i], ','.join(args[:-1]).strip()


def fn_parts(mig_text, fn):
    """(header ending in AS $f$, body) of fn's CREATE OR REPLACE statement in the committed migration (exactly one)"""
    ms = list(re.finditer(r'CREATE OR REPLACE FUNCTION public\.' + fn + r'\((?:(?!\$f\$).)*?AS \$f\$', mig_text, re.S))
    if len(ms) != 1:
        raise ValueError(f'{fn}: {len(ms)} CREATE OR REPLACE statements in {M1_FILE}')
    j = mig_text.index('$f$;', ms[0].end())
    return ms[0].group(0), mig_text[ms[0].end():j]


# R6cm: every line of the scrub that compares a message's own computer with the active one compares its deal's instead
SCRUB_OWN = 'm.source_install_id IS DISTINCT FROM v_active'
SCRUB_DEAL = ('(SELECT d.source_install_id FROM public.cloud_message_links l9 JOIN public.cloud_deals d ON d.id = l9.cloud_deal_id'
              ' WHERE l9.cloud_message_id = m.id ORDER BY l9.id LIMIT 1) IS DISTINCT FROM v_active')


def edits_of(body, edits):
    if edits == 'SCRUB_THROUGH_DEAL':
        # one edit per occurrence, each anchored on the shortest text around it that occurs once (applied in order)
        out, work = [], body
        while SCRUB_OWN in work:
            i = work.index(SCRUB_OWN)
            a, b = i, i + len(SCRUB_OWN)
            while work.count(work[a:b]) != 1:
                a, b = max(0, a - 40), min(len(work), b + 40)
            old = work[a:b]
            out.append((old, old.replace(SCRUB_OWN, SCRUB_DEAL, 1)))
            work = work.replace(old, out[-1][1], 1)
        if not out:
            raise ValueError('R6cm: no line of the scrub compares the message computer')
        return out
    return edits


def apply_edits(name, body, edits):
    for old, new in edits:
        if body.count(old) != 1:
            raise ValueError(f'{name}: anchor {old[:70]!r} matches {body.count(old)} times')
        body = body.replace(old, new, 1)
    return body


def md5check(sig, m):
    return f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{sig}')) IS NOT DISTINCT FROM '{m}'"


def build(FX, MG, K, structure_units, mig_text, dbwide=()):
    """{unit id: body} for every mutant unit of window D1 and the negative control; [generated bodies]. A unit in dbwide
    is wrapped by the kit behind its precondition count, which indents every line of its body by two spaces, the
    installed function body included: its body is pinned and proven as installed (indented)."""
    units, bodies = {}, [PROBE_BODY]
    controls = {**FX.UNIT_BODIES, **structure_units}

    def unit(uid, anchor, install, proof, ctl, equivalent=False):
        stmts, cond = split_control(K, controls[ctl])
        head = FX.sql_comment(f'mutant anchor: {anchor}; its control: {ctl}') + install
        head += f"      PERFORM set_config('fx.inst', ({proof})::text, true);\n"
        if equivalent:
            ans = (f"      res := CASE WHEN current_setting('fx.inst') <> 'true' THEN 'NOT_INSTALLED' WHEN ({cond}) IS TRUE"
                   f" THEN 'PASS equivalent as ruled: {ctl} passes under the installed mutant' ELSE 'FAIL the ruled equivalence does not hold: {ctl} red under the mutant' END;\n")
        else:
            ans = (f"      res := CASE WHEN current_setting('fx.inst') <> 'true' THEN 'NOT_INSTALLED' WHEN ({cond}) IS FALSE THEN 'CAUGHT'"
                   f" ELSE 'MISSED: {ctl} still passes under the mutant' END;\n")
        units[uid] = head + stmts + ans

    committed = {}
    for uid, fn, edits, ctl in FN_MUTANTS + EQUIV_MUTANTS:
        hdr, body = fn_parts(mig_text, fn)
        if md5(body) != MG.NEW_FN_MD5.get(fn, md5(body)):
            raise ValueError(f'{fn}: the committed body differs from the generated one')
        committed[fn] = md5(body)
        edits = edits_of(body, edits)
        mb = apply_edits(uid, body, edits)
        if TAG in mb or '$f$' in mb:
            raise ValueError(f'{uid}: a dollar tag in the mutant body')
        inst = mb.replace('\n', '\n  ') if uid in dbwide else mb
        bodies.append(inst)
        unit(uid, ' | '.join(' '.join(o.split()) for o, _n in edits), f"      EXECUTE {TAG}{hdr}{mb}$f$;{TAG};\n", md5check(MG.SIGS[fn], md5(inst)), ctl,
             equivalent=uid in {e[0] for e in EQUIV_MUTANTS})
    for uid, stmt, proof, ctl in DROP_MUTANTS:
        unit(uid, stmt, f'      {stmt}\n', proof, ctl)
    unit('PCm_fourth_function_names_retired_table', 'a new public function naming cloud_deal_messages',
         f"      EXECUTE {TAG}{PROBE_STMT}{TAG};\n", "pg_catalog.to_regprocedure('public.zz_fx4271_probe()') IS NOT NULL",
         'ST2_retired_tables_named_by_the_three_readers_only')
    # the negative control of every mutants stage: nothing installed; every object a mutant touches as committed M1 has it
    fns = sorted({fn for _u, fn, _e, _c in FN_MUTANTS + EQUIV_MUTANTS})
    vals = ', '.join(f"('{MG.SIGS[fn]}', '{committed[fn]}')" for fn in fns)
    objs = ' AND '.join(p.replace('NOT EXISTS', 'EXISTS', 1) for _u, _s, p, _c in DROP_MUTANTS)
    units['N0_noop'] = (
        f"      res := CASE WHEN (SELECT bool_and(md5(p.prosrc) IS NOT DISTINCT FROM x.m) FROM (VALUES {vals}) x(s, m)\n"
        "                          LEFT JOIN pg_catalog.pg_proc p ON p.oid = pg_catalog.to_regprocedure(x.s))\n"
        f"                    AND {objs}\n"
        "                    AND pg_catalog.to_regprocedure('public.zz_fx4271_probe()') IS NULL\n"
        "                  THEN 'NOT_APPLIED' ELSE 'APPLIED' END;\n")
    return units, bodies


# ---------------------------------------------------------------- phase A (pre-M1 layout; M1 applied by the fixture)
# m1-sr-review.md "K1 delta at dc8bc71f9", rulings 1 and 2: controls-6 (RBRA), controls-7 (CC4, CC5, CC6) and mutants-5
# (CC2m, CC3m, CC4m, CD2m) run M1's own migration or rollback text, or a declared mutant copy of one, INSIDE a unit through
# the kit's UCOPY slot. Each stage's fixture (fixture.FIXTURE_A) leaves M1 applied, so every unit starts with M1's rollback
# copy and the unit's undo puts M1 back. No fixture holds a file row (M1's rollback refuses while one exists). A slot unit
# catches only raise_exception (P0001) around a slot (kit rule). SEND2 (controls-6) applies the apply file twice (K-H).
# SEND2 (m1-sr-review.md "23f309d18" 4, option (i)): the folder's own apply file is a third slot source (kit K-H); the unit
# EXECUTEs it twice: the first succeeds (migration + ledger row), the second reaches the ledger INSERT and gives 23505.

NEUTER_ASSERT = ('IF n_link <> n_rows OR n_msg <> n_groups OR v_after IS DISTINCT FROM v_before\n     OR (SELECT count(*) FROM public.cloud_message_links) <> n_rows THEN', 'IF false AND (n_link <> n_rows OR n_msg <> n_groups OR v_after IS DISTINCT FROM v_before\n     OR (SELECT count(*) FROM public.cloud_message_links) <> n_rows) THEN')
# declared mutant copies (kit UCOPY_MUTANTS: source copy, edits each matched exactly once, md5 of the result pinned here)
UCOPY_MUTANTS = {
    # CC2m: the representative chosen as a REMOVED row while a live one exists (CONV:representative)
    'm1_mig_cc2m': ('m1_migration', [('(m.removed_at IS NULL) DESC', '(m.removed_at IS NULL) ASC')], 'a154e01c61dfb7257a171ede1a77879f'),
    # CC3m: links given new ids (CONV:links)
    'm1_mig_cc3m': ('m1_migration', [('SELECT m.id, m.owner_user_id, c.id, m.cloud_deal_id', 'SELECT gen_random_uuid(), m.owner_user_id, c.id, m.cloud_deal_id')],
                    '069b1607833350601299c1dae68534b4'),
    # CD2m: cloud_list_install_rows left at its 20261123130000 body: M1's statement creates a function of another name, and
    # the post-check pins the old body and lists it among the functions naming the retired tables (a wrong M1 whose own
    # post-check agrees with it; without the third edit the post-check refuses it: retired_named_by_readers_only)
    'm1_mig_cd2m': ('m1_migration', [('CREATE OR REPLACE FUNCTION public.cloud_list_install_rows(', 'CREATE OR REPLACE FUNCTION public.zz_fx4271_cd2m_list_install_rows('),
                                     ("'cloud_list_install_rows', (SELECT md5(p.prosrc) = 'a6946f271a8d9492595d36dbf4b51f11'",
                                      "'cloud_list_install_rows', (SELECT md5(p.prosrc) = 'fc083af905f66bcd6dfc8c0e5aa20636'"),
                                     # the post-check's list of functions naming the retired tables gains the old body (it reads cloud_deal_messages)
                                     ("'mcp_list_my_message_reads(text, integer) 98591cf030d80fe8742b00c231d65f76']",
                                      "'cloud_list_install_rows(uuid, uuid, text, uuid, integer) fc083af905f66bcd6dfc8c0e5aa20636', 'mcp_list_my_message_reads(text, integer) 98591cf030d80fe8742b00c231d65f76']")], 'f7c71a9b708f392e0633bd4e72e84b18'),
    # mutants-7 (m1-sr-review.md "23f309d18" 5): the CC2m / CC3m edit PLUS the conversion check's comparison neutered
    # (CONV:assert made never true), so the mutant applies and only C-C2 / C-C3 can see it
    'm1_mig_cc2m2': ('m1_migration', [('(m.removed_at IS NULL) DESC', '(m.removed_at IS NULL) ASC'), (NEUTER_ASSERT[0], NEUTER_ASSERT[1])], 'e0a24a4c31169773ba34a2475b5b9717'),
    'm1_mig_cc3m2': ('m1_migration', [('SELECT m.id, m.owner_user_id, c.id, m.cloud_deal_id', 'SELECT gen_random_uuid(), m.owner_user_id, c.id, m.cloud_deal_id'), (NEUTER_ASSERT[0], NEUTER_ASSERT[1])], 'f20e56aac3166466e9f9bfbfcb5f53ca'),
    # CC4m: the reverse conversion keeps the subject on a removed link
    'm1_rb_cc4m': ('m1_rollback', [('CASE WHEN l.removed_at IS NULL THEN c.subject END', 'c.subject')], 'c3c7358faf04d4d52c142a3592934582'),
}

# the expected catcher of each phase-A mutant, declared before the first send (traced from the texts, UNRUN)
PHASE_A_CATCHER = {
    'CC2m_representative_removed_row': ('assert', "M1's own conversion check (CONV:assert): the removed representative was scrubbed by its "
                                        'tombstone (TOMB:scrub), so the rebuilt live copy of m1 has no subject and the fingerprint differs; '
                                        'C-C2 is never reached'),
    'CC3m_links_given_new_ids': ('assert', "M1's own conversion check (CONV:assert): the rebuilt rows carry the new link ids, so the fingerprint "
                                 'differs; C-C3 is never reached'),
    'CD2m_list_install_rows_left_at_130000': ('control', 'C-D2: the old body reads the emptied old table, 0 rows'),
    'CC4m_reverse_keeps_content_on_removed_links': ('control', "C-C4's rollback half: D's removed copy of m1 comes back with m1's subject"),
    'CC2m2_representative_removed_assert_neutered': ('control', 'C-C2: the live copy of m1 rebuilt from the scrubbed removed row (no subject); the conversion check cannot refuse it'),
    'CC3m2_links_new_ids_assert_neutered': ('control', 'C-C3: the link ids are not the old ids; the conversion check cannot refuse it'),
}
CONTROL_OF.update({'CC2m_representative_removed_row': 'CC2_content_hashes_per_owner', 'CC3m_links_given_new_ids': 'CC3_ids_and_read_log',
                   'CD2m_list_install_rows_left_at_130000': 'CD2_list_install_rows_after_conversion',
                   'CC4m_reverse_keeps_content_on_removed_links': 'CC4_apply_rollback_compare',
                   'CC2m2_representative_removed_assert_neutered': 'CC2_content_hashes_per_owner',
                   'CC3m2_links_new_ids_assert_neutered': 'CC3_ids_and_read_log'})

ERR_REFUSED = "BACKLOG-4272 M1 conversion refused: % messages whose live copies differ in content"
ERR_CHECK = 'BACKLOG-4272 M1 conversion check failed:%'


def build_phase_a(FX, K, fp0):
    """{unit id: body} of the phase-A slot units (controls-6 RBRA, controls-7, mutants-5); fp0 is the kit's FP0 expression"""
    U, st = {}, FX.store
    cond = {u: split_control(K, FX.UNITS_C5[u]) for u in ('CC1_counts_per_owner', 'CC2_content_hashes_per_owner', 'CC3_ids_and_read_log',
                                                          'CD2_list_install_rows_after_conversion')}
    old_a = FX.OLD_ROWS_A
    caught = lambda slot: (f"      BEGIN\n        /*UCOPY:{slot}*/\n      EXCEPTION WHEN raise_exception THEN\n"
                           "        PERFORM set_config('fx.err', SQLERRM, true);\n      END;\n")
    # C-C4 rollback half: every old row of A back whole, the read log back, the new tables gone
    cc4_half = (f"{old_a} = current_setting('fx.old_full') AND {FX.READS_A} = current_setting('fx.reads0')"
                " AND to_regclass('public.cloud_messages') IS NULL")
    # RBRA: M1's rollback, then M1 again: the catalogue back at the stage start (the kit's fp0), the old rows and read log
    # back; after the re-apply, the catalogue and A's rows in the new tables as the fixture's apply left them
    U['RBRA_rollback_then_reapply'] = (
        FX.sql_comment('M1 rollback then M1 again, both through the slot (the committed texts)')
        + st('cat1', fp0) + st('rows1', FX.NEW_ROWS_A)
        + '      /*UCOPY:m1_rollback*/\n'
        + st('cat0', fp0) + st('full0', old_a) + st('rd0', FX.READS_A)
        + '      /*UCOPY:m1_migration*/\n'
        + FX.check_nosweep(
            "current_setting('fx.cat0') = fp0 AND current_setting('fx.full0') = current_setting('fx.old_full')"
            " AND current_setting('fx.rd0') = current_setting('fx.reads0')"
            f" AND {fp0} = current_setting('fx.cat1') AND {FX.NEW_ROWS_A} = current_setting('fx.rows1')",
            "'after the rollback: catalogue at the stage start ' || (current_setting('fx.cat0') = fp0) || ' old rows back '"
            " || (current_setting('fx.full0') = current_setting('fx.old_full')) || ' read log back ' || (current_setting('fx.rd0') = current_setting('fx.reads0'))"
            f" || '; after the re-apply: catalogue as applied ' || ({fp0} = current_setting('fx.cat1')) || ' rows as converted ' || ({FX.NEW_ROWS_A} = current_setting('fx.rows1'))"))
    # SEND2: M1 rolled back, then the apply file twice: the first send applies (one ledger row); the second is refused by the
    # ledger key (23505 naming schema_migrations_pkey, the table's only unique key, read on the dry-run database by
    # send2-ledger-key-read 2026-12-04T11:14:46Z) and changes nothing: the catalogue and A's rows as after the first send, still one ledger row
    led = "(SELECT count(*) FROM supabase_migrations.schema_migrations WHERE version = '20261203100000')"
    U['SEND2_second_send_refused_23505'] = (
        FX.sql_comment('SEND2: M1 rollback, then the apply file twice through the slot (the committed texts)')
        + "      PERFORM set_config('fx.err', '', true);\n"
        + '      /*UCOPY:m1_rollback*/\n'
        + st('led0', led)
        + '      /*UCOPY:m1_apply*/\n'
        + st('led1', led) + st('cat2', fp0) + st('rows2', FX.NEW_ROWS_A)
        + "      BEGIN\n        /*UCOPY:m1_apply*/\n        PERFORM set_config('fx.err', 'none: the second send applied', true);\n"
          "      EXCEPTION WHEN unique_violation THEN\n        PERFORM set_config('fx.err', SQLSTATE || ' ' || left(SQLERRM, 160), true);\n      END;\n"
        + FX.check_nosweep(
            f"current_setting('fx.led0') = '0' AND current_setting('fx.led1') = '1' AND current_setting('fx.err') LIKE '23505 %\"schema_migrations_pkey\"%'"
            f" AND {led} = 1 AND {fp0} = current_setting('fx.cat2') AND {FX.NEW_ROWS_A} = current_setting('fx.rows2')",
            "'ledger rows ' || current_setting('fx.led0') || ' -> ' || current_setting('fx.led1') || ' -> ' || " + led
            + " || ' second send ' || coalesce(nullif(current_setting('fx.err'), ''), 'none')"
            f" || ' catalogue unchanged ' || ({fp0} = current_setting('fx.cat2')) || ' rows unchanged ' || ({FX.NEW_ROWS_A} = current_setting('fx.rows2'))"))
    U['CC4_apply_rollback_compare'] = (
        FX.sql_comment('C-C4: M1 rollback, compare with the rows read before the apply, then M1 again and C-C1..C-C3')
        + '      /*UCOPY:m1_rollback*/\n'
        + st('rbh', cc4_half) + st('rbfull', f"{old_a} = current_setting('fx.old_full')")
        + '      /*UCOPY:m1_migration*/\n'
        + FX.check_nosweep(
            f"current_setting('fx.rbh') = 'true' AND {cond['CC1_counts_per_owner'][1]} AND {cond['CC2_content_hashes_per_owner'][1]}"
            f" AND {cond['CC3_ids_and_read_log'][1]}",
            "'rollback half ' || current_setting('fx.rbh') || ' old rows same ' || current_setting('fx.rbfull')"
            f" || ' re-applied C-C1 ' || coalesce(({cond['CC1_counts_per_owner'][1]})::text, 'null')"
            f" || ' C-C2 ' || coalesce(({cond['CC2_content_hashes_per_owner'][1]})::text, 'null')"
            f" || ' C-C3 ' || coalesce(({cond['CC3_ids_and_read_log'][1]})::text, 'null')"))
    U['CC5_content_mismatch_refused'] = (
        FX.sql_comment('C-C5: two live copies of one message with different content (pre-M1 producer), then M1: refused, nothing changed')
        + "      PERFORM set_config('fx.err', '', true);\n"
        + '      /*UCOPY:m1_rollback*/\n'
        + f"      PERFORM pg_temp.msgs('A', 'IA', 'dD', jsonb_build_array(pg_temp.mrow('k5', 'email', 'Repair', 'Body k5 one', '{FX.WHO}', '2026-01-06T10:00:00.000Z', NULL, NULL, false, 'thr-k5')));\n"
        + f"      PERFORM pg_temp.msgs('A', 'IA', 'dE', jsonb_build_array(pg_temp.mrow('k5', 'email', 'Repair', 'Body k5 two', '{FX.WHO}', '2026-01-06T10:00:00.000Z', NULL, NULL, false, 'thr-k5')));\n"
        + st('n5', "(SELECT count(*) FROM public.cloud_deal_messages m WHERE m.owner_user_id = pg_temp.f('A'))")
        + caught('m1_migration')
        + FX.check_nosweep(
            f"current_setting('fx.err') LIKE '{ERR_REFUSED}' AND to_regclass('public.cloud_messages') IS NULL"
            " AND (SELECT count(*) FROM public.cloud_deal_messages m WHERE m.owner_user_id = pg_temp.f('A')) = current_setting('fx.n5')::int"
            " AND current_setting('fx.n5')::int >= 2",
            "'refusal ' || coalesce(nullif(left(current_setting('fx.err'), 160), ''), 'none: M1 applied') || ' new table ' || coalesce(to_regclass('public.cloud_messages')::text, 'absent')"
            " || ' old rows ' || current_setting('fx.n5')"))
    U['CC6_removed_copy_divergence_refuses'] = (
        FX.sql_comment('C-C6: a removed copy whose thread differs from the live copy (pre-M1 producers), then M1: conversion check failed')
        + "      PERFORM set_config('fx.err', '', true);\n"
        + '      /*UCOPY:m1_rollback*/\n'
        + f"      PERFORM pg_temp.msgs('A', 'IA', 'dD', jsonb_build_array(pg_temp.mrow('k6', 'email', 'Survey', 'Body k6', '{FX.WHO}', '2026-01-07T10:00:00.000Z', NULL, NULL, false, 'thr-k6-a')));\n"
        + st('t6', "pg_temp.tomb('A', 'IA', 'message', ARRAY[pg_temp.f('k6')]) -> 'results' -> 0 ->> 'status'")
        + f"      PERFORM pg_temp.msgs('A', 'IA', 'dE', jsonb_build_array(pg_temp.mrow('k6', 'email', 'Survey', 'Body k6', '{FX.WHO}', '2026-01-07T10:00:00.000Z', NULL, NULL, false, 'thr-k6-b')));\n"
        + caught('m1_migration')
        + FX.check_nosweep(
            f"current_setting('fx.t6') = 'removed' AND current_setting('fx.err') LIKE '{ERR_CHECK}' AND to_regclass('public.cloud_messages') IS NULL",
            "'tombstone ' || current_setting('fx.t6') || ' refusal ' || coalesce(nullif(left(current_setting('fx.err'), 160), ''), 'none: M1 applied')"
            " || ' new table ' || coalesce(to_regclass('public.cloud_messages')::text, 'absent')"))
    # mutants-5: each mutant copy in the slot; its answer is CAUGHT only when its DECLARED catcher (PHASE_A_CATCHER) fires
    for uid, slot in (('CC2m_representative_removed_row', 'm1_mig_cc2m'), ('CC3m_links_given_new_ids', 'm1_mig_cc3m')):
        U[uid] = (FX.sql_comment(f'mutant copy {slot}; declared catcher: the conversion check (CONV:assert); its control {CONTROL_OF[uid]} is not reached')
                  + "      PERFORM set_config('fx.err', '', true);\n" + '      /*UCOPY:m1_rollback*/\n' + caught(slot)
                  + f"      res := CASE WHEN current_setting('fx.err') LIKE '{ERR_CHECK}' AND to_regclass('public.cloud_messages') IS NULL THEN 'CAUGHT'\n"
                  "                  WHEN current_setting('fx.err') = '' THEN 'MISSED: the mutant copy applied; the conversion check did not refuse it'\n"
                  "                  ELSE 'NOT_INSTALLED: another refusal: ' || left(current_setting('fx.err'), 200) END;\n")
    # mutants-7: the double mutants, caught only by their control (the conversion check neutered)
    for uid, slot, ctl in (('CC2m2_representative_removed_assert_neutered', 'm1_mig_cc2m2', 'CC2_content_hashes_per_owner'),
                           ('CC3m2_links_new_ids_assert_neutered', 'm1_mig_cc3m2', 'CC3_ids_and_read_log')):
        s_, c_ = cond[ctl]
        U[uid] = (FX.sql_comment(f'mutant copy {slot} (conversion check neutered); declared catcher: its control {ctl}')
                  + "      PERFORM set_config('fx.err', '', true);\n" + '      /*UCOPY:m1_rollback*/\n' + caught(slot)
                  + st('inst', "current_setting('fx.err') = '' AND to_regclass('public.cloud_messages') IS NOT NULL")
                  # a refused copy leaves M1 absent: the control's statements name the new tables, so they run only when
                  # it applied (PL/pgSQL plans a statement when it first runs it; an untaken branch is never planned)
                  + "      IF current_setting('fx.inst') <> 'true' THEN\n"
                  "        res := 'NOT_INSTALLED: ' || coalesce(nullif(left(current_setting('fx.err'), 200), ''), 'M1 absent');\n      ELSE\n"
                  + ''.join('  ' + l + '\n' for l in s_.splitlines())
                  + f"        res := CASE WHEN ({c_}) IS FALSE THEN 'CAUGHT' ELSE 'MISSED: {ctl} still passes under the mutant' END;\n      END IF;\n")
    stmts, c = cond['CD2_list_install_rows_after_conversion']
    U['CD2m_list_install_rows_left_at_130000'] = (
        FX.sql_comment('mutant copy m1_mig_cd2m; declared catcher: its control CD2_list_install_rows_after_conversion')
        + '      /*UCOPY:m1_rollback*/\n      /*UCOPY:m1_mig_cd2m*/\n'
        + st('inst', "to_regclass('public.cloud_messages') IS NOT NULL AND (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p"
                     " WHERE p.oid = pg_catalog.to_regprocedure('public.cloud_list_install_rows(uuid,uuid,text,uuid,integer)')) = 'fc083af905f66bcd6dfc8c0e5aa20636'")
        + stmts
        + f"      res := CASE WHEN current_setting('fx.inst') <> 'true' THEN 'NOT_INSTALLED' WHEN ({c}) IS FALSE THEN 'CAUGHT'"
          " ELSE 'MISSED: CD2_list_install_rows_after_conversion still passes under the mutant' END;\n")
    U['CC4m_reverse_keeps_content_on_removed_links'] = (
        FX.sql_comment("mutant copy m1_rb_cc4m; declared catcher: its control CC4_apply_rollback_compare (the rollback half)")
        + '      /*UCOPY:m1_rb_cc4m*/\n'
        + st('inst', "to_regclass('public.cloud_messages') IS NULL")
        + f"      res := CASE WHEN current_setting('fx.inst') <> 'true' THEN 'NOT_INSTALLED' WHEN ({cc4_half}) IS FALSE THEN 'CAUGHT'"
          " ELSE 'MISSED: CC4_apply_rollback_compare still passes under the mutant' END;\n")
    return U
