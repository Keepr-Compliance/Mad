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
