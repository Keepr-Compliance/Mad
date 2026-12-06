"""BACKLOG-4273 (K5): the mutant units of backlog-4271-w (DRY-RUN ONLY stages). Each mutant re-creates one or more
function bodies inside its unit (CREATE OR REPLACE with the header of the function's last definition in the migrations,
so owner, security, volatility and search_path stay), proves each installed body by its prosrc md5, then runs its
control's own statements and condition, read out of fixture.controls() (not retyped). Its answer is CAUGHT when the
condition is not true, MISSED when it holds, NOT_INSTALLED when the install proof fails; an 'equivalent' unit answers
PASS when the control still holds (the expected classification observed) and FAIL otherwise. The unit's undo puts every
body back. Every edit is an exact-string anchor that must match exactly once in the last body (build() raises).
"""
import hashlib
import os
import re

md5 = lambda t: hashlib.md5(t.encode('utf-8')).hexdigest()
TAG = '$mutw$'
VERSION = '20261203110000'
SIGS = {
    '_mcp_todo_call': 'public._mcp_todo_call(text,bytea,text,text,jsonb)',
    '_mcp_conn_can_write': 'public._mcp_conn_can_write(uuid)',
    '_mcp_writes_on': 'public._mcp_writes_on()',
    '_mcp_enter': 'public._mcp_enter(bytea,text,text)',
    '_cloud_todo_apply': 'public._cloud_todo_apply(uuid,jsonb,jsonb)',
    '_cloud_todo_apply_op': 'public._cloud_todo_apply_op(uuid,jsonb,text,uuid,jsonb,timestamp with time zone)',
    '_cloud_todo_norm': 'public._cloud_todo_norm(text,text,jsonb,boolean,timestamp with time zone)',
    '_cloud_todo_deal_locked': 'public._cloud_todo_deal_locked(uuid,uuid)',
    '_cloud_todo_part_app': 'public._cloud_todo_part_app()',
    '_mcp_bump_n': 'public._mcp_bump_n(text,interval,integer,integer)',
    '_cloud_todo_take_seq': 'public._cloud_todo_take_seq(uuid,integer)',
    'set_my_cloud_autosave': 'public.set_my_cloud_autosave(uuid,boolean,integer,uuid)',
}
CALL = '_mcp_todo_call'
EXP = ("     AND t.kind = 'access'\n     AND t.expires_at > now()\n", "     AND t.kind = 'access'\n")
KIND = ("     AND t.kind = 'access'\n     AND t.expires_at > now()\n", "     AND t.expires_at > now()\n")
RES = ("     AND c.status = 'active'\n     AND c.resource = p_resource;", "     AND c.status = 'active';")


def line_edit(marker, old, new):
    """an edit of the one line of the body that holds marker: old -> new inside that line (resolved by build)"""
    return ('LINE', marker, old, new)


# (mutant id, [(function, [edits])]); an edit is (anchor, replacement) or line_edit(...)
FN_MUTANTS = [
    ('W3m_gate_ignores_scope', [('_mcp_conn_can_write', [(" AND c.scope = 'mcp:todos')", ')')])]),
    ('W3m2_call_gate_dropped', [(CALL, [('IF public._mcp_conn_can_write(g.connection_id) IS NOT TRUE THEN', 'IF false THEN')])]),
    ('W8m_writes_on_true', [('_mcp_writes_on', [("SELECT coalesce((SELECT s.enabled FROM public.mcp_settings s WHERE s.id), false)\n"
                                                 "     AND coalesce((SELECT w.writes_enabled FROM public.mcp_write_settings w WHERE w.id), false)", 'SELECT true')])]),
    ('W8m2_enter_enabled_dropped', [('_mcp_enter', [("IF (SELECT s.enabled FROM public.mcp_settings s WHERE s.id) IS NOT TRUE THEN\n    g.outcome := 'disabled';",
                                                     "IF false THEN\n    g.outcome := 'disabled';")])]),
    ('OWm_secret_ignored', [(CALL, [('IF public._mcp_secret_ok(p_secret) IS NOT TRUE THEN', 'IF false THEN')])]),
    ('CORE_owner_item_single', [('_cloud_todo_apply_op', [line_edit('/*OWNER:item*/', 'WHERE x.owner_user_id = p_owner', 'WHERE true')])]),
    ('CORE_owner_item2', [('_cloud_todo_apply_op', [line_edit('/*OWNER:item*/', 'WHERE x.owner_user_id = p_owner', 'WHERE true'),
                                                    ('SELECT * INTO d FROM public.cloud_deals x WHERE x.id = c.cloud_deal_id AND x.owner_user_id = p_owner;',
                                                     'SELECT * INTO d FROM public.cloud_deals x WHERE x.id = c.cloud_deal_id;')])]),
    ('EXPm2_expiry_dropped_both', [(CALL, [EXP]), ('_mcp_enter', [EXP])]),
    ('EXPm_expiry_dropped_call_only', [(CALL, [EXP])]),
    ('EXPm_expiry_dropped_enter_only', [('_mcp_enter', [EXP])]),
    ('KINDm2_kind_dropped_both', [(CALL, [KIND]), ('_mcp_enter', [KIND])]),
    ('OW5m_core_owner', [('_cloud_todo_apply', [('IF p_owner IS NULL OR p_owner IS DISTINCT FROM auth.uid() THEN', 'IF p_owner IS NULL THEN')])]),
    ('W4m_kind_cloud_user', [(CALL, [("jsonb_build_object('kind', 'ai_app', 'ref', g.connection_id::text,",
                                      "jsonb_build_object('kind', 'cloud_user', 'ref', g.connection_id::text,")])]),
    ('W4m_label_client_name', [(CALL, [("'label', CASE g.provider WHEN 'anthropic' THEN 'Claude' WHEN 'openai' THEN 'ChatGPT' END)",
                                        "'label', (SELECT c.client_name FROM public.mcp_connections c WHERE c.id = g.connection_id))")])]),
    ('W4m_ref_first_connection', [(CALL, [("jsonb_build_object('kind', 'ai_app', 'ref', g.connection_id::text,",
                                           "jsonb_build_object('kind', 'ai_app', 'ref', (SELECT min(c.id::text) FROM public.mcp_connections c WHERE c.user_id = g.user_id),")])]),
    ('W5am_ai_base_null', [('_cloud_todo_apply_op', [line_edit('/*MERGE:ai_base*/', "ELSE (cur ->> 'rev')::bigint END;", 'ELSE NULL::bigint END;')])]),
    ('W4m_part_app_null', [('_cloud_todo_part_app', [('SELECT c.provider INTO NEW.done_app FROM public.mcp_connections c', 'SELECT NULL::text INTO NEW.done_app FROM public.mcp_connections c')])]),
    ('W4bm_notice_insert', [(CALL, [('  v_frame := jsonb_build_object(',
                                     '  INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced) VALUES (g.user_id, g.provider, false);\n  v_frame := jsonb_build_object(')])]),
    ('ATm_partial_kept', [(CALL, [line_edit('/*WRITE:all_or_nothing*/', "RAISE EXCEPTION USING ERRCODE = 'MC002', MESSAGE = 'mcp write refused';", 'EXIT;')])]),
    ('RPm_op_id_random', [(CALL, [line_edit('/*REPLAY:op_id*/', "ELSE md5(concat_ws('|', 'mcp-todo', g.connection_id::text, p_tool, v_key, a::text))::uuid END",
                                            'ELSE gen_random_uuid() END')])]),
    ('CWDm_ai_on_removed', [('_cloud_todo_apply_op', [('IF v_on_removed AND NOT v_desk THEN', 'IF false THEN')])]),
    ('W5dxm_inactive_skips_removed', [(CALL, [line_edit('/*OWN:inactive_item*/', 'AND t.owner_user_id = g.user_id /*OWN:inactive_item*/',
                                                        'AND t.owner_user_id = g.user_id AND t.removed_at IS NULL /*OWN:inactive_item*/')])]),
    ('CWEm_entitled_dropped', [('_cloud_todo_apply', [line_edit('/*CORE:entitled*/', 'IF public.cloud_autosave_entitled() IS NOT TRUE THEN', 'IF false THEN')])]),
    ('W7m_add_title_cap', [(CALL, [line_edit('/*ARG:add_title*/', "(jsonb_typeof(a -> 'title') = 'string' AND char_length(a ->> 'title') <= 2000)",
                                             "(jsonb_typeof(a -> 'title') = 'string')")])]),
    ('W7m_upd_title_cap', [(CALL, [("(NOT v_ch ? 'title' OR (jsonb_typeof(v_ch -> 'title') = 'string' AND char_length(v_ch ->> 'title') <= 2000))",
                                    "(NOT v_ch ? 'title' OR jsonb_typeof(v_ch -> 'title') = 'string')")])]),
    ('W7m_add_title_bytes', [(CALL, [line_edit('/*ARG:add_title*/', "char_length(a ->> 'title') <= 2000", "octet_length(a ->> 'title') <= 2000")])]),
    ('W7m_core_title_300', [('_cloud_todo_norm', [('(char_length(btrim(v)) BETWEEN 1 AND 300)', '(char_length(btrim(v)) BETWEEN 1 AND 3000)')])]),
    ('W7m_core_note_4000', [('_cloud_todo_norm', [("IF p_part = 'note' AND char_length(v) > 4000 THEN", "IF p_part = 'note' AND char_length(v) > 40000 THEN")])]),
    ('W7m_day_bump_removed', [(CALL, [line_edit('/*WRITE:day*/', "public._mcp_bump_n('todo_write_user:' || g.user_id::text, interval '1 day', 500, v_n)", "'ok'")])]),
    ('W7m_day_counts_calls', [(CALL, [line_edit('/*WRITE:day_parts*/', "CASE WHEN p_tool = 'update_todo' THEN (SELECT count(*) FROM jsonb_object_keys(v_ch))::integer ELSE 1 END", '1')])]),
    ('CWLm_lock_ai_dropped', [('_cloud_todo_apply_op', [line_edit('/*LOCK:ai*/', 'IF v_ai AND public._cloud_todo_deal_locked(p_owner, d.id) THEN', 'IF false THEN')])]),
    ('CWLm_add_lock_dropped', [('_cloud_todo_apply_op', [("IF v_ai AND public._cloud_todo_deal_locked(p_owner, d.id) THEN\n      RETURN jsonb_build_object('op_id', v_opid, 'status', 'locked', 'cloud_deal_id', d.id);",
                                                          "IF false THEN\n      RETURN jsonb_build_object('op_id', v_opid, 'status', 'locked', 'cloud_deal_id', d.id);")])]),
    ('CWLm_submission_order', [('_cloud_todo_deal_locked', [('ORDER BY s.version DESC, s.id DESC', 'ORDER BY s.version ASC, s.id DESC')])]),
    ('CWUm_confirmed_op_dropped', [('_cloud_todo_apply_op', [line_edit('/*AI:confirmed_op*/', 'OR (v_ai AND d.is_confirmed IS NOT TRUE) THEN', 'OR false THEN')])]),
    ('CWUm_confirmed_create_dropped', [('_cloud_todo_apply_op', [line_edit('/*AI:confirmed_create*/', 'IF d.id IS NULL OR (v_ai AND d.is_confirmed IS NOT TRUE) THEN', 'IF d.id IS NULL THEN')])]),
    ('CWNm_note_shortened_dropped', [(CALL, [line_edit('/*NOTE:shortened*/', "IF jsonb_typeof(v_old) = 'string' AND public._mcp_clean(v_old #>> '{}', 1000) IS DISTINCT FROM (v_old #>> '{}') THEN",
                                                       'IF false THEN')])]),
    # RUN B (mutants-5): the busy bounds (review §2), the lock order (C-W5a-o, C-W5e-o), the purged item (M5)
    ('WBm_block_timeout_dropped', [(CALL, [line_edit('/*LOCK:timeout*/', "PERFORM set_config('lock_timeout', '2s', true);", 'PERFORM 1;')])]),
    ('WBm_block_restore_dropped', [(CALL, [line_edit('/*LOCK:restore*/', "PERFORM set_config('lock_timeout', v_lt0, true);", 'PERFORM 1;')])]),
    ('WBm_core_head_timeout_dropped', [('_cloud_todo_apply', [("    PERFORM set_config('lock_timeout', '2s', true);\n    BEGIN\n      PERFORM public._cloud_todo_take_seq(p_owner, 0);",
                                                               "    PERFORM 1;\n    BEGIN\n      PERFORM public._cloud_todo_take_seq(p_owner, 0);")])]),
    ('WBm_busy_handler_dropped', [(CALL, [("    WHEN lock_not_available THEN v_first := 'busy';\n", '')])]),
    ('WBm_counter_handler_dropped', [('_mcp_bump_n', [("  EXCEPTION WHEN lock_not_available THEN\n    PERFORM set_config('lock_timeout', v_old, true);\n    RETURN 'busy';\n", '')])]),
    ('WBm_counter_timeout_dropped', [('_mcp_bump_n', [("PERFORM set_config('lock_timeout', '1000ms', true);", 'PERFORM 1;')])]),
    ('W5am2_head_bypassed', [('_cloud_todo_take_seq', [line_edit('/*SEQ:lock*/', ' FOR UPDATE;', ';'),
                                                       ("  UPDATE public.cloud_todo_feed_head h SET last_seq = r[p_n] WHERE h.owner_user_id = p_owner;\n", '')])]),
    ('W5am_seq_lock_dropped', [('_cloud_todo_take_seq', [line_edit('/*SEQ:lock*/', ' FOR UPDATE;', ';')])]),
    ('W5em_settings_first_dropped', [(CALL, [line_edit('/*LOCK:settings_first*/', 'PERFORM 1 FROM public.cloud_autosave_settings x WHERE x.user_id = v_uid FOR SHARE;', 'PERFORM 1;')])]),
    ('CWPm_purged_dropped', [('_cloud_todo_apply_op', [line_edit('/*MERGE:purged*/', "IF c.purged_at IS NOT NULL OR (ent = 'item' AND t.purged_at IS NOT NULL) THEN", 'IF false THEN')])]),
    # fix-up round (build review B1): one mutant for each hosted-bound control that had none
    ('CBm_resource_dropped_both', [(CALL, [RES]), ('_mcp_enter', [RES])]),
    ('W4bm_refused_notice', [(CALL, [("    PERFORM public._mcp_finish(g.call_id, 'read_only', 0, v_t0);\n",
                                      "    INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced) VALUES (g.user_id, g.provider, false);\n"
                                      "    PERFORM public._mcp_finish(g.call_id, 'read_only', 0, v_t0);\n")])]),
    ('RPm_args_dropped', [(CALL, [line_edit('/*REPLAY:op_id*/', "md5(concat_ws('|', 'mcp-todo', g.connection_id::text, p_tool, v_key, a::text))",
                                            "md5(concat_ws('|', 'mcp-todo', g.connection_id::text, p_tool, v_key))")])]),
    ('CW5em_turnoff_disconnect_dropped', [('set_my_cloud_autosave', [line_edit('/*SET:mcp*/', "IF to_regprocedure('public._mcp_disconnect_all_for(uuid,text)') IS NOT NULL THEN", 'IF false THEN')])]),
    ('W7m_core_title_empty', [('_cloud_todo_norm', [('(char_length(btrim(v)) BETWEEN 1 AND 300)', '(char_length(btrim(v)) BETWEEN 0 AND 300)')])]),
]
# fix-up round (B1): a second unit with the SAME install as an existing mutant, run against another control (one unit per
# (mutant, control): two controls run in sequence inside one unit would share its subtransaction, and a single CAUGHT would
# hide a control that still passes). {unit: the mutant whose install it repeats}
SAME_INSTALL = {
    'CORE_owner_item2_on_KF': 'CORE_owner_item2',
    'CORE_owner_item2_on_KG': 'CORE_owner_item2',
    'W8m_writes_on_true_matrix': 'W8m_writes_on_true',
    'W4bm_notice_insert_add': 'W4bm_notice_insert',
    'W4bm_notice_insert_remove': 'W4bm_notice_insert',
    'W4bm_notice_insert_restore': 'W4bm_notice_insert',
    'W4bm2_history_trigger_notice_pin': 'W4bm2_history_trigger_notice',
}
# W4bm2: a trigger on cloud_todo_history that inserts a notice (the trigger-borne form of a per-change notice)
NOTICE_TRG_BODY = ("\nBEGIN\n  INSERT INTO public.ai_app_connect_notices (user_id, provider, replaced) VALUES (NEW.owner_user_id, 'openai', false);\n"
                   "  RETURN NEW;\nEND\n")
NOTICE_TRG = ("CREATE FUNCTION public.zz_fx4273_hist_notice() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $f$"
              + NOTICE_TRG_BODY + "$f$;")
NOTICE_TRG_DDL = ('CREATE TRIGGER zz_fx4273_hist_notice AFTER INSERT ON public.cloud_todo_history FOR EACH ROW '
                  'EXECUTE FUNCTION public.zz_fx4273_hist_notice();')
NOTICE_TRG_PROOF = ("EXISTS (SELECT 1 FROM pg_catalog.pg_trigger tg WHERE tg.tgname = 'zz_fx4273_hist_notice'"
                    " AND tg.tgrelid = 'public.cloud_todo_history'::regclass)")
GRANT_PROOF = "pg_catalog.pg_has_role('anon', 'mcp_reader', 'MEMBER')"
INHERIT_PROOF = ("EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members im WHERE im.roleid = 'mcp_reader'::regrole"
                 " AND im.member = 'postgres'::regrole AND im.inherit_option)")
KINDS = {'CORE_owner_item_single': 'equivalent', 'EXPm_expiry_dropped_call_only': 'equivalent',
         'WBm_core_head_timeout_dropped': 'equivalent', 'W5am_seq_lock_dropped': 'equivalent'}
# the classification each 'equivalent' unit reports when its control still passes (RUN A's two keep the plain wording)
CLASS_WORD = {'WBm_core_head_timeout_dropped': 'layered (the block bound M2 :827 still bounds the head wait)',
              'W5am_seq_lock_dropped': 'not separable by C-W5a-o (review M8: the head UPDATE still locks and advances the head)'}
# N0: no observer or mutant function of this folder is left in public (zz_fx4273_*)
NO_ZZ = "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc zp WHERE zp.pronamespace = 'public'::regnamespace AND zp.proname LIKE 'zz!_fx4273!_%' ESCAPE '!')"


def last_statements(mig_dir, names, upto=VERSION):
    """{name: (header ending in 'AS $tag$', body, closing '$tag$', version)} of the LAST CREATE [OR REPLACE] FUNCTION of each
    name in the migrations up to upto (the same selection as the kit's last_bodies)"""
    out = {}
    files = sorted(x for x in os.listdir(mig_dir) if x.endswith('.sql') and x[:14] <= upto)
    for f in files:
        s = open(os.path.join(mig_dir, f), encoding='utf-8').read()
        for m in re.finditer(r'(?i)CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+(?:"?public"?\s*\.\s*)?"?([A-Za-z_][A-Za-z0-9_]*)"?\s*\(', s):
            n = m.group(1).lower()
            if n not in names:
                continue
            b = re.search(r'(?is)\bAS\s+(\$[A-Za-z_0-9]*\$)(.*?)\1', s[m.end():])
            if b:
                hdr = s[m.start():m.end() + b.start(2)]
                out[n] = (hdr, b.group(2), b.group(1), f[:14])
    return out


def resolve(body, edit):
    if edit[0] == 'LINE':
        _k, marker, old, new = edit
        lines = [ln for ln in body.split('\n') if marker in ln]
        if len(lines) != 1:
            raise ValueError(f'marker {marker}: {len(lines)} lines')
        if lines[0].count(old) != 1:
            raise ValueError(f'marker {marker}: {old[:60]!r} is in its line {lines[0].count(old)} times')
        return lines[0], lines[0].replace(old, new, 1)
    return edit


def apply_edits(uid, body, edits):
    out = []
    for e in edits:
        old, new = resolve(body, e)
        if body.count(old) != 1:
            raise ValueError(f'{uid}: anchor {old[:70]!r} matches {body.count(old)} times')
        body = body.replace(old, new, 1)
        out.append((old, new))
    return body, out


def md5check(sig, m):
    return f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{sig}')) IS NOT DISTINCT FROM '{m}'"


def build(FX, controls, mig_dir, pins):
    """({unit id: body}, [generated bodies], [(source body, mutant body)] for bodies that catch 57014, {unit: [(anchor, new)]},
    {function: committed md5}); pins: {function name: md5} the guard pins (each must equal the derivation)"""
    names = {fn for _u, fe in FN_MUTANTS for fn, _e in fe}
    stmts = last_statements(mig_dir, names)
    for fn in names:
        if fn not in stmts:
            raise ValueError(f'{fn}: no definition in the migrations')
        if pins.get(fn) is not None and md5(stmts[fn][1]) != pins[fn]:
            raise ValueError(f'{fn}: last body {md5(stmts[fn][1])} differs from the pin {pins[fn]}')
    units, bodies, declared, anchors = {}, [NOTICE_TRG_BODY], [], {}

    def wrap(uid, comment, install, proof, ctl):
        st, cond = controls[ctl]
        if KINDS.get(uid) == 'equivalent':
            ans = (f"        res := CASE WHEN current_setting('fx.inst') <> 'true' THEN 'NOT_INSTALLED' WHEN ({cond}) IS TRUE"
                   + (f" THEN 'PASS as classified: {CLASS_WORD[uid]}: {ctl} still passes under the installed mutant'" if uid in CLASS_WORD
               else f" THEN 'PASS as classified: {ctl} still passes under the installed mutant'")
            + f" ELSE 'FAIL the classification does not hold: {ctl} red under the mutant' END;\n")
        else:
            ans = (f"        res := CASE WHEN current_setting('fx.inst') <> 'true' THEN 'NOT_INSTALLED' WHEN ({cond}) IS NOT TRUE THEN 'CAUGHT'"
                   f" ELSE 'MISSED: {ctl} still passes under the mutant' END;\n")
        units[uid] = (f"      DECLARE {FX.DECL}\n      BEGIN\n" + FX.sql_comment(comment) + install
                      + f"        PERFORM set_config('fx.inst', ({proof})::text, true);\n" + st + ans + "      END;\n")

    for uid0, fe in FN_MUTANTS:
      for uid in [uid0] + sorted(u for u, b in SAME_INSTALL.items() if b == uid0):
        install, proof, words = '', [], []
        anchors[uid] = []
        for fn, edits in fe:
            hdr, body, tag, _v = stmts[fn]
            mb, done = apply_edits(uid, body, edits)
            if TAG in mb:
                raise ValueError(f'{uid}: the install tag is in the mutant body')
            anchors[uid] += [(fn, o, n) for o, n in done]
            if uid == uid0:
                bodies.append(mb)
                from_stagekit_traps = re.search(r'(?i)\bquery_canceled\b', body)
                if from_stagekit_traps:
                    declared.append((body, mb))
            install += f"        EXECUTE {TAG}{hdr}{mb}{tag};{TAG};\n"
            proof.append(md5check(SIGS[fn], md5(mb)))
            words.append(fn + ': ' + ' | '.join(' '.join(o.split()) for o, _n in done))
        ctl = controls_of(uid)
        wrap(uid, f'mutant {uid}: ' + '; '.join(words) + f'; its control {ctl}', install, ' AND '.join(proof), ctl)
    # W4bm2: the trigger form (and its same-install units)
    for uid in ['W4bm2_history_trigger_notice'] + sorted(u for u, b in SAME_INSTALL.items() if b == 'W4bm2_history_trigger_notice'):
        ctl = controls_of(uid)
        anchors[uid] = [('cloud_todo_history', 'no trigger', NOTICE_TRG_DDL)]
        wrap(uid, f'mutant {uid}: a trigger on cloud_todo_history inserts a notice; its control {ctl}',
             f"        EXECUTE {TAG}{NOTICE_TRG}{TAG};\n        EXECUTE {TAG}{NOTICE_TRG_DDL}{TAG};\n", NOTICE_TRG_PROOF, ctl)
    # OW4m: GRANT mcp_reader TO anon; a refused install reads NOT_INSTALLED (review M1: whether the stage role may is NOT ESTABLISHED)
    anchors['OW4m_reader_granted_to_anon'] = [('pg_auth_members', 'none', 'GRANT mcp_reader TO anon')]
    st_, cond_ = controls['OW4_reader_role_layer']
    units['OW4m_reader_granted_to_anon'] = (
        f"      DECLARE {FX.DECL}\n      BEGIN\n" + FX.sql_comment('mutant OW4m: GRANT mcp_reader TO anon; its control OW4_reader_role_layer')
        + "        BEGIN\n          EXECUTE 'GRANT mcp_reader TO anon';\n        EXCEPTION WHEN insufficient_privilege OR invalid_grant_operation THEN\n"
          "          PERFORM set_config('fx.grant_err', SQLSTATE || ' ' || left(SQLERRM, 120), true);\n        END;\n"
        + f"        PERFORM set_config('fx.inst', ({GRANT_PROOF})::text, true);\n" + st_
        + f"        res := CASE WHEN current_setting('fx.inst') <> 'true' THEN 'NOT_INSTALLED: ' || coalesce(current_setting('fx.grant_err', true), 'no error')"
          f" WHEN ({cond_}) IS NOT TRUE THEN 'CAUGHT' ELSE 'MISSED: OW4_reader_role_layer still passes under the mutant' END;\n      END;\n")
    # OW4m2 (after the dry-run window): GRANT mcp_reader TO postgres WITH INHERIT TRUE (the same grantor's row gets INHERIT);
    # OW4's no-inherit term must go red. A refused grant reads NOT_INSTALLED
    anchors['OW4m2_reader_inherited_by_postgres'] = [('pg_auth_members', 'inherit false', 'GRANT mcp_reader TO postgres WITH INHERIT TRUE')]
    units['OW4m2_reader_inherited_by_postgres'] = (
        f"      DECLARE {FX.DECL}\n      BEGIN\n" + FX.sql_comment('mutant OW4m2: GRANT mcp_reader TO postgres WITH INHERIT TRUE; its control OW4_reader_role_layer')
        + "        BEGIN\n          EXECUTE 'GRANT mcp_reader TO postgres WITH INHERIT TRUE';\n        EXCEPTION WHEN insufficient_privilege OR invalid_grant_operation THEN\n"
          "          PERFORM set_config('fx.grant_err', SQLSTATE || ' ' || left(SQLERRM, 120), true);\n        END;\n"
        + f"        PERFORM set_config('fx.inst', ({INHERIT_PROOF})::text, true);\n" + st_
        + f"        res := CASE WHEN current_setting('fx.inst') <> 'true' THEN 'NOT_INSTALLED: ' || coalesce(current_setting('fx.grant_err', true), 'no error')"
          f" WHEN ({cond_}) IS NOT TRUE THEN 'CAUGHT' ELSE 'MISSED: OW4_reader_role_layer still passes under the mutant' END;\n      END;\n")
    # the negative control of every mutants stage: nothing installed; every object a mutant touches as committed
    committed = {fn: md5(stmts[fn][1]) for fn in sorted(names)}
    vals = ', '.join(f"('{SIGS[fn]}'::regprocedure, '{committed[fn]}')" for fn in sorted(names))
    units['N0_noop'] = (
        f"      res := CASE WHEN (SELECT bool_and(md5(p.prosrc) IS NOT DISTINCT FROM x.m) FROM (VALUES {vals}) x(s, m)\n"
        "                          LEFT JOIN pg_catalog.pg_proc p ON p.oid = x.s)\n"
        f"                    AND NOT {NOTICE_TRG_PROOF} AND NOT {GRANT_PROOF} AND {NO_ZZ}\n"
        "                  THEN 'NOT_APPLIED' ELSE 'APPLIED' END;\n")
    return units, bodies, declared, anchors, committed


_CONTROL_OF = None


def controls_of(uid):
    return _CONTROL_OF[uid]
