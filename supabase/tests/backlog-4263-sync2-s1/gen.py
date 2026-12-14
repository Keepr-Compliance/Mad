#!/usr/bin/env python3
"""BACKLOG-4263 sync 2.49, P1 (migration S1 20261123100000): test-project files, generated from the migration text.

  apply-20261123100000.sql     the migration text unchanged + its ledger row, in one transaction
  rollback-20261123100000.sql  puts back the bodies and signatures S1 replaced (copied from the head migrations), drops
                               what S1 created, removes the ledger row; one transaction; RAISEs unless its post-check holds
  harness-s1.sql               TEST DATABASE ONLY, run AFTER S1 is applied. One call that ends in RAISE (nothing is kept):
                               fixtures, the single-session controls, each control's mutants (proven applied first), then
                               the rollback file and its post-check, then RAISE with every result.

`python3 gen.py`         writes these files
`python3 gen.py check`   fails when a written file differs from what the migrations give now
`python3 gen.py report <kt-sql output>`  reads the harness result (kt-sql's JSON error body or plain text) and prints PASS /
                         FAIL per control and mutant; exit 0 only when every control PASSes and every mutant is RED
`python3 gen.py selftest`  offline self-test of `report` on canned outputs in both shapes (no database); `selftest --control-green-ok` is its control (must fail)

Two-session controls (claim versus writer, the claim race, turn-off versus claim) are in concurrency/ (hand-written).
"""
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
MIG = os.path.join(REPO, 'supabase', 'migrations')
S1_NAME = '20261123100000_backlog_4263_one_computer.sql'
REL = 'supabase/tests/backlog-4263-sync2-s1'
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()

# Not applicable after 20261203100000 (declared): the stage guard (harness-s1.sql) and the concurrency guard
# (concurrency/guard.sql, and every concurrency file that embeds it) gain ONE refusal once the ledger holds that
# version. selftest proves new bytes minus the hunk = M1_OLD_MD5 for every changed file.
M1_VERSION = '20261203100000'
M1_MARKER = 'H4263S1_LATER'
M1_MARKER_CC = 'H4263CC_LATER'   # the concurrency guard (erase's guard.sql is a byte copy of it, so the same code)
M1_HUNK = (f"  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{M1_VERSION}') THEN\n"
           f"    RAISE EXCEPTION '{M1_MARKER} %', jsonb_build_object('later_version', '{M1_VERSION}');\n  END IF;\n")
M1_HUNK_CC = M1_HUNK.replace(M1_MARKER, M1_MARKER_CC)
# md5 of each changed file as it ran (the run record), before the refusal was added
M1_OLD_MD5 = {
    "harness-s1.sql": "e194907f65687e5449146d761fc9ac78",
    "concurrency/guard.sql": "41591f28b104127178169e17d41a6bc6",
    "concurrency/drop-mutants.sql": "58d9989ab40edb235657df09e2e79f82",
    "concurrency/mutant-claim-read-before-lock.sql": "bb76ffdbad1c1d859c127030ea46ea16",
    "concurrency/mutant-confirm-nolock.sql": "9ac281b8772783014feda028246ee0ff",
    "concurrency/mutant-deal-gate-before-lock.sql": "998490740b09587466fb992184e98d95",
    "concurrency/mutant-off-check-before-lock.sql": "3a916c80a3f790f6bb8cbbb27c3f421a",
}
rd = lambda n: open(os.path.join(MIG, n), encoding='utf-8').read().replace('\r\n', '\n')
M1 = rd('20261112190000_backlog_4236_cloud_autosave_schema.sql')
M2 = rd('20261118110000_backlog_4263_todo_server_core.sql')
M3 = rd('20261118120000_backlog_4263_todo_old_item_path_removed.sql')
S1 = rd(S1_NAME)
GUARD_B = "md5(u.id::text) = '53a385187695375e2e8695625a20a77a'"  # the reserved test account (same marker as backlog-4263-prod)


def create(sql, name):
    """(statement text from CREATE to '$tag$;' inclusive, body, grant lines after it) of the last CREATE of public.<name>."""
    starts = [m.start() for m in re.finditer(r'^CREATE (?:OR REPLACE )?FUNCTION public\.' + re.escape(name) + r'\(', sql, re.M)]
    assert starts, name
    s = starts[-1]
    a = re.compile(r'\bAS (\$[A-Za-z_]*\$)').search(sql, s)
    b1 = sql.index(a.group(1), a.end())
    end = sql.index(';\n', b1) + 1
    grants = []
    for line in sql[end + 1:].split('\n'):
        if re.match(r'^(REVOKE|GRANT) .*FUNCTION public\.' + re.escape(name) + r'\(', line):
            grants.append(line)
        else:
            break
    return sql[s:end], sql[a.end():b1], grants


def sub1(text, old, new):
    assert text.count(old) == 1, ('pattern must occur once', old[:90], text.count(old))
    return text.replace(old, new)


# ------------------------------------------------------------------------------------------------ what S1 replaced
HEAD = {  # name -> (head file text, signature S1 leaves it under, signature before S1)
    'cloud_todo_push': (M2, 'uuid, uuid, text, jsonb', None),
    'cloud_upsert_deal': (M2, 'uuid, jsonb', None),
    'cloud_upsert_parties': (M2, 'uuid, uuid, uuid, jsonb', None),
    'cloud_upsert_messages': (M2, 'uuid, uuid, uuid, jsonb', None),
    'cloud_upsert_files': (M2, 'uuid, uuid, uuid, jsonb', None),
    'cloud_mark_deal_synced': (M2, 'uuid, uuid, uuid', None),
    'cloud_tombstone': (M3, 'uuid, uuid, text, uuid[]', None),
    'get_my_cloud_autosave_state': (M1, '', None),
    'set_my_cloud_autosave': (M2, 'uuid, boolean, integer, uuid', 'uuid, boolean, integer'),
    'cloud_register_blob': (M1, 'uuid, uuid, text, bigint, text', 'uuid, text, bigint, text'),
    'cloud_confirm_blob': (M1, 'uuid, uuid, uuid', 'uuid, uuid'),
}
CREATED = {  # name -> signature, dropped by the rollback
    '_cloud_install_inactive': 'uuid, uuid',
    'cloud_claim_install': 'uuid, uuid, boolean',
    'cloud_computer_move_notice_claim': 'integer',
    'cloud_computer_move_notice_done': 'uuid, integer, text, text',
}
NEW_MD5 = {n: md5(create(S1, n)[1]) for n in list(HEAD) + list(CREATED)}
HEAD_MD5 = {n: md5(create(t, n)[1]) for n, (t, _, _) in HEAD.items()}
nosp = lambda s: s.replace(' ', '')

rb = [f"""-- rollback-20261123100000.sql (generated by {REL}/gen.py; do not hand-edit)
-- Undoes supabase/migrations/{S1_NAME} (file md5 {md5(S1)}): puts back the bodies of the seven
-- install-scoped writers and the state answer, and the earlier signatures of set_my_cloud_autosave, cloud_register_blob
-- and cloud_confirm_blob, exactly as 20261112190000 / 20261118110000 / 20261118120000 wrote them; drops
-- cloud_claim_install, _cloud_install_inactive, the two move-notice functions, the tables cloud_computer_move_notices,
-- cloud_computer_moves and cloud_release_switches (their rows go with them; counts in the NOTICE), and the columns
-- cloud_autosave_settings.active_install_id / active_since; removes the ledger row. One transaction; RAISEs (nothing
-- changed) unless the post-check holds. Run it before any rollback of 20261118120000 or 20261118110000.
-- Locks (held until commit; lock_timeout 3s, so a lock not granted in 3 seconds fails the whole file and nothing changes):
--   ACCESS EXCLUSIVE on cloud_autosave_settings (DROP COLUMN), cloud_release_switches, cloud_computer_moves and
--   cloud_computer_move_notices (DROP TABLE); NOT MEASURED, very likely ACCESS EXCLUSIVE on auth.users too (dropping the
--   two tables removes their foreign-key triggers on auth.users), so every auth.users reader and writer waits until
--   commit; the replaced functions' pg_proc rows; ROW EXCLUSIVE plus a row lock on supabase_migrations.schema_migrations.
DO $prerb4263s1$
DECLARE r record; v text;
BEGIN
  FOR r IN SELECT * FROM (VALUES
""" + ',\n'.join(f"      ('public.{n}({nosp(sig)})', '{NEW_MD5[n]}')" for n, sig in
                   [(n, HEAD[n][1]) for n in HEAD] + list(CREATED.items())) + """) x(sig, want) LOOP
    SELECT md5(p.prosrc) INTO v FROM pg_catalog.pg_proc p WHERE p.oid = to_regprocedure(r.sig);
    IF v IS DISTINCT FROM r.want THEN
      RAISE EXCEPTION 'ROLLBACK 20261123100000: % is not at the body 20261123100000 wrote (md5 %)', r.sig, coalesce(v, 'missing');
    END IF;
  END LOOP;
  RAISE NOTICE 'ROLLBACK 20261123100000: dropping % move rows, % move-notice rows; switches were %',
    (SELECT count(*) FROM public.cloud_computer_moves), (SELECT count(*) FROM public.cloud_computer_move_notices),
    (SELECT jsonb_build_object('one_computer', w.one_computer, 'messages_upload', w.messages_upload) FROM public.cloud_release_switches w WHERE w.id);
END
$prerb4263s1$;
SET LOCAL lock_timeout = '3s';
"""]
for n, (text, now_sig, old_sig) in HEAD.items():
    st, _, grants = create(text, n)
    if old_sig is not None:
        rb.append(f'DROP FUNCTION IF EXISTS public.{n}({now_sig});\n')
    rb.append(st + '\n' + '\n'.join(grants) + '\n')
for n, sig in CREATED.items():
    rb.append(f'DROP FUNCTION IF EXISTS public.{n}({sig});\n')
rb.append("""DROP TABLE IF EXISTS public.cloud_computer_move_notices;
DROP TABLE IF EXISTS public.cloud_computer_moves;
DROP TABLE IF EXISTS public.cloud_release_switches;
ALTER TABLE public.cloud_autosave_settings DROP COLUMN IF EXISTS active_install_id, DROP COLUMN IF EXISTS active_since;
DELETE FROM supabase_migrations.schema_migrations WHERE version = '20261123100000';
DO $postrb4263s1$
DECLARE r record; v text; bad text := '';
BEGIN
  FOR r IN SELECT * FROM (VALUES
""" + ',\n'.join(f"      ('public.{n}({nosp(HEAD[n][2] if HEAD[n][2] is not None else HEAD[n][1])})', '{HEAD_MD5[n]}')" for n in HEAD) + """) x(sig, want) LOOP
    SELECT md5(p.prosrc) INTO v FROM pg_catalog.pg_proc p WHERE p.oid = to_regprocedure(r.sig);
    IF v IS DISTINCT FROM r.want THEN bad := bad || r.sig || ' md5 ' || coalesce(v, 'missing') || '; '; END IF;
    IF NOT has_function_privilege('authenticated', to_regprocedure(r.sig), 'EXECUTE')
       OR has_function_privilege('anon', to_regprocedure(r.sig), 'EXECUTE')
       OR has_function_privilege('service_role', to_regprocedure(r.sig), 'EXECUTE') THEN
      bad := bad || r.sig || ' privileges; ';
    END IF;
  END LOOP;
  IF to_regprocedure('public.set_my_cloud_autosave(uuid,boolean,integer,uuid)') IS NOT NULL
     OR to_regprocedure('public.cloud_register_blob(uuid,uuid,text,bigint,text)') IS NOT NULL
     OR to_regprocedure('public.cloud_confirm_blob(uuid,uuid,uuid)') IS NOT NULL
""" + ''.join(f"     OR to_regprocedure('public.{n}({nosp(sig)})') IS NOT NULL\n" for n, sig in CREATED.items()) + """     OR to_regclass('public.cloud_release_switches') IS NOT NULL OR to_regclass('public.cloud_computer_moves') IS NOT NULL
     OR to_regclass('public.cloud_computer_move_notices') IS NOT NULL
     OR EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.cloud_autosave_settings'::regclass
                 AND a.attname IN ('active_install_id', 'active_since') AND NOT a.attisdropped)
     OR EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations s WHERE s.version = '20261123100000') THEN
    bad := bad || 'an object 20261123100000 created is still present; ';
  END IF;
  IF bad <> '' THEN
    RAISE EXCEPTION 'ROLLBACK POST-CHECK 20261123100000 FAILED, nothing changed: %', bad;
  END IF;
  RAISE NOTICE 'ROLLBACK POST-CHECK 20261123100000 OK';
END
$postrb4263s1$;
""")
ROLLBACK = ''.join(rb)

# ------------------------------------------------------------------------------------------------ harness
BACKFILL = S1[S1.index('DO $backfill4263s1$'):S1.index('$backfill4263s1$;') + len('$backfill4263s1$;')]
BACKFILL_UPDATE = BACKFILL[BACKFILL.index('  UPDATE public.cloud_autosave_settings s'):BACKFILL.index('END\n$backfill4263s1$')].rstrip()
# the same statement limited to the harness's own fixture users (anchor: the scope line)
SCOPE = 'WHERE s.user_id = w.owner_user_id AND s.enabled AND s.active_install_id IS NULL;'
BACKFILL_FIXTURE = sub1(BACKFILL_UPDATE, SCOPE, SCOPE[:-1] + ' AND s.user_id IN (SELECT v FROM pg_temp.s1_fx WHERE k LIKE \'bf_%\');')

PATHS = ['push', 'deal', 'parties', 'messages', 'files', 'mark_synced', 'tombstone', 'register', 'confirm']
FN_OF = {'push': 'cloud_todo_push', 'deal': 'cloud_upsert_deal', 'parties': 'cloud_upsert_parties', 'messages': 'cloud_upsert_messages',
         'files': 'cloud_upsert_files', 'mark_synced': 'cloud_mark_deal_synced', 'tombstone': 'cloud_tombstone',
         'register': 'cloud_register_blob', 'confirm': 'cloud_confirm_blob'}


def gate_lines(fn, short):
    b = create(S1, fn)[1]
    m = re.search(r'^.*/\*GATE:active:' + short + r'\*/\n.*\n  END IF;\n', b, re.M)
    assert m, short
    return m.group(0)


def mutant(fn, old, new):
    st = create(S1, fn)[0]
    return sub1(st, old, new)


MUTANTS = []  # (id, function, statements, primary case)
for p in PATHS:
    MUTANTS.append((f'M_gate_{p}', FN_OF[p], [mutant(FN_OF[p], gate_lines(FN_OF[p], p), '')], f'c1_{p}'))
MUTANTS += [
    ('M_gate_null_allows', '_cloud_install_inactive',
     [mutant('_cloud_install_inactive', '             IS DISTINCT FROM p_install;', '             <> p_install;')], 'c2_null_active'),
    ('M_claim_no_reclaim', 'cloud_claim_install',
     [mutant('cloud_claim_install', """  IF p_replace THEN
    DELETE FROM public.cloud_removed_installs""", """  IF false THEN
    DELETE FROM public.cloud_removed_installs""")], 'c2_reclaim'),
    ('M_claim_no_rate', 'cloud_claim_install',
     [mutant('cloud_claim_install', "m.moved_at > now() - interval '1 minute'", "m.moved_at > now() + interval '1 minute'")], 'c2_rate'),
    ('M_claim_rows_when_off', 'cloud_claim_install',
     [mutant('cloud_claim_install', "  IF v_on THEN                                                                                 /*CLAIM:record*/",
             "  IF true THEN                                                                                 /*CLAIM:record*/")], 'c2_off'),
    ('M_claim_scrubs', 'cloud_claim_install',
     [mutant('cloud_claim_install', "  IF v_on THEN                                                                                 /*CLAIM:record*/",
             "  UPDATE public.cloud_deal_messages SET removed_at = now() WHERE owner_user_id = v_uid AND removed_at IS NULL;\n"
             "  IF v_on THEN                                                                                 /*CLAIM:record*/")], 'c2_scrubs_nothing'),
    ('M_claim_refuse_dropped', 'cloud_claim_install',
     [mutant('cloud_claim_install', '  IF v_on AND NOT p_replace THEN', '  IF false THEN')], 'c2_refuse'),
    ('M_off_no_clear', 'set_my_cloud_autosave',
     [mutant('set_my_cloud_autosave', "    UPDATE public.cloud_autosave_settings SET active_install_id = NULL, active_since = NULL WHERE user_id = v_uid;   /*SET:active:clear*/\n", '')],
     'c3_clear'),
    ('M_off_no_active_check', 'set_my_cloud_autosave',
     [mutant('set_my_cloud_autosave', "      RETURN jsonb_build_object('success', false, 'error', 'computer_not_active');\n", "      NULL;\n")], 'c3_other_refused'),
    ('M_off_no_licence_condition', 'set_my_cloud_autosave',
     [mutant('set_my_cloud_autosave', "\n     AND (SELECT l.licensed FROM public._cloud_autosave_license(v_uid) l) IS TRUE THEN                        /*SET:active:licence*/",
             ' THEN')], 'c3c_unlicensed'),
    ('M_state_no_active_key', 'get_my_cloud_autosave_state',
     [mutant('get_my_cloud_autosave_state', "    'active_install_id', s.active_install_id,", "    'active_install_idX', s.active_install_id,")], 'c_state_keys'),
    # wrong implementation: the push answers computer_not_active only after its ops were applied (c1_push's write clause)
    ('M_push_gate_after_write', 'cloud_todo_push',
     [sub1(sub1(mutant('cloud_todo_push', gate_lines('cloud_todo_push', 'push'), ''), 'v_unk boolean;', 'v_unk boolean; v_res jsonb;'),
           "  RETURN public._cloud_todo_apply(v_uid, jsonb_build_object('kind', 'desktop', 'ref', p_source_install_id::text,\n"
           "           'install_id', p_source_install_id, 'label', 'Keepr desktop'), v_ops);\n",
           "  v_res := public._cloud_todo_apply(v_uid, jsonb_build_object('kind', 'desktop', 'ref', p_source_install_id::text,\n"
           "           'install_id', p_source_install_id, 'label', 'Keepr desktop'), v_ops);\n"
           + gate_lines('cloud_todo_push', 'push') + "  RETURN v_res;\n")], 'c1_push'),
    # the backfill rule (fn None): (old, new) replacements of the statement the case reads from s1_sql
    ('M_backfill_least_recent', None, [('max(d.last_synced_at) DESC', 'min(d.last_synced_at) DESC')], 'c2b_backfill'),
    ('M_backfill_tie_highest', None, [('d.source_install_id) w', 'd.source_install_id DESC) w')], 'c2b_backfill'),
]
for mid, fn, stmts, _ in MUTANTS:
    for st_ in stmts:
        if fn is None:
            assert BACKFILL_FIXTURE.count(st_[0]) == 1 and st_[1] not in BACKFILL_FIXTURE, mid
        else:
            assert st_ != create(S1, fn)[0], mid

CASES = {}
# fixture names: A (the licensed test user), IA / IB / IC (installs), dA / dB / dC (deals), pA / pB (parties), bA (blob of IA)
CASES['c_state_keys'] = """
  v := pg_temp.state();
  RETURN pg_temp.pass((v ->> 'schema_version') = '1' AND (v ->> 'active_install_id') = pg_temp.f('IA')::text
                      AND jsonb_typeof(v -> 'switches' -> 'one_computer') = 'boolean'
                      AND jsonb_typeof(v -> 'switches' -> 'messages_upload') = 'boolean', v::text);"""


C1_CALL = {  # {I} install key, {D} deal key, {P} party key
    'push': "pg_temp.call('cloud_todo_push', '%L::uuid, %L::uuid, %L::text, %L::jsonb', pg_temp.s('A'), pg_temp.s('{I}'), pg_temp.nowt(), pg_temp.clop(pg_temp.f('{D}'), 'c1-cl-{I}'))",
    'deal': "pg_temp.call('cloud_upsert_deal', '%L::uuid, %L::jsonb', pg_temp.s('A'), pg_temp.dp(pg_temp.s('{I}'), 'c1-deal-{I}'))",
    'parties': "pg_temp.call('cloud_upsert_parties', '%L::uuid, %L::uuid, %L::uuid, %L::jsonb', pg_temp.s('A'), pg_temp.s('{I}'), pg_temp.s('{D}'), pg_temp.rows('c1-p-{I}'))",
    'messages': "pg_temp.call('cloud_upsert_messages', '%L::uuid, %L::uuid, %L::uuid, %L::jsonb', pg_temp.s('A'), pg_temp.s('{I}'), pg_temp.s('{D}'), pg_temp.mrows('c1-m-{I}'))",
    'files': "pg_temp.call('cloud_upsert_files', '%L::uuid, %L::uuid, %L::uuid, %L::jsonb', pg_temp.s('A'), pg_temp.s('{I}'), pg_temp.s('{D}'), '[]')",
    'mark_synced': "pg_temp.call('cloud_mark_deal_synced', '%L::uuid, %L::uuid, %L::uuid', pg_temp.s('A'), pg_temp.s('{I}'), pg_temp.s('{D}'))",
    'tombstone': "pg_temp.call('cloud_tombstone', '%L::uuid, %L::uuid, %L::text, %L::uuid[]', pg_temp.s('A'), pg_temp.s('{I}'), 'party', ARRAY[pg_temp.f('{P}')]::text)",
    'register': "pg_temp.call('cloud_register_blob', '%L::uuid, %L::uuid, %L::text, %L::bigint, %L::text', pg_temp.s('A'), pg_temp.s('{I}'), pg_temp.h('c1-blob-{I}'), '10', NULL)",
    'confirm': "pg_temp.call('cloud_confirm_blob', '%L::uuid, %L::uuid, %L::uuid', pg_temp.s('A'), pg_temp.s('{I}'), pg_temp.s('bA'))",
}
C1_APPLIED = {'deal', 'parties', 'messages'}


def c1call(p, inst, deal, party):
    return C1_CALL[p].replace('{I}', inst).replace('{D}', deal).replace('{P}', party)


# c1_push sends one create_checklist op on the caller's own deal; c1_confirm gives the blob bA its storage object (right
# size), so without the gate the inactive call would write: a checklist + todo op + history row, or bA's uploaded_at.
C1_PRELUDE = {'confirm': """
  INSERT INTO storage.objects (bucket_id, name, metadata)
  SELECT 'cloud-deal-files', b.storage_path, jsonb_build_object('size', b.size_bytes::text) FROM public.cloud_blobs b WHERE b.id = pg_temp.f('bA');"""}
C1_OK_A = {'confirm': "(ra ->> 'ok') = 'true' AND (ra ->> 'state') = 'uploaded'",
           'push': "(ra ->> 'ok') = 'true' AND (ra -> 'results' -> 0 ->> 'status') = 'added'"}


def c1(p):
    ok_a = C1_OK_A.get(p) or ("(ra ->> 'ok') = 'true'" + (" AND (ra -> 'results' -> 0 ->> 'status') = 'applied'" if p in C1_APPLIED else ''))
    return f"""
  PERFORM pg_temp.switch(true);{C1_PRELUDE.get(p, '')}
  before := pg_temp.fp();
  rb := {c1call(p, 'IB', 'dB', 'pB')};
  after := pg_temp.fp();
  ra := {c1call(p, 'IA', 'dA', 'pA')};
  RETURN pg_temp.pass((rb ->> 'error') = 'computer_not_active' AND (rb ->> 'ok') = 'false' AND before = after AND {ok_a},
                      jsonb_build_object('inactive', rb, 'active', ra, 'unchanged', before = after)::text);"""


for p in PATHS:
    CASES[f'c1_{p}'] = c1(p)
CASES['c1_switch_off'] = """
  PERFORM pg_temp.switch(false);
  v := jsonb_build_array(
    """ + ',\n    '.join(c1call(p, 'IB', 'dB', 'pB') for p in PATHS) + """);
  RETURN pg_temp.pass(NOT EXISTS (SELECT 1 FROM jsonb_array_elements(v) e WHERE e ->> 'error' = 'computer_not_active')
                      AND (v -> 1 -> 'results' -> 0 ->> 'status') = 'applied', v::text);"""
CASES['c2_refuse'] = """
  PERFORM pg_temp.switch(true);
  v := pg_temp.claim('IB', false);
  RETURN pg_temp.pass((v ->> 'error') = 'computer_not_active' AND v ? 'active_since' AND pg_temp.active() = pg_temp.f('IA')
                      AND pg_temp.moves() = 0 AND pg_temp.notices() = 0, v::text);"""
CASES['c2_replace'] = """
  PERFORM pg_temp.switch(true);
  v := pg_temp.claim('IB', true);
  rb := pg_temp.call('cloud_upsert_deal', '%L::uuid, %L::jsonb', pg_temp.s('A'), pg_temp.dp(pg_temp.s('IB'), 'after-move-b'));
  ra := pg_temp.call('cloud_upsert_deal', '%L::uuid, %L::jsonb', pg_temp.s('A'), pg_temp.dp(pg_temp.s('IA'), 'after-move-a'));
  RETURN pg_temp.pass((v ->> 'ok') = 'true' AND (v ->> 'replaced') = pg_temp.f('IA')::text AND pg_temp.active() = pg_temp.f('IB')
                      AND pg_temp.moves() = 1 AND pg_temp.notices() = 1
                      AND (rb -> 'results' -> 0 ->> 'status') = 'applied' AND (ra ->> 'error') = 'computer_not_active',
                      jsonb_build_object('claim', v, 'b', rb, 'a', ra, 'moves', pg_temp.moves())::text);"""
CASES['c2_rate'] = """
  PERFORM pg_temp.switch(true);
  rb := pg_temp.claim('IB', true);
  ra := pg_temp.claim('IA', true);
  RETURN pg_temp.pass((rb ->> 'ok') = 'true' AND (ra ->> 'error') = 'busy' AND pg_temp.notices() = 1 AND pg_temp.moves() = 1
                      AND pg_temp.active() = pg_temp.f('IB'), jsonb_build_object('first', rb, 'second', ra, 'notices', pg_temp.notices())::text);"""
CASES['c2_reclaim'] = """
  PERFORM pg_temp.switch(true);
  INSERT INTO public.cloud_removed_installs (owner_user_id, source_install_id) VALUES (pg_temp.f('A'), pg_temp.f('IB'));
  v := pg_temp.claim('IB', true);
  rb := pg_temp.call('cloud_upsert_deal', '%L::uuid, %L::jsonb', pg_temp.s('A'), pg_temp.dp(pg_temp.s('IB'), 'after-reclaim'));
  RETURN pg_temp.pass((v ->> 'ok') = 'true' AND (rb -> 'results' -> 0 ->> 'status') = 'applied', jsonb_build_object('claim', v, 'b', rb)::text);"""
CASES['c2_off'] = """
  PERFORM pg_temp.switch(false);
  rb := pg_temp.claim('IB', false);
  x := pg_temp.active();
  ra := pg_temp.claim('IA', true);
  RETURN pg_temp.pass((rb ->> 'ok') = 'true' AND x = pg_temp.f('IB') AND (ra ->> 'ok') = 'true' AND pg_temp.active() = pg_temp.f('IA')
                      AND pg_temp.moves() = 0 AND pg_temp.notices() = 0,
                      jsonb_build_object('b', rb, 'a', ra, 'moves', pg_temp.moves(), 'notices', pg_temp.notices())::text);"""
CASES['c2_null_active'] = """
  PERFORM pg_temp.switch(true);
  UPDATE public.cloud_autosave_settings SET active_install_id = NULL, active_since = NULL WHERE user_id = pg_temp.f('A');
  ra := pg_temp.call('cloud_upsert_deal', '%L::uuid, %L::jsonb', pg_temp.s('A'), pg_temp.dp(pg_temp.s('IA'), 'null-active'));
  rb := pg_temp.call('cloud_register_blob', '%L::uuid, %L::uuid, %L::text, %L::bigint, %L::text', pg_temp.s('A'), pg_temp.s('IA'), encode(sha256(convert_to('null-blob', 'UTF8')), 'hex'), '10', NULL);
  v := pg_temp.claim('IB', false);
  RETURN pg_temp.pass((ra ->> 'error') = 'computer_not_active' AND (rb ->> 'error') = 'computer_not_active'
                      AND (v ->> 'ok') = 'true' AND pg_temp.active() = pg_temp.f('IB') AND pg_temp.moves() = 0,
                      jsonb_build_object('deal', ra, 'register', rb, 'first_claim', v)::text);"""
CASES['c2_same'] = """
  PERFORM pg_temp.switch(true);
  UPDATE public.cloud_autosave_settings SET active_since = timestamptz '2026-01-01 00:00:00+00' WHERE user_id = pg_temp.f('A');
  x_t := timestamptz '2026-01-01 00:00:00+00';
  v := pg_temp.claim('IA', true);
  RETURN pg_temp.pass((v ->> 'ok') = 'true' AND NOT v ? 'replaced' AND pg_temp.moves() = 0 AND pg_temp.notices() = 0
                      AND (SELECT active_since FROM public.cloud_autosave_settings WHERE user_id = pg_temp.f('A')) = x_t, v::text);"""
CASES['c2_not_entitled'] = """
  PERFORM pg_temp.switch(true);
  ra := pg_temp.onoff(false, 'IA');
  v := pg_temp.claim('IB', true);
  RETURN pg_temp.pass((ra ->> 'success') = 'true' AND (v ->> 'error') = 'not_entitled' AND pg_temp.moves() = 0,
                      jsonb_build_object('off', ra, 'claim', v)::text);"""
CASES['c2_scrubs_nothing'] = """
  PERFORM pg_temp.switch(true);
  before := pg_temp.fp();
  v := pg_temp.claim('IB', true);
  after := pg_temp.fp();
  RETURN pg_temp.pass((v ->> 'ok') = 'true' AND before = after, jsonb_build_object('claim', v, 'unchanged', before = after)::text);"""
CASES['c2b_backfill'] = """
  EXECUTE (SELECT s FROM pg_temp.s1_sql WHERE k = 'backfill');
  v := jsonb_build_object(
    'latest', (SELECT active_install_id FROM public.cloud_autosave_settings WHERE user_id = pg_temp.f('bf_1')) = pg_temp.f('bf_1_i2'),
    'tie_lowest', (SELECT active_install_id FROM public.cloud_autosave_settings WHERE user_id = pg_temp.f('bf_2'))
                  = least(pg_temp.f('bf_2_i1'), pg_temp.f('bf_2_i2')),
    'removed_ignored', (SELECT active_install_id FROM public.cloud_autosave_settings WHERE user_id = pg_temp.f('bf_3')) = pg_temp.f('bf_3_i1'),
    'disabled_null', (SELECT active_install_id FROM public.cloud_autosave_settings WHERE user_id = pg_temp.f('bf_4')) IS NULL,
    'no_deal_null', (SELECT active_install_id FROM public.cloud_autosave_settings WHERE user_id = pg_temp.f('bf_5')) IS NULL,
    'set_kept', (SELECT active_install_id FROM public.cloud_autosave_settings WHERE user_id = pg_temp.f('bf_6')) = pg_temp.f('bf_6_i1'),
    'max_not_min', (SELECT active_install_id FROM public.cloud_autosave_settings WHERE user_id = pg_temp.f('bf_7')) = pg_temp.f('bf_7_i2'));
  RETURN pg_temp.pass(NOT EXISTS (SELECT 1 FROM jsonb_each(v) e WHERE e.value <> 'true'::jsonb), v::text);"""
CASES['c3_clear'] = """
  PERFORM pg_temp.switch(true);
  ra := pg_temp.onoff(false, 'IA');
  x := pg_temp.active();
  rb := pg_temp.onoff(true, NULL);
  v := pg_temp.claim('IB', false);
  RETURN pg_temp.pass((ra ->> 'success') = 'true' AND x IS NULL AND (rb ->> 'success') = 'true' AND (v ->> 'ok') = 'true'
                      AND pg_temp.active() = pg_temp.f('IB'), jsonb_build_object('off', ra, 'on', rb, 'claim', v)::text);"""
CASES['c3_other_refused'] = """
  PERFORM pg_temp.switch(true);
  before := pg_temp.fp();
  v := pg_temp.onoff(false, 'IB');
  after := pg_temp.fp();
  RETURN pg_temp.pass((v ->> 'error') = 'computer_not_active' AND before = after AND pg_temp.enabled() AND pg_temp.active() = pg_temp.f('IA'),
                      jsonb_build_object('off', v, 'unchanged', before = after)::text);"""
CASES['c3_install_required'] = """
  PERFORM pg_temp.switch(true);
  before := pg_temp.fp();
  v := pg_temp.onoff(false, NULL);
  after := pg_temp.fp();
  RETURN pg_temp.pass((v ->> 'error') = 'install_required' AND before = after AND pg_temp.enabled(), v::text);"""
CASES['c3_active_turns_off'] = """
  PERFORM pg_temp.switch(true);
  v := pg_temp.onoff(false, 'IA');
  RETURN pg_temp.pass((v ->> 'success') = 'true' AND pg_temp.deals() = 0 AND NOT pg_temp.enabled() AND pg_temp.active() IS NULL, v::text);"""
CASES['c3_switch_off_any'] = """
  PERFORM pg_temp.switch(false);
  v := pg_temp.onoff(false, 'IB');
  RETURN pg_temp.pass((v ->> 'success') = 'true' AND pg_temp.deals() = 0 AND pg_temp.active() IS NULL, v::text);"""
CASES['c3c_unlicensed'] = """
  PERFORM pg_temp.switch(true);
  UPDATE public.member_addons SET revoked_at = now() WHERE user_id = pg_temp.f('A') AND addon_key = 'cloud_autosave';
  v := pg_temp.onoff(false, 'IB');
  RETURN pg_temp.pass((v ->> 'success') = 'true' AND pg_temp.deals() = 0
                      AND NOT EXISTS (SELECT 1 FROM public.cloud_blobs b WHERE b.owner_user_id = pg_temp.f('A') AND b.purge_requested_at IS NULL),
                      v::text);"""
CASES['c4_allowed'] = """
  PERFORM pg_temp.switch(true);
  v := jsonb_build_object(
    'delete_deal', pg_temp.call('cloud_delete_deal', '%L::uuid, %L::uuid', pg_temp.s('A'), pg_temp.s('dB')),
    'purge_now', pg_temp.call('cloud_purge_deal_now', '%L::uuid, %L::uuid', pg_temp.s('A'), pg_temp.s('dB')),
    'delete_install', pg_temp.call('cloud_delete_install', '%L::uuid, %L::uuid', pg_temp.s('A'), pg_temp.s('IC')),
    'reclaim', pg_temp.call('cloud_reclaim_install', '%L::uuid, %L::uuid', pg_temp.s('A'), pg_temp.s('IC')),
    'restore', pg_temp.call('cloud_todo_restore', '%L::uuid, %L::text, %L::uuid', pg_temp.s('A'), 'deal', pg_temp.s('dC')),
    'list_rows', pg_temp.call('cloud_list_install_rows', '%L::uuid, %L::uuid, %L::text, %L::uuid, %L::integer', pg_temp.s('A'), pg_temp.s('IB'), 'deal', NULL, '10'),
    'state', pg_temp.state());
  RETURN pg_temp.pass(v::text NOT LIKE '%computer_not_active%' AND v::text NOT LIKE '%ERR %'
                      AND (v -> 'delete_deal' ->> 'ok') = 'true' AND (v -> 'delete_install' ->> 'success') = 'true'
                      AND (v -> 'reclaim' ->> 'ok') = 'true', v::text);"""
CASES['c_notice_jobs'] = """
  PERFORM pg_temp.switch(true);
  PERFORM pg_temp.claim('IB', true);
  ra := pg_temp.j(pg_temp.call_as(pg_temp.f('A'), 'SELECT public.cloud_computer_move_notice_claim(10)'));
  rb := pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.cloud_computer_move_notice_claim(10)', 'service_role'));
  v := pg_temp.j(pg_temp.call_as(NULL, format('SELECT to_jsonb(public.cloud_computer_move_notice_done(%L::uuid, 1, %L, NULL))',
                                             (SELECT n.id FROM public.cloud_computer_move_notices n WHERE n.user_id = pg_temp.f('A')), 'sent'), 'service_role'));
  RETURN pg_temp.pass(ra::text LIKE '%ERR 42501%'
                      AND (SELECT count(*) FROM jsonb_array_elements(rb) e WHERE e ->> 'user_id' = pg_temp.s('A')) = 1
                      AND v = 'true'::jsonb,
                      -- the service claim is database-wide: record its length and fixture A's share, never its rows
                      jsonb_build_object('authenticated_refused', ra::text LIKE '%ERR 42501%', 'service_type', jsonb_typeof(rb),
                                         'service_rows', CASE WHEN jsonb_typeof(rb) = 'array' THEN jsonb_array_length(rb) END,
                                         'service_rows_of_a', (SELECT count(*) FROM jsonb_array_elements(CASE WHEN jsonb_typeof(rb) = 'array' THEN rb ELSE '[]'::jsonb END) e
                                                                WHERE e ->> 'user_id' = pg_temp.s('A')),
                                         'done', v)::text);"""

ORDER = list(CASES)
for _, _, _, primary in MUTANTS:
    assert primary in CASES, primary

HELPERS = r"""
CREATE TEMP TABLE s1_out (k text PRIMARY KEY, v jsonb) ON COMMIT DROP;
CREATE TEMP TABLE s1_fx (k text PRIMARY KEY, v uuid) ON COMMIT DROP;
CREATE TEMP TABLE s1_sql (k text PRIMARY KEY, s text) ON COMMIT DROP;
CREATE FUNCTION pg_temp.rec(k text, v jsonb) RETURNS void LANGUAGE sql AS $h$
  INSERT INTO pg_temp.s1_out VALUES (k, v) ON CONFLICT (k) DO UPDATE SET v = excluded.v
$h$;
CREATE FUNCTION pg_temp.f(k text) RETURNS uuid LANGUAGE sql STABLE AS $h$ SELECT v FROM pg_temp.s1_fx WHERE s1_fx.k = f.k $h$;
CREATE FUNCTION pg_temp.s(k text) RETURNS text LANGUAGE sql STABLE AS $h$ SELECT v::text FROM pg_temp.s1_fx WHERE s1_fx.k = s.k $h$;
CREATE FUNCTION pg_temp.fx(n text) RETURNS uuid LANGUAGE sql IMMUTABLE AS $h$ SELECT md5('p4263:sync2-s1-harness:' || n)::uuid $h$;
CREATE FUNCTION pg_temp.h(t text) RETURNS text LANGUAGE sql IMMUTABLE AS $h$ SELECT encode(sha256(convert_to(t, 'UTF8')), 'hex') $h$;
CREATE FUNCTION pg_temp.j(t text) RETURNS jsonb LANGUAGE plpgsql IMMUTABLE AS $h$
BEGIN RETURN t::jsonb; EXCEPTION WHEN OTHERS THEN RETURN to_jsonb(t); END $h$;
CREATE FUNCTION pg_temp.pass(c boolean, detail text) RETURNS text LANGUAGE sql IMMUTABLE AS $h$
  SELECT CASE WHEN coalesce(c, false) THEN 'PASS' ELSE 'FAIL: ' || coalesce(left(detail, 900), '-') END
$h$;
CREATE FUNCTION pg_temp.clear_claims() RETURNS void LANGUAGE plpgsql AS $h$
BEGIN
  PERFORM set_config('request.jwt.claims', '', true);
  PERFORM set_config('request.jwt.claim.sub', '', true);
  PERFORM set_config('request.jwt.claim.role', '', true);
END $h$;
-- One statement as an API role with the user's claims (own subtransaction); an error returns 'ERR <sqlstate> <message>'.
CREATE FUNCTION pg_temp.call_as(u uuid, q text, r text DEFAULT 'authenticated') RETURNS text LANGUAGE plpgsql AS $h$
DECLARE j jsonb;
BEGIN
  BEGIN
    PERFORM set_config('request.jwt.claims', json_build_object('sub', u, 'role', r)::text, true);
    PERFORM set_config('request.jwt.claim.sub', coalesce(u::text, ''), true);
    PERFORM set_config('request.jwt.claim.role', r, true);
    EXECUTE format('SET LOCAL ROLE %I', r);
    EXECUTE q INTO j;
    EXECUTE 'RESET ROLE';
    PERFORM pg_temp.clear_claims();
    RETURN coalesce(j::text, 'null');
  EXCEPTION WHEN OTHERS THEN
    EXECUTE 'RESET ROLE';
    PERFORM pg_temp.clear_claims();
    RETURN 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200);
  END;
END $h$;
-- public.<fn>(args) as the fixture user; args is a format() list of %L placeholders.
CREATE FUNCTION pg_temp.call(fn text, args text, VARIADIC vals text[]) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE q text := 'SELECT to_jsonb(public.' || quote_ident(fn) || '(' || args || '))';
BEGIN
  q := format(q, VARIADIC vals);
  RETURN pg_temp.j(pg_temp.call_as(pg_temp.f('A'), q));
END $h$;
CREATE FUNCTION pg_temp.claim(inst text, rep boolean) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.call('cloud_claim_install', '%L::uuid, %L::uuid, %L::boolean', pg_temp.s('A'), pg_temp.s(inst), rep::text)
$h$;
CREATE FUNCTION pg_temp.onoff(en boolean, inst text) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.call('set_my_cloud_autosave', '%L::uuid, %L::boolean, %L::integer, %L::uuid', pg_temp.s('A'), en::text, '1',
                      CASE WHEN inst IS NULL THEN NULL ELSE pg_temp.s(inst) END)
$h$;
CREATE FUNCTION pg_temp.state() RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.j(pg_temp.call_as(pg_temp.f('A'), 'SELECT public.get_my_cloud_autosave_state()'))
$h$;
CREATE FUNCTION pg_temp.switch(on_ boolean) RETURNS void LANGUAGE sql AS $h$
  UPDATE public.cloud_release_switches SET one_computer = on_ WHERE id
$h$;
CREATE FUNCTION pg_temp.active() RETURNS uuid LANGUAGE sql AS $h$
  SELECT active_install_id FROM public.cloud_autosave_settings WHERE user_id = pg_temp.f('A')
$h$;
CREATE FUNCTION pg_temp.enabled() RETURNS boolean LANGUAGE sql AS $h$
  SELECT enabled FROM public.cloud_autosave_settings WHERE user_id = pg_temp.f('A')
$h$;
CREATE FUNCTION pg_temp.moves() RETURNS bigint LANGUAGE sql AS $h$
  SELECT count(*) FROM public.cloud_computer_moves WHERE owner_user_id = pg_temp.f('A')
$h$;
CREATE FUNCTION pg_temp.notices() RETURNS bigint LANGUAGE sql AS $h$
  SELECT count(*) FROM public.cloud_computer_move_notices WHERE user_id = pg_temp.f('A')
$h$;
CREATE FUNCTION pg_temp.deals() RETURNS bigint LANGUAGE sql AS $h$
  SELECT count(*) FROM public.cloud_deals WHERE owner_user_id = pg_temp.f('A')
$h$;
-- Fingerprint of everything the fixture user has online (rows and their versions, removal and save times).
CREATE FUNCTION pg_temp.fp() RETURNS text LANGUAGE sql AS $h$
  SELECT md5(concat_ws('|',
    (SELECT string_agg(concat_ws(',', d.id, d.version, d.removed_at, d.last_synced_at, d.last_full_sync_at, d.content_hash), ';' ORDER BY d.id)
       FROM public.cloud_deals d WHERE d.owner_user_id = pg_temp.f('A')),
    (SELECT string_agg(concat_ws(',', p.id, p.version, p.removed_at, p.content_hash), ';' ORDER BY p.id)
       FROM public.cloud_deal_parties p WHERE p.owner_user_id = pg_temp.f('A')),
    (SELECT string_agg(concat_ws(',', m.id, m.version, m.removed_at, m.content_hash), ';' ORDER BY m.id)
       FROM public.cloud_deal_messages m WHERE m.owner_user_id = pg_temp.f('A')),
    (SELECT string_agg(concat_ws(',', f.id, f.version, f.removed_at, f.blob_id), ';' ORDER BY f.id)
       FROM public.cloud_deal_files f WHERE f.owner_user_id = pg_temp.f('A')),
    (SELECT string_agg(concat_ws(',', b.id, b.uploaded_at, b.purge_requested_at), ';' ORDER BY b.id)
       FROM public.cloud_blobs b WHERE b.owner_user_id = pg_temp.f('A')),
    (SELECT count(*) FROM public.cloud_todo_ops o WHERE o.owner_user_id = pg_temp.f('A')),
    (SELECT count(*) FROM public.cloud_todo_history t WHERE t.owner_user_id = pg_temp.f('A')),
    (SELECT string_agg(concat_ws(',', c.id, c.change_seq, c.removed_at), ';' ORDER BY c.id)
       FROM public.cloud_deal_checklists c WHERE c.owner_user_id = pg_temp.f('A'))))
$h$;
CREATE FUNCTION pg_temp.nowt() RETURNS text LANGUAGE sql VOLATILE AS $h$
  SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"')
$h$;
CREATE FUNCTION pg_temp.dp(inst text, lid text) RETURNS text LANGUAGE sql IMMUTABLE AS $h$
  SELECT jsonb_build_object('source_install_id', inst, 'local_id', lid, 'content_hash', pg_temp.h(lid))::text
$h$;
CREATE FUNCTION pg_temp.clop(deal uuid, lid text) RETURNS text LANGUAGE sql IMMUTABLE AS $h$
  SELECT jsonb_build_array(jsonb_build_object('op_id', md5('p4263:sync2-s1-op:' || lid)::uuid, 'kind', 'create_checklist',
                                              'deal_id', deal, 'local_id', lid, 'template_id', 'c1-template'))::text
$h$;
CREATE FUNCTION pg_temp.rows(lid text) RETURNS text LANGUAGE sql IMMUTABLE AS $h$
  SELECT jsonb_build_array(jsonb_build_object('local_id', lid, 'content_hash', pg_temp.h(lid)))::text
$h$;
CREATE FUNCTION pg_temp.mrows(lid text) RETURNS text LANGUAGE sql IMMUTABLE AS $h$
  SELECT jsonb_build_array(jsonb_build_object('local_id', lid, 'content_hash', pg_temp.h(lid), 'channel_kind', 'email',
                                              'hidden_from_export', false))::text
$h$;
"""

FIXTURES = r"""
-- Fixture user A: licensed through an organization on the team plan, Keepr Cloud on (notice 1). Installs IA, IB, IC.
-- Deals dA (IA), dB (IB), dC (IC) with one party each and a message on dA and dB, one registered blob of IA, all saved
-- while one_computer is off; then IA claims (first computer). Backfill users bf_1 .. bf_6 (rows written directly).
DO $fx$
DECLARE A uuid := pg_temp.fx('A'); O uuid := pg_temp.fx('O'); r jsonb; n int;
BEGIN
  INSERT INTO pg_temp.s1_fx SELECT k, pg_temp.fx(k) FROM unnest(ARRAY['A', 'O', 'M', 'IA', 'IB', 'IC']) k;
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  SELECT pg_temp.fx(k), 'p4263-s1-' || substr(md5('s1-harness'), 1, 8) || '-' || lower(k) || '@example.test', 'authenticated', 'authenticated',
         '00000000-0000-0000-0000-000000000000', '{"provider":"email"}', '{}', now(), now()
    FROM unnest(ARRAY['A', 'bf_1', 'bf_2', 'bf_3', 'bf_4', 'bf_5', 'bf_6', 'bf_7']) k;
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  VALUES (A, 'p4263-s1-' || substr(md5('s1-harness'), 1, 8) || '-a@example.test', 'email', A::text, 'Fixture s1') ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug) VALUES (O, 'Fixture s1', 'p4263-s1-' || substr(md5('s1-harness'), 1, 8));
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status) VALUES (pg_temp.fx('M'), O, A, 'agent', 'active');
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (O, (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1), '{"cloud_autosave_assignable":{"enabled":true}}');
  SET LOCAL session_replication_role = origin;
  -- messages_upload on in this transaction only: with 20261123130000 applied, cloud_upsert_messages refuses feature_off
  -- while it is off, and the fixture's message write would stop the call (it rolls back with the call, as the other
  -- folders' fixtures do)
  UPDATE public.cloud_release_switches SET one_computer = false, messages_upload = true WHERE id;
  r := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.assign_member_addon(%L::uuid, %L::uuid, %L, true, NULL::timestamptz)', O, A, 'cloud_autosave'), 'service_role'));
  IF r ->> 'state' IS DISTINCT FROM 'assigned' THEN RAISE EXCEPTION 'FIXTURE assign failed: %', r; END IF;
  r := pg_temp.onoff(true, NULL);
  IF r ->> 'success' IS DISTINCT FROM 'true' THEN RAISE EXCEPTION 'FIXTURE enable failed: %', r; END IF;
  FOREACH n IN ARRAY ARRAY[1, 2, 3] LOOP
    r := pg_temp.call('cloud_upsert_deal', '%L::uuid, %L::jsonb', A::text,
                      pg_temp.dp(pg_temp.s((ARRAY['IA', 'IB', 'IC'])[n]), 'fx-deal-' || n));
    IF r -> 'results' -> 0 ->> 'status' IS DISTINCT FROM 'applied' THEN RAISE EXCEPTION 'FIXTURE deal % failed: %', n, r; END IF;
    INSERT INTO pg_temp.s1_fx VALUES ((ARRAY['dA', 'dB', 'dC'])[n], (r -> 'results' -> 0 ->> 'cloud_id')::uuid);
    r := pg_temp.call('cloud_upsert_parties', '%L::uuid, %L::uuid, %L::uuid, %L::jsonb', A::text, pg_temp.f((ARRAY['IA', 'IB', 'IC'])[n])::text,
                      pg_temp.f((ARRAY['dA', 'dB', 'dC'])[n])::text, pg_temp.rows('fx-party-' || n));
    IF r -> 'results' -> 0 ->> 'status' IS DISTINCT FROM 'applied' THEN RAISE EXCEPTION 'FIXTURE party % failed: %', n, r; END IF;
    INSERT INTO pg_temp.s1_fx VALUES ((ARRAY['pA', 'pB', 'pC'])[n], (r -> 'results' -> 0 ->> 'cloud_id')::uuid);
  END LOOP;
  r := pg_temp.call('cloud_upsert_messages', '%L::uuid, %L::uuid, %L::uuid, %L::jsonb', A::text, pg_temp.f('IA')::text, pg_temp.f('dA')::text, pg_temp.mrows('fx-m-a'));
  IF r -> 'results' -> 0 ->> 'status' IS DISTINCT FROM 'applied' THEN RAISE EXCEPTION 'FIXTURE message failed: %', r; END IF;
  r := pg_temp.call('cloud_upsert_messages', '%L::uuid, %L::uuid, %L::uuid, %L::jsonb', A::text, pg_temp.f('IB')::text, pg_temp.f('dB')::text, pg_temp.mrows('fx-m-b'));
  r := pg_temp.call('cloud_register_blob', '%L::uuid, %L::uuid, %L::text, %L::bigint, %L::text', A::text, pg_temp.f('IA')::text,
                    pg_temp.h('fx-blob-a'), '10', NULL);
  IF r ->> 'state' IS DISTINCT FROM 'new' THEN RAISE EXCEPTION 'FIXTURE blob failed: %', r; END IF;
  INSERT INTO pg_temp.s1_fx VALUES ('bA', (r ->> 'blob_id')::uuid);
  UPDATE public.cloud_autosave_settings SET active_install_id = NULL, active_since = NULL WHERE user_id = A;
  r := pg_temp.claim('IA', false);
  IF r ->> 'ok' IS DISTINCT FROM 'true' OR pg_temp.active() IS DISTINCT FROM pg_temp.f('IA') THEN RAISE EXCEPTION 'FIXTURE claim failed: %', r; END IF;
  -- backfill users: settings and deals written directly (owner role); one deal per (user, install), except bf_7_i2 (two)
  INSERT INTO pg_temp.s1_fx SELECT k, pg_temp.fx(k) FROM unnest(ARRAY['bf_1', 'bf_2', 'bf_3', 'bf_4', 'bf_5', 'bf_6', 'bf_7',
    'bf_1_i1', 'bf_1_i2', 'bf_1_i3', 'bf_2_i1', 'bf_2_i2', 'bf_3_i1', 'bf_3_i2', 'bf_4_i1', 'bf_6_i1', 'bf_6_i2',
    'bf_7_i1', 'bf_7_i2', 'bf_7_i3']) k;
  INSERT INTO public.cloud_autosave_settings (user_id, enabled, notice_version, accepted_at, active_install_id)
  VALUES (pg_temp.f('bf_1'), true, 1, now(), NULL), (pg_temp.f('bf_2'), true, 1, now(), NULL), (pg_temp.f('bf_3'), true, 1, now(), NULL),
         (pg_temp.f('bf_4'), false, 1, now(), NULL), (pg_temp.f('bf_5'), true, 1, now(), NULL), (pg_temp.f('bf_6'), true, 1, now(), pg_temp.f('bf_6_i1')),
         (pg_temp.f('bf_7'), true, 1, now(), NULL);
  INSERT INTO public.cloud_deals (owner_user_id, source_install_id, local_transaction_id, content_hash, last_synced_at, removed_at)
  VALUES (pg_temp.f('bf_1'), pg_temp.f('bf_1_i1'), 'bf-1-1', pg_temp.h('a'), now() - interval '3 days', NULL),
         (pg_temp.f('bf_1'), pg_temp.f('bf_1_i2'), 'bf-1-2', pg_temp.h('b'), now() - interval '1 day', NULL),
         (pg_temp.f('bf_1'), pg_temp.f('bf_1_i3'), 'bf-1-3', pg_temp.h('c'), now() - interval '2 days', NULL),
         (pg_temp.f('bf_2'), pg_temp.f('bf_2_i1'), 'bf-2-1', pg_temp.h('d'), timestamptz '2026-11-01 00:00:00+00', NULL),
         (pg_temp.f('bf_2'), pg_temp.f('bf_2_i2'), 'bf-2-2', pg_temp.h('e'), timestamptz '2026-11-01 00:00:00+00', NULL),
         (pg_temp.f('bf_3'), pg_temp.f('bf_3_i1'), 'bf-3-1', pg_temp.h('f'), now() - interval '2 days', NULL),
         (pg_temp.f('bf_3'), pg_temp.f('bf_3_i2'), 'bf-3-2', pg_temp.h('g'), now() - interval '1 hour', now()),
         (pg_temp.f('bf_4'), pg_temp.f('bf_4_i1'), 'bf-4-1', pg_temp.h('h'), now(), NULL),
         (pg_temp.f('bf_6'), pg_temp.f('bf_6_i2'), 'bf-6-2', pg_temp.h('i'), now(), NULL),
         -- bf_7: bf_7_i2 holds both the newest deal and an older one; bf_7_i1 sits in between, bf_7_i3 is oldest.
         -- greatest max(last_synced_at) picks bf_7_i2; greatest min(last_synced_at) would pick bf_7_i1.
         (pg_temp.f('bf_7'), pg_temp.f('bf_7_i1'), 'bf-7-1', pg_temp.h('j'), now() - interval '24 hours', NULL),
         (pg_temp.f('bf_7'), pg_temp.f('bf_7_i2'), 'bf-7-2a', pg_temp.h('k'), now() - interval '36 hours', NULL),
         (pg_temp.f('bf_7'), pg_temp.f('bf_7_i2'), 'bf-7-2b', pg_temp.h('l'), now() - interval '1 hours', NULL),
         (pg_temp.f('bf_7'), pg_temp.f('bf_7_i3'), 'bf-7-3', pg_temp.h('m'), now() - interval '48 hours', NULL);
END
$fx$;
"""


def case_fn(cid, body):
    return (f"CREATE FUNCTION pg_temp.{cid}() RETURNS text LANGUAGE plpgsql AS $c$\n"
            "DECLARE v jsonb; ra jsonb; rb jsonb; before text; after text; x uuid; x_t timestamptz;\nBEGIN"
            + body + "\nEND $c$;\n")


def run_cases(var):
    """plpgsql that runs every case, each in a subtransaction that is undone, results into the jsonb variable var."""
    return ''.join(f"""    BEGIN
      res := pg_temp.{c}();
      RAISE EXCEPTION 'undo-case';
    EXCEPTION WHEN OTHERS THEN
      IF SQLERRM <> 'undo-case' THEN res := 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 400); END IF;
    END;
    {var} := {var} || jsonb_build_object('{c}', res);
""" for c in ORDER)


def dq(s, tag):
    assert tag not in s
    return tag + '\n' + s + '\n' + tag


mut_blocks = []
for i, (mid, fn, stmts, primary) in enumerate(MUTANTS):
    if fn is None:  # the backfill rule: the case reads its statement from s1_sql
        (old_, new_), = stmts
        apply_ = (f"    UPDATE pg_temp.s1_sql SET s = replace(s, '{old_}', '{new_}') WHERE k = 'backfill';\n"
                  f"    applied := (SELECT strpos(s, '{new_}') > 0 FROM pg_temp.s1_sql WHERE k = 'backfill');\n")
    else:
        sig = 'public.' + fn + '(' + (HEAD.get(fn, (None, None))[1] if fn in HEAD else CREATED[fn]).replace(' ', '') + ')'
        apply_ = ''.join(f"    EXECUTE {dq(s, f'$mu{i}_{k}$')};\n" for k, s in enumerate(stmts)) + \
            f"    applied := (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('{sig}')) IS DISTINCT FROM '{NEW_MD5[fn]}';\n"
    mut_blocks.append(f"""  -- {mid} (primary control {primary})
  BEGIN
    o := '{{}}';
{apply_}    IF applied IS NOT TRUE THEN RAISE EXCEPTION 'MUTATION NOT APPLIED'; END IF;
{run_cases('o')}    RAISE EXCEPTION 'undo-mutant';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-mutant' THEN o := o || jsonb_build_object('error', SQLERRM); END IF;
  END;
  PERFORM pg_temp.rec('mutant:{mid}', o || jsonb_build_object('applied', applied, 'primary', '{primary}'));
""")

HARNESS = f"""-- harness-s1.sql (generated by {REL}/gen.py; do not hand-edit)
-- TEST DATABASE ONLY. This file ends in a rollback and must never be run on production.
-- BACKLOG-4263 sync 2.49, P1: run AFTER supabase/migrations/{S1_NAME} is applied (file md5 {md5(S1)}).
-- ONE call (~/.claude/bin/kt-sql harness-s1.sql) that ends in RAISE, so nothing persists. Order: guard (refuses any database
-- that is not the test database) -> applied check -> helpers and fixtures -> {len(ORDER)} controls, each in a subtransaction
-- that is undone -> {len(MUTANTS)} mutants, each proven installed before every control runs again under it -> the rollback file and
-- its post-check -> RAISE 'S1_RESULT <json>'. Afterwards: ~/.claude/bin/kt-sql -c "select extensions.pg_stat_statements_reset()".
-- Locks (every one is released by the final RAISE; lock_timeout 3s throughout):
--   row locks on the rows it inserts or changes: the fixture users (auth.users, public.users, organizations,
--     organization_members, organization_plans, member_addons, cloud_* rows of those users, one storage.objects row
--     inside c1_confirm, no file behind it) and the ONE row of
--     cloud_release_switches (its UPDATE makes the coordinator's switch flip wait until this call ends);
--   the mutants' CREATE OR REPLACE FUNCTION calls lock those pg_proc rows (only another replace of the same function
--     waits; callers keep the committed body);
--   last step only, right before the RAISE, the rollback file: ACCESS EXCLUSIVE on cloud_autosave_settings (DROP COLUMN),
--     cloud_release_switches, cloud_computer_moves and cloud_computer_move_notices (DROP TABLE), and, NOT MEASURED, very
--     likely ACCESS EXCLUSIVE on auth.users as well (dropping the two tables removes their foreign-key triggers on
--     auth.users); every reader and writer of auth.users waits for it (up to 3 s for the lock, then milliseconds);
--     ROW EXCLUSIVE plus a row lock on supabase_migrations.schema_migrations (the ledger row's DELETE).
DO $guard4263s1$
DECLARE n bigint := 0;
BEGIN
  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
  END IF;
  IF n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100 THEN
    RAISE EXCEPTION 'harness-s1.sql refuses to run: TEST DATABASE ONLY (production tracker rows present)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {GUARD_B}) THEN
    RAISE EXCEPTION 'harness-s1.sql refuses to run: TEST DATABASE ONLY (test database marker absent)';
  END IF;
{M1_HUNK}END
$guard4263s1$;
SET LOCAL lock_timeout = '3s';
DO $applied4263s1$
BEGIN
  IF (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('public.cloud_claim_install(uuid,uuid,boolean)')) IS DISTINCT FROM '{NEW_MD5['cloud_claim_install']}'
     OR (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('public.cloud_upsert_deal(uuid,jsonb)')) IS DISTINCT FROM '{NEW_MD5['cloud_upsert_deal']}' THEN
    RAISE EXCEPTION 'harness-s1.sql: migration 20261123100000 is not applied at this file''s text';
  END IF;
END
$applied4263s1$;
{HELPERS}
INSERT INTO pg_temp.s1_sql VALUES ('backfill', {dq(BACKFILL_FIXTURE, '$bf$')});
{FIXTURES}
""" + ''.join(case_fn(c, b) for c, b in CASES.items()) + f"""
DO $controls4263s1$
DECLARE res text; base jsonb := '{{}}'; o jsonb; applied boolean;
BEGIN
  PERFORM pg_temp.rec('t_start', to_jsonb(clock_timestamp()));
{run_cases('base')}  PERFORM pg_temp.rec('controls', base);
""" + ''.join(mut_blocks) + f"""  PERFORM pg_temp.rec('t_controls_end', to_jsonb(clock_timestamp()));
END
$controls4263s1$;
-- ================================================================ the rollback file, verbatim
-- The first statement of the block that runs the rollback refuses unless this file runs as ONE transaction: the temp
-- tables are ON COMMIT DROP, so under a transport that commits each statement they are gone here, and the block raises
-- before the EXECUTE (outside the handler below), so the rollback cannot run.
-- A later migration that replaced a function S1 wrote makes the rollback refuse by design. That state is read here
-- from the ledger and the function's body md5, not from the error: rollback_later_version is true only when ledger row
-- 20261123130000 exists AND cloud_upsert_messages is not at S1's body. rollback_declared_refusal is true only for the
-- rollback's own refusal for that function (P0001, its fixed text, matched here); the message itself is not recorded.
DO $rb4263s1$
DECLARE later boolean;
BEGIN
  IF to_regclass('pg_temp.s1_out') IS NULL THEN
    RAISE EXCEPTION 'harness-s1.sql must run as one transaction (pg_temp.s1_out is gone); the rollback step did not run';
  END IF;
  later := EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261123130000')
           AND (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = to_regprocedure('public.cloud_upsert_messages({nosp(HEAD['cloud_upsert_messages'][1])})'))
               IS DISTINCT FROM '{NEW_MD5['cloud_upsert_messages']}';
  PERFORM pg_temp.rec('rollback_later_version', to_jsonb(later));
  PERFORM pg_temp.rec('rollback_declared_refusal', to_jsonb(false));
  BEGIN
    EXECUTE {dq(ROLLBACK, '$rbq$')};
    PERFORM pg_temp.rec('rollback', to_jsonb('ok'::text));
  EXCEPTION WHEN OTHERS THEN
    PERFORM pg_temp.rec('rollback', to_jsonb('ERROR ' || SQLSTATE));
    PERFORM pg_temp.rec('rollback_declared_refusal', to_jsonb(SQLSTATE = 'P0001'
      AND SQLERRM LIKE 'ROLLBACK 20261123100000: public.cloud_upsert_messages({nosp(HEAD['cloud_upsert_messages'][1])}) is not at the body 20261123100000 wrote (md5 %)'));
  END;
END
$rb4263s1$;
DO $end4263s1$
BEGIN
  PERFORM pg_temp.rec('t_end', to_jsonb(clock_timestamp()));
  RAISE EXCEPTION 'S1_RESULT %', (SELECT jsonb_object_agg(k, v) FROM pg_temp.s1_out);
END
$end4263s1$;
"""

S1_VERSION, S1_LEDGER_NAME = S1_NAME[:14], S1_NAME[15:-4]
APPLY = f"""-- apply-{S1_VERSION}.sql (generated by {REL}/gen.py; do not hand-edit)
-- Migration: supabase/migrations/{S1_NAME}  file md5 {md5(S1)}
-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call. If the apply tool
-- writes the ledger row itself, remove the INSERT below.
-- Re-run: the migration text is re-runnable; the INSERT is not. When the ledger row already exists the INSERT fails
-- (duplicate version) and the whole call rolls back, so nothing changes (inferred from the ledger's version key; not run).
-- Then run supabase/tests/backlog-4263-prod/postcheck-{S1_VERSION}.sql (read-only; it requires this ledger row).

{S1}
INSERT INTO supabase_migrations.schema_migrations (version, name, statements)
VALUES ('{S1_VERSION}', '{S1_LEDGER_NAME}', ARRAY[]::text[]);
"""

OUTS = {os.path.join(HERE, f'apply-{S1_VERSION}.sql'): APPLY,
        os.path.join(HERE, 'rollback-20261123100000.sql'): ROLLBACK, os.path.join(HERE, 'harness-s1.sql'): HARNESS}
# two-session mutants (concurrency/run.sh --mutant): each is a NEW function under its own name (<name>_m4263); the live
# functions are never replaced. run.sh creates the one its case needs, the session files call it through a placeholder,
# and the trap drops it and checks that no *_m4263 function is left.
CC = os.path.join(HERE, 'concurrency')
CC_HEAD = ('-- {} (generated by ' + REL + '/gen.py; do not hand-edit). TEST DATABASE ONLY. Used by concurrency/run.sh --mutant;\n'
           '-- creates public.{} (a copy of the S1 function with one change) and nothing else; no API role may call it (the sessions\n'
           '-- call it as the owner with the fixture user\'s claims set). drop-mutants.sql removes it.\n')
GUARD_SQL = f"""DO $guard4263s1cc$
DECLARE n bigint := 0;
BEGIN
  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
  END IF;
  IF n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100 THEN
    RAISE EXCEPTION 'refuses to run: TEST DATABASE ONLY (production tracker rows present)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {GUARD_B}) THEN
    RAISE EXCEPTION 'refuses to run: TEST DATABASE ONLY (test database marker absent)';
  END IF;
{M1_HUNK_CC}END
$guard4263s1cc$;
"""
DEAL_GATE = gate_lines('cloud_upsert_deal', 'deal')
DEAL_LOCK = "  PERFORM 1 FROM public.cloud_autosave_settings WHERE user_id = v_uid FOR SHARE;\n"


def off_check():
    b = create(S1, 'set_my_cloud_autosave')[0]
    m = re.search(r'^  IF coalesce\(\(SELECT w\.one_computer .*?/\*SET:active:switch\*/\n(?:.*\n)*?  END IF;\n', b, re.M)
    assert m and 'computer_not_active' in m.group(0) and m.group(0).count('  END IF;\n') == 3, 'off check block'
    return m.group(0)


OFF_CHECK = off_check()
OFF_ANCHOR = "  IF p_enabled IS NULL THEN RETURN jsonb_build_object('success', false, 'error', 'invalid_input'); END IF;\n"
CC_MUTANTS = {  # file -> (function, its signature, mutated statement)
    # the claim's read of the active computer made BEFORE the INSERT ... ON CONFLICT that waits for a holder of the row,
    # and without FOR UPDATE. Serially it reads the committed state and refuses as the live code does. Removing FOR UPDATE
    # alone (the earlier mutant) is not a race mutant: the INSERT ... ON CONFLICT waits for a take-over's uncommitted
    # row version, and the read after it sees the committed state (measured on the dry-run database).
    'mutant-claim-read-before-lock.sql': ('cloud_claim_install', 'uuid, uuid, boolean', mutant(
        'cloud_claim_install', """  INSERT INTO public.cloud_autosave_settings (user_id) VALUES (v_uid) ON CONFLICT (user_id) DO NOTHING;
  SELECT x.active_install_id, x.active_since INTO v_old, v_since
    FROM public.cloud_autosave_settings x WHERE x.user_id = v_uid FOR UPDATE;                  /*CLAIM:lock*/
""", """  SELECT x.active_install_id, x.active_since INTO v_old, v_since
    FROM public.cloud_autosave_settings x WHERE x.user_id = v_uid;                  /*CLAIM:lock*/
  INSERT INTO public.cloud_autosave_settings (user_id) VALUES (v_uid) ON CONFLICT (user_id) DO NOTHING;
""")),
    'mutant-confirm-nolock.sql': ('cloud_confirm_blob', 'uuid, uuid, uuid', mutant(
        'cloud_confirm_blob', '  PERFORM 1 FROM public.cloud_autosave_settings WHERE user_id = v_uid FOR SHARE;                  /*LOCK:confirm*/\n', '')),
    # the turn-off's active check made BEFORE its settings lock (the read moved above the INSERT and the FOR UPDATE).
    # Serially it still refuses a computer that is not active; only a check that reads the old state while a take-over
    # holds the row lets the turn-off through, so R4's red shape needs the race (it replaces the earlier mutant that
    # removed the refusal outright and was red serially too).
    'mutant-off-check-before-lock.sql': ('set_my_cloud_autosave', 'uuid, boolean, integer, uuid', sub1(mutant(
        'set_my_cloud_autosave', OFF_CHECK, ''), OFF_ANCHOR, OFF_ANCHOR + '  IF NOT p_enabled THEN\n' + OFF_CHECK + '  END IF;\n')),
    # the writer's active gate checked before its settings lock (the race plan section 2.9 C-1 names)
    'mutant-deal-gate-before-lock.sql': ('cloud_upsert_deal', 'uuid, jsonb', sub1(mutant(
        'cloud_upsert_deal', DEAL_GATE, ''), DEAL_LOCK,
        sub1(DEAL_GATE, '(v_uid, v_inst)', "(v_uid, (p_deal ->> 'source_install_id')::uuid)") + DEAL_LOCK)),
}
MUTANT_SIGS = []
for _n, (_fn, _sig, _st) in CC_MUTANTS.items():
    _mn = _fn + '_m4263'
    hdr = f'CREATE OR REPLACE FUNCTION public.{_fn}('
    assert _st.startswith(hdr), _n
    body = 'CREATE FUNCTION public.' + _mn + '(' + _st[len(hdr):]
    assert body.count(f'public.{_fn}(') == 0, _n
    OUTS[os.path.join(CC, _n)] = (CC_HEAD.format(_n, _mn) + GUARD_SQL + body + '\n'
                                  + f'REVOKE ALL ON FUNCTION public.{_mn}({_sig}) FROM PUBLIC, anon, authenticated, service_role;\n')
    MUTANT_SIGS.append(f'public.{_mn}({_sig})')
OUTS[os.path.join(CC, 'guard.sql')] = ('-- guard.sql (generated by ' + REL + '/gen.py; do not hand-edit): run.sh puts this first in every file it sends.\n'
                                       + GUARD_SQL)
OUTS[os.path.join(CC, 'drop-mutants.sql')] = (
    '-- drop-mutants.sql (generated by ' + REL + '/gen.py; do not hand-edit). Drops every two-session mutant, then answers how many\n'
    "-- public.*_m4263 functions are left (must be 0). run.sh runs it from its trap after a --mutant run, and in cleanup mode.\n"
    + GUARD_SQL + ''.join(f'DROP FUNCTION IF EXISTS {sg};\n' for sg in MUTANT_SIGS)
    + "SELECT json_build_object('tag', 'left', 'left', (SELECT count(*) FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace\n"
    + "                                                  AND p.proname LIKE '%\\_m4263')) AS a;\n")


def unwrap(raw):
    """The harness's RAISE text from kt-sql's output: drop its 'kt-sql: ...' status lines; when what is left is the
    Management API's JSON body {"message": "..."}, take the message; otherwise (plain psql-style text) keep it."""
    text = '\n'.join(l for l in raw.replace('\r\n', '\n').split('\n') if not l.startswith('kt-sql: ')).strip()
    try:
        body = json.loads(text)
    except ValueError:
        return text
    if isinstance(body, dict) and isinstance(body.get('message'), str):
        return body['message']
    return text


GREEN_OK = False  # selftest's own control flips this to make report() count GREEN mutants as ok; it must then go red


def m1_declared(raw):
    """None unless the output is the guard's declared refusal (M1_MARKER, P0001); then (lines, ok): ok only when it names
    exactly M1_VERSION. Read as 'not applicable after 20261203100000 (declared)'."""
    text = raw
    for line in raw.replace('\r\n', '\n').split('\n'):
        try:
            j = json.loads(line)
        except ValueError:
            continue
        if isinstance(j, dict) and isinstance(j.get('message'), str):
            text = j['message']
            break
    m = re.search(r'P0001: ' + M1_MARKER + r' ', text)
    if not m:
        return None
    try:
        got, _ = json.JSONDecoder().raw_decode(text[m.end():])
    except ValueError:
        return [f'NOT OK: {M1_MARKER} is not complete JSON'], False
    if got != {'later_version': M1_VERSION}:
        return [f'NOT OK: {M1_MARKER} without the later version {M1_VERSION}: {json.dumps(got)[:120]}'], False
    return [f'not applicable after {M1_VERSION} (declared)'], True


def m1_selftest(texts):
    """the one-hunk proof (every changed stage file = its text as it ran plus M1_HUNK once) and the declared-refusal
    reading; returns the number of failed cases"""
    bad = 0
    for f, want in sorted(M1_OLD_MD5.items()):
        t = texts[f]
        hk = M1_HUNK_CC if f.startswith('concurrency/') else M1_HUNK
        ok = t.count(hk) == 1 and md5(t.replace(hk, '', 1)) == want
        bad += not ok
        print(('ok   ' if ok else 'FAIL ') + f'one hunk: {f}: new {md5(t)} minus the guard refusal = {want} as it ran')
    wrapj = lambda m: json.dumps({'message': 'Failed to run sql query: ERROR:  P0001: ' + m + '\nCONTEXT:  PL/pgSQL function inline_code_block line 12 at RAISE\n'}) + '\nkt-sql: HTTP 400\n'
    for label, raw, want in (('the declared refusal after 20261203100000', wrapj(M1_MARKER + ' ' + json.dumps({'later_version': M1_VERSION})), True),
                             ('the declared refusal naming another version', wrapj(M1_MARKER + ' ' + json.dumps({'later_version': '20261123170000'})), False),
                             ('the declared refusal without its JSON', wrapj(M1_MARKER + ' {'), False)):
        r = m1_declared(raw)
        ok = r is not None and r[1] is want and (not want or r[0] == [f'not applicable after {M1_VERSION} (declared)'])
        bad += not ok
        print(('ok   ' if ok else 'FAIL ') + f'm1 refusal: {label}: {r}')
    return bad


def report(raw):
    """(printed lines, ok). ok only when every control is PASS, every mutant is applied and RED on its primary control
    (FAIL:, not ERROR), no mutant carries an error, and the rollback step is ok. Anything unreadable is not ok."""
    declared = m1_declared(raw)
    if declared:
        return declared
    msg = unwrap(raw)
    i = msg.find('S1_RESULT ')
    if i < 0:
        return ['NOT OK: no S1_RESULT in the output: ' + msg[:300].replace('\n', ' ')], False
    try:
        res, _ = json.JSONDecoder().raw_decode(msg[i + len('S1_RESULT '):])
    except ValueError as e:
        return [f'NOT OK: S1_RESULT is not complete JSON ({e})'], False
    if not isinstance(res, dict) or not isinstance(res.get('controls'), dict):
        return ['NOT OK: S1_RESULT has no controls object'], False
    out, bad = [], 0
    for c in ORDER:
        r = res['controls'].get(c, 'missing')
        bad += r != 'PASS'
        out.append(('PASS ' if r == 'PASS' else 'FAIL ') + c + ('' if r == 'PASS' else ': ' + str(r)[:600]))
    for mid, _, _, primary in MUTANTS:
        o = res.get('mutant:' + mid)
        o = o if isinstance(o, dict) else {}
        red = sorted(c for c in ORDER if o.get(c, 'PASS') != 'PASS')
        ok = o.get('applied') is True and str(o.get(primary, '')).startswith('FAIL:') and 'error' not in o
        bad += not (ok or GREEN_OK)
        out.append(('RED  ' if ok else 'GREEN') + f' {mid}: applied={o.get("applied")} primary={primary} red={red}' + (f' error={o.get("error")}' if 'error' in o else ''))
    # the rollback step: 'ok' everywhere, except on a database where 20261123130000 replaced cloud_upsert_messages
    # (rollback_later_version, read from the ledger and the body md5): there its own refusal is the declared outcome
    rb, later, declared = res.get('rollback'), res.get('rollback_later_version') is True, res.get('rollback_declared_refusal') is True
    if later and rb == 'ERROR P0001' and declared:
        out.append('rollback: not applicable after 20261123130000 (declared)')
    else:
        out.append('rollback: ' + str(rb) + (' (after 20261123130000; not the declared refusal)' if later else '')
                   + (' (the declared refusal, but 20261123130000 is not there)' if declared and not later else ''))
        bad += 1 if (later or rb != 'ok' or declared) else 0
    out.append(f"time: {res.get('t_start')} -> {res.get('t_end')}")
    out.append(f'controls {len(ORDER)} mutants {len(MUTANTS)}: ' + ('OK' if not bad else f'NOT OK ({bad} not as expected)'))
    return out, not bad


def selftest():
    """Offline: report() on canned outputs in kt-sql's two shapes (verdict lines only, no row data). Returns failures."""
    def result(controls=None, mutants=None, rollback='ok', later=False, declared=False):
        r = {'t_start': '2026-11-23T07:21:22.908979+00:00', 't_end': '2026-11-23T07:21:26.300032+00:00', 'rollback': rollback,
             'rollback_later_version': later, 'rollback_declared_refusal': declared,
             'controls': {c: 'PASS' for c in ORDER}}
        r['controls'].update(controls or {})
        for mid, _, _, primary in MUTANTS:
            r['mutant:' + mid] = {**{c: 'PASS' for c in ORDER}, 'applied': True, primary: 'FAIL: {"x": 1}'}
        for mid, o in (mutants or {}).items():
            r['mutant:' + mid].update(o)
        return 'ERROR:  P0001: S1_RESULT ' + json.dumps(r) + '\nCONTEXT:  PL/pgSQL function inline_code_block line 4 at RAISE\n'
    plain = lambda m: m
    api = lambda m: json.dumps({'message': 'Failed to run sql query: ' + m}) + '\nkt-sql: HTTP 400\n'
    first_mid, first_primary = MUTANTS[0][0], MUTANTS[0][3]
    cases = [  # (label, raise text, expected ok, text the output must contain)
        ('all PASS / RED', result(), True, f'controls {len(ORDER)} mutants {len(MUTANTS)}: OK'),
        ('one GREEN mutant', result(mutants={'M_backfill_least_recent': {'c2b_backfill': 'PASS'}}), False, 'GREEN M_backfill_least_recent'),
        ('mutant not applied', result(mutants={first_mid: {'applied': False}}), False, f'GREEN {first_mid}: applied=False'),
        ('primary ERROR is not RED', result(mutants={first_mid: {first_primary: 'ERROR 42883 x'}}), False, f'GREEN {first_mid}'),
        ('mutant error key', result(mutants={first_mid: {'error': 'MUTATION NOT APPLIED'}}), False, 'error=MUTATION NOT APPLIED'),
        ('control ERROR', result(controls={ORDER[0]: 'ERROR P0001 boom'}), False, f'FAIL {ORDER[0]}: ERROR'),
        ('control FAIL', result(controls={'c2b_backfill': 'FAIL: {}'}), False, 'FAIL c2b_backfill'),
        ('rollback ERROR', result(rollback='ERROR 55P03'), False, 'rollback: ERROR'),
        ('with 130000: the declared refusal', result(rollback='ERROR P0001', later=True, declared=True), True, 'rollback: not applicable after 20261123130000 (declared)'),
        ('with 130000: the rollback succeeded', result(rollback='ok', later=True), False, 'not the declared refusal'),
        ('with 130000: another SQLSTATE', result(rollback='ERROR 55P03', later=True), False, 'not the declared refusal'),
        ('with 130000: another refusal (P0001)', result(rollback='ERROR P0001', later=True, declared=False), False, 'not the declared refusal'),
        ('without 130000: the declared refusal', result(rollback='ERROR P0001', declared=True), False, '20261123130000 is not there'),
        ('without 130000: the rollback succeeded', result(rollback='ok'), True, 'rollback: ok'),
        ('crash before result', 'ERROR:  P0001: harness-s1.sql refuses to run: TEST DATABASE ONLY\n', False, 'no S1_RESULT'),
        ('truncated result', result()[:4000], False, 'not complete JSON'),
        ('empty', '', False, 'no S1_RESULT'),
    ]
    fails = []
    for label, text, want, needle in cases:
        for shape, wrap in (('plain', plain), ('kt-sql json', api)):
            raw = wrap(text) if text else ('' if shape == 'plain' else '\nkt-sql: HTTP 400\n')
            try:
                lines, ok = report(raw)
            except Exception as e:  # a crash is a failure of the parser
                lines, ok = [f'CRASH {type(e).__name__}: {e}'], None
            got = '\n'.join(lines)
            good = ok is want and needle in got
            print(('ok   ' if good else 'FAIL ') + f'{label} [{shape}]: ok={ok}' + ('' if good else ' | ' + got[-300:]))
            fails += [] if good else [f'{label} [{shape}]']
    for label, raw in (('success-shaped array', '[{"x": 1}]'), ('API body without S1_RESULT', api('ERROR:  42P01: relation x does not exist'))):
        lines, ok = report(raw)
        good = ok is False
        print(('ok   ' if good else 'FAIL ') + f'{label}: ok={ok}')
        fails += [] if good else [label]
    return fails


if len(sys.argv) > 2 and sys.argv[1] == 'report':
    lines, ok = report(open(sys.argv[2], encoding='utf-8').read())
    print('\n'.join(lines))
    sys.exit(0 if ok else 1)
if len(sys.argv) > 1 and sys.argv[1] == 'selftest':
    if len(sys.argv) > 2 and sys.argv[2] == '--control-green-ok':  # the selftest's own control: must exit non-zero
        GREEN_OK = True
        print('MUTATION APPLIED report() counts GREEN mutants as ok')
    f = selftest()
    f += ['m1'] if m1_selftest({os.path.relpath(k, HERE): v for k, v in OUTS.items()}) else []
    print(f'selftest: {"all cases as expected" if not f else "FAILED: " + ", ".join(f)}')
    sys.exit(1 if f else 0)
if len(sys.argv) > 1 and sys.argv[1] == 'check':
    import importlib.util as _ilu
    _cs = _ilu.spec_from_file_location('call_shape4263', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'backlog-4263-sync2-t', 'call_shape.py'))
    call_shape = _ilu.module_from_spec(_cs); _cs.loader.exec_module(call_shape)
    _shape_ok = call_shape.gen_check(os.path.dirname(os.path.abspath(__file__)), {'harness-s1.sql': 'rolled_back', 'apply-20261123100000.sql': 'commits', 'rollback-20261123100000.sql': 'commits'})
    if not _shape_ok:
        sys.exit(1)
    diff = [os.path.relpath(k, REPO) for k, v in OUTS.items() if not os.path.exists(k) or open(k, encoding='utf-8').read() != v]
    print('differs: ' + ', '.join(diff) if diff else 'all generated files match')
    sys.exit(1 if diff else 0)
for k, v in OUTS.items():
    open(k, 'w', encoding='utf-8').write(v)
    print('written', os.path.relpath(k, REPO), md5(v), len(v.splitlines()), 'lines')
print('controls', len(ORDER), 'mutants', len(MUTANTS))
