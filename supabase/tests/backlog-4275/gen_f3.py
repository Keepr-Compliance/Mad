#!/usr/bin/env python3
"""BACKLOG-4275 PR-2b: migration 20261221115000 "attachments off" and its rolled-back controls.

Writes (python3 -I gen_f3.py):
  supabase/migrations/20261221115000_backlog_4275_files_off.sql     the migration
  supabase/tests/backlog-4275/apply-20261221115000.sql              the migration text unchanged, then its ledger row
  supabase/tests/backlog-4275/rollback-20261221115000.sql           puts the five functions and the storage INSERT policy
                                                                    back byte for byte, drops the new objects, deletes
                                                                    the ledger row
  supabase/tests/backlog-4275/harness-4275f3-*.sql                  staged rolled-back calls (WRITTEN, NOT SENT): s0 first

What the migration does:
  - _cloud_files_gate: a support (impersonation) session is refused ('impersonating'). Register, the writer, confirm and
    the storage helper all read the one gate.
  - _cloud_files_quota (the pending-cap leak rule): the cap counts every unconfirmed blob row, fenced or not, until the
    erase job deletes the row; counted bytes count every blob row of the person, fenced or not.
  - cloud_confirm_blob: the gate (an upload is not confirmed once attachments are off, the switch is off, the erase job
    is not live or the session is a support session).
  - New _cloud_files_upload_open(name): the storage INSERT policy's helper (the caller's own registered, unconfirmed,
    unfenced blob AND the gate open). The policy "Cloud deal files: owner uploads registered blob" is re-created with it.
  - New table cloud_file_purges (an attachments-off scrub owed above the in-call threshold).
  - New set_my_cloud_files(person, computer, on): on / off. Off scrubs every live file row of the person in the call, or,
    above the threshold while the erase job is live, owes it to the erase job's purge; every blob is fenced at once.
  - cloud_off_purge: the message batch counts each message's file text; when no message purge is owed, one attachments
    purge batch.
  - set_my_cloud_autosave: the turn-off byte measure counts file text; the in-call path clears an owed attachments purge.

  python3 -I gen_f3.py                 write the files
  python3 -I gen_f3.py check           regenerate in memory; fail if any written file differs or a static rule is red
  python3 -I gen_f3.py bodies          every body md5
  python3 -I gen_f3.py footprint       what the harness calls write, for the send note
  python3 -I gen_f3.py judge <answers> [s0]   verdict on the saved answers (all calls, or s0 alone)
  python3 -I gen_f3.py selftest [--control-green-ok]
"""
import hashlib
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4275'
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
lit = lambda s: "'" + s.replace("'", "''") + "'"

V = '20261221115000'
NAME = 'backlog_4275_files_off'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
PREV = '20261221110000'
NEXT_DAY = '20261222000000'   # a later 4275 version is any version after V and before this one
M_S0 = 'supabase/migrations/20261112190000_backlog_4236_cloud_autosave_schema.sql'
M_ONE = 'supabase/migrations/20261123100000_backlog_4263_one_computer.sql'
M_S3A = 'supabase/migrations/20261209100000_backlog_4271_message_scope_setting.sql'
M_F1 = 'supabase/migrations/20261221100000_backlog_4275_files_gate.sql'
M_F2 = 'supabase/migrations/20261221110000_backlog_4275_file_writes.sql'
F1_MD5 = 'f23f96514b2b81acc6c0d947363b4730'   # applied on the test database: must not move
F2_MD5 = '13ddd1f4'                           # prefix of the PR-2a migration file md5 (applied on the test database)

sys.path.insert(0, os.path.join(REPO, 'supabase', 'tests', 'backlog-4276'))
sys.path.insert(0, HERE)
from gen_t1 import edit  # noqa: E402
import gen_f1 as G1  # noqa: E402
import gen_f2 as G2  # noqa: E402

assert md5(rd(M_F1)) == F1_MD5, 'the PR-1 migration file moved'
assert md5(rd(M_F2)).startswith(F2_MD5) and rd(M_F2) == G2.MIGRATION, 'the PR-2a migration file moved'

stmt_of, prosrc = G2.stmt_of, G2.prosrc


def last_file(name):
    hit = None
    for f in sorted(os.listdir(os.path.join(REPO, 'supabase', 'migrations'))):
        if f.endswith('.sql') and f[:14] <= PREV and f'CREATE OR REPLACE FUNCTION public.{name}(' in rd('supabase/migrations/' + f):
            hit = 'supabase/migrations/' + f
    return hit


# ------------------------------------------------------------------------------------------------ the five statements today
OLD = {  # key -> (function name, file of its last definition, signature as pg_proc prints it, volatility)
    'gate': ('_cloud_files_gate', M_F2, 'public._cloud_files_gate(uuid,uuid)', 's'),
    'quota': ('_cloud_files_quota', M_F2, 'public._cloud_files_quota(uuid,text,bigint)', 's'),
    'confirm': ('cloud_confirm_blob', M_ONE, 'public.cloud_confirm_blob(uuid,uuid,uuid)', 'v'),
    'set': ('set_my_cloud_autosave', M_S3A, 'public.set_my_cloud_autosave(uuid,boolean,integer,uuid)', 'v'),
    'purge': ('cloud_off_purge', M_S3A, 'public.cloud_off_purge(uuid,boolean,integer)', 'v'),
}
SECDEF = {'gate': False, 'quota': False, 'confirm': True, 'set': True, 'purge': True}
OLD_STMT = {k: stmt_of(f, n) for k, (n, f, _, _) in OLD.items()}
OLD_PIN = {k: md5(prosrc(s)) for k, s in OLD_STMT.items()}
# the same bodies were read on the test database (kt-sql, 2026-12-22)
assert OLD_PIN == {'gate': 'df84a86a9e0dc9db2198165c79582f43', 'quota': '87c869ae8c7a17d045fca7416203edf8',
                   'confirm': '5d61fa5c5611035c62e46747e4b817b0', 'set': 'a24848f4d61353f179068e315c2e6e40',
                   'purge': 'a2779a66749fe4f60398d5ac1a09d311'}, OLD_PIN
for _k, (_n, _f, _, _) in OLD.items():
    assert last_file(_n) == _f, (_k, last_file(_n))
OLD_GRANTS = {k: s[s.index('\nREVOKE ALL ON FUNCTION') + 1:] for k, s in OLD_STMT.items()}
EXEC = {'gate': set(), 'quota': set(), 'confirm': {'authenticated'}, 'set': {'authenticated'}, 'purge': {'service_role'}}
for _k in OLD:
    assert OLD_GRANTS[_k].startswith(f'REVOKE ALL ON FUNCTION public.{OLD[_k][0]}(') and 'FROM PUBLIC, anon, authenticated, service_role;\n' in OLD_GRANTS[_k], _k
    for _r in ('authenticated', 'service_role'):
        assert (f'TO {_r};' in OLD_GRANTS[_k]) == (_r in EXEC[_k]), (_k, _r)

# the storage INSERT policy today (defined once, in the schema migration)
POLICY = 'Cloud deal files: owner uploads registered blob'


def _old_policy():
    t = rd(M_S0)
    i = t.index(f'DROP POLICY IF EXISTS "{POLICY}" ON storage.objects;\n')
    j = t.index('\n);\n', i) + 4
    assert t.count(f'"{POLICY}"') == 2
    return t[i:j]


OLD_POLICY_SQL = _old_policy()
assert OLD_POLICY_SQL.count('/*STO:ins:') == 3 and OLD_POLICY_SQL.endswith('/*STO:ins:blob*/\n);\n')
POLICY_SQL = edit(OLD_POLICY_SQL, '                 AND b.purge_requested_at IS NULL)                                 /*STO:ins:blob*/\n);\n',
                  '                 AND b.purge_requested_at IS NULL)                                 /*STO:ins:blob*/\n'
                  '  AND (SELECT public._cloud_files_upload_open(objects.name))                       /*STO:ins:open*/\n);\n', 'policy open')
POLICY_DEF = ("(SELECT p.with_check FROM pg_catalog.pg_policies p WHERE p.schemaname = 'storage' AND p.tablename = 'objects'"
              f" AND p.policyname = {lit(POLICY)} AND p.cmd = 'INSERT' AND p.roles = ARRAY['authenticated']::name[])")
POLICY_PARTS = ("bucket_id = 'cloud-deal-files'", 'split_part(', 'cloud_autosave_entitled()', 'b.uploaded_at IS NULL', 'b.purge_requested_at IS NULL')
_like = lambda s: "'%" + s.replace("'", "''").replace('_', '\\_') + "%'"
POLICY_OLD_OK = ' AND '.join(f'{POLICY_DEF} LIKE {_like(x)}' for x in POLICY_PARTS) + f" AND {POLICY_DEF} NOT LIKE {_like('_cloud_files_upload_open')}"
POLICY_NEW_OK = ' AND '.join(f'{POLICY_DEF} LIKE {_like(x)}' for x in POLICY_PARTS + ('_cloud_files_upload_open(objects.name)',))

# ------------------------------------------------------------------------------------------------ the new statements
TABLE = 'cloud_file_purges'
TABLE_SQL = f"""CREATE TABLE public.{TABLE} (
  owner_user_id uuid PRIMARY KEY REFERENCES auth.users (id) ON DELETE CASCADE,
  requested_at  timestamptz NOT NULL DEFAULT now(),
  bytes         bigint NOT NULL DEFAULT 0 CHECK (bytes >= 0)
);
ALTER TABLE public.{TABLE} ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.{TABLE} FROM PUBLIC, anon, authenticated, service_role;
REVOKE TRUNCATE ON TABLE public.{TABLE} FROM anon, authenticated;
"""


def _gate():
    s = OLD_STMT['gate']
    s = edit(s, "  IF public._cloud_install_removed(p_user_id, p_source_install_id) THEN                            /*FGATE:install*/\n",
             "  IF public._mcp_impersonating(p_user_id) IS NOT FALSE THEN                                         /*FGATE:support*/\n"
             "    RETURN 'impersonating';\n"
             "  END IF;\n"
             "  IF public._cloud_install_removed(p_user_id, p_source_install_id) THEN                            /*FGATE:install*/\n", 'gate support')
    return s


def _quota():
    s = OLD_STMT['quota']
    s = edit(s, "  SELECT coalesce(sum(b.size_bytes), 0), count(*) FILTER (WHERE b.uploaded_at IS NULL) INTO v_counted, v_pending\n"
                "    FROM public.cloud_blobs b\n"
                "   WHERE b.owner_user_id = p_user_id AND b.purge_requested_at IS NULL;                               /*QUOTA:counted*/\n",
             "  -- every blob row of the person until the erase job deletes it, fenced or not: a fenced row's bytes may still be\n"
             "  -- stored (a size-mismatch fence, an upload never confirmed), so it keeps its slot and its bytes count\n"
             "  SELECT coalesce(sum(b.size_bytes), 0), count(*) FILTER (WHERE b.uploaded_at IS NULL) INTO v_counted, v_pending\n"
             "    FROM public.cloud_blobs b\n"
             "   WHERE b.owner_user_id = p_user_id;                                                               /*QUOTA:counted*/\n", 'quota counted')
    return s


def _confirm():
    s = OLD_STMT['confirm']
    s = edit(s, '/*BODY:4263-s1*/', '/*BODY:4275-f3*/', 'confirm marker')
    s = edit(s, 'DECLARE v_uid uuid := auth.uid(); b record; v_size text; v_found boolean;\n',
             'DECLARE v_uid uuid := auth.uid(); b record; v_size text; v_found boolean; v_gate text;\n', 'confirm declare')
    s = edit(s, "    RETURN jsonb_build_object('ok', false, 'error', 'computer_not_active');\n  END IF;\n",
             "    RETURN jsonb_build_object('ok', false, 'error', 'computer_not_active');\n  END IF;\n"
             "  v_gate := public._cloud_files_gate(v_uid, p_source_install_id);                              /*GATE:files:confirm*/\n"
             "  IF v_gate IS NOT NULL THEN\n"
             "    RETURN jsonb_build_object('ok', false, 'error', v_gate);\n"
             "  END IF;\n", 'confirm gate')
    return s


def _set():
    s = OLD_STMT['set']
    s = edit(s, '/*BODY:4263*/', '/*BODY:4275-f3*/', 'set marker')
    s = edit(s, "    FROM public.cloud_messages m WHERE m.owner_user_id = v_uid;                                  /*SET:bytes*/\n",
             "    FROM public.cloud_messages m WHERE m.owner_user_id = v_uid;                                  /*SET:bytes*/\n"
             "  v_bytes := v_bytes + (SELECT coalesce(sum(pg_column_size(f.text_content)), 0)\n"
             "                          FROM public.cloud_message_files f WHERE f.owner_user_id = v_uid);       /*SET:file_text*/\n", 'set file text')
    s = edit(s, "      DELETE FROM public.cloud_off_purges WHERE owner_user_id = v_uid;                           /*SET:purge_clear*/\n",
             "      DELETE FROM public.cloud_off_purges WHERE owner_user_id = v_uid;                           /*SET:purge_clear*/\n"
             "      DELETE FROM public.cloud_file_purges WHERE owner_user_id = v_uid;                          /*SET:file_purge_clear*/\n", 'set file purge clear')
    return s


SCRUB = ("removed_at = now(), version = f.version + 1, updated_at = now(),\n"
         "             filename = NULL, mime_type = NULL, size_bytes = NULL, blob_id = NULL, text_content = NULL")


def _purge():
    s = OLD_STMT['purge']
    s = edit(s, "DECLARE v_mode text; v_ended timestamptz; v_owner uuid; v_cap bigint := public._cloud_off_inline_max_bytes();\n",
             "DECLARE v_mode text; v_ended timestamptz; v_owner uuid; v_cap bigint := public._cloud_off_inline_max_bytes();\n"
             "        v_fowner uuid;\n", 'purge declare')
    s = edit(s, "  IF v_owner IS NULL THEN\n    v_state := 'none';\n",
             "  IF v_owner IS NULL THEN\n"
             "    -- no message purge owed: one attachments-off batch (the person's live file rows scrubbed, key order)\n"
             "    SELECT p.owner_user_id INTO v_fowner FROM public.cloud_file_purges p\n"
             "     ORDER BY p.requested_at, p.owner_user_id LIMIT 1 FOR UPDATE SKIP LOCKED;                   /*PURGE:files_owner*/\n"
             "    IF v_fowner IS NULL THEN\n"
             "      v_state := 'none';\n"
             "    ELSIF p_dry_run THEN\n"
             "      SELECT count(*) INTO v_n FROM public.cloud_message_files f WHERE f.owner_user_id = v_fowner AND f.removed_at IS NULL;\n"
             "      v_state := 'files_dry_run';\n"
             "    ELSE\n"
             "      WITH c AS (\n"
             "        SELECT f.id, sum(coalesce(pg_column_size(f.text_content), 0)) OVER (ORDER BY f.id) AS run,\n"
             "               row_number() OVER (ORDER BY f.id) AS n\n"
             "          FROM public.cloud_message_files f\n"
             "         WHERE f.owner_user_id = v_fowner AND f.removed_at IS NULL\n"
             "         ORDER BY f.id\n"
             "         LIMIT v_lim)\n"
             "      UPDATE public.cloud_message_files f\n"
             f"         SET {SCRUB}\n"
             "        FROM c\n"
             "       WHERE f.id = c.id AND f.owner_user_id = v_fowner AND (c.n = 1 OR c.run <= v_cap);         /*PURGE:files_batch*/\n"
             "      GET DIAGNOSTICS v_n = ROW_COUNT;\n"
             "      IF NOT EXISTS (SELECT 1 FROM public.cloud_message_files f WHERE f.owner_user_id = v_fowner AND f.removed_at IS NULL) THEN\n"
             "        DELETE FROM public.cloud_file_purges p WHERE p.owner_user_id = v_fowner;                  /*PURGE:files_done*/\n"
             "        v_state := 'files_purged';\n"
             "      ELSE\n"
             "        v_state := 'files_more';\n"
             "      END IF;\n"
             "    END IF;\n", 'purge files arm')
    s = edit(s, "    -- one batch in key order: at most v_lim rows and, past the first row, at most v_cap stored body bytes\n"
                "    WITH c AS (\n"
                "      SELECT m.id, coalesce(pg_column_size(m.body_text), 0) AS b,\n"
                "             sum(coalesce(pg_column_size(m.body_text), 0)) OVER (ORDER BY m.source_install_id, m.channel_kind, m.local_message_id) AS run,\n"
                "             row_number() OVER (ORDER BY m.source_install_id, m.channel_kind, m.local_message_id) AS n\n"
                "        FROM public.cloud_messages m\n",
             "    -- one batch in key order: at most v_lim rows and, past the first row, at most v_cap stored bytes (each message's\n"
             "    -- body and its files' text)\n"
             "    WITH c AS (\n"
             "      SELECT m.id, x.b,\n"
             "             sum(x.b) OVER (ORDER BY m.source_install_id, m.channel_kind, m.local_message_id) AS run,\n"
             "             row_number() OVER (ORDER BY m.source_install_id, m.channel_kind, m.local_message_id) AS n\n"
             "        FROM public.cloud_messages m\n"
             "        CROSS JOIN LATERAL (SELECT coalesce(pg_column_size(m.body_text), 0)\n"
             "                                   + coalesce((SELECT sum(pg_column_size(f.text_content)) FROM public.cloud_message_files f\n"
             "                                                WHERE f.cloud_message_id = m.id), 0) AS b) x         /*PURGE:file_text*/\n", 'purge text')
    s = edit(s, "                            'owners_left', (SELECT count(*) FROM public.cloud_off_purges));\n",
             "                            'owners_left', (SELECT count(*) FROM public.cloud_off_purges),\n"
             "                            'file_owners_left', (SELECT count(*) FROM public.cloud_file_purges));\n", 'purge answer')
    return s


FN = {}  # name -> (signature as pg_proc prints it, statement, granted roles)
FN['_cloud_files_upload_open'] = ('public._cloud_files_upload_open(text)', """-- The storage INSERT policy's helper (the policy runs as authenticated and cannot read the erase job's indicator): true
-- only when the object name is the caller's own registered, unconfirmed, unfenced blob AND the attachments gate is open
-- for the caller (the computer is the person's active one: an upload carries no computer id; register checked it).
-- No person parameter: the caller is auth.uid(). Writes nothing.
CREATE OR REPLACE FUNCTION public._cloud_files_upload_open(p_name text)
RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = '' AS $fn$
DECLARE v_uid uuid := auth.uid();
BEGIN
  IF v_uid IS NULL OR p_name IS NULL THEN RETURN false; END IF;                                    /*OPEN:uid*/
  IF NOT EXISTS (SELECT 1 FROM public.cloud_blobs b
                  WHERE b.storage_path = p_name
                    AND b.owner_user_id = v_uid                                                    /*OPEN:own*/
                    AND b.uploaded_at IS NULL                                                      /*OPEN:pending*/
                    AND b.purge_requested_at IS NULL) THEN                                         /*OPEN:unfenced*/
    RETURN false;
  END IF;
  RETURN public._cloud_files_gate(v_uid, (SELECT s.active_install_id FROM public.cloud_autosave_settings s
                                           WHERE s.user_id = v_uid)) IS NULL;                     /*OPEN:gate*/
END
$fn$;
REVOKE ALL ON FUNCTION public._cloud_files_upload_open(text) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public._cloud_files_upload_open(text) TO authenticated;
""", {'authenticated'})
FN['set_my_cloud_files'] = ('public.set_my_cloud_files(uuid,uuid,boolean)', f"""-- The person's attachments setting. On: refused while an attachments purge is owed. Off, one unit (any error refuses the
-- whole call): the flag off; every live file row of the person scrubbed in this call (name, type, size, blob and text
-- cleared), or, above the turn-off threshold while the erase job is live, owed to the erase job's purge
-- (cloud_file_purges); every blob of the person fenced at once (unreadable, never confirmed, erased by the job). Readers
-- stop at once (they read files_enabled). Refuses a support session. Writes no notice.
-- Lock order: the settings row FOR UPDATE (before the flag is read or anything measured; every file and blob writer
-- takes this row first), the owed-purge row, the file rows, the blobs.
CREATE OR REPLACE FUNCTION public.set_my_cloud_files(p_expected_user_id uuid, p_source_install_id uuid, p_enabled boolean)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $f$
/*BODY:4275-f3*/
DECLARE v_uid uuid := auth.uid(); s record; v_owed boolean; v_rows bigint; v_bytes bigint; v_batched boolean;
        v_removed bigint := 0; v_fenced bigint := 0;
BEGIN
  IF v_uid IS NULL THEN RETURN jsonb_build_object('ok', false, 'error', 'not_authorized'); END IF;
  IF p_expected_user_id IS DISTINCT FROM v_uid THEN RETURN jsonb_build_object('ok', false, 'error', 'wrong_account'); END IF;   /*WHO:files_set*/
  IF p_enabled IS NULL THEN RETURN jsonb_build_object('ok', false, 'error', 'invalid_input'); END IF;
  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN                                             /*FILES:support*/
    RETURN jsonb_build_object('ok', false, 'error', 'impersonating');
  END IF;
  INSERT INTO public.cloud_autosave_settings (user_id) VALUES (v_uid) ON CONFLICT (user_id) DO NOTHING;
  SELECT x.files_enabled, x.active_install_id INTO s
    FROM public.cloud_autosave_settings x WHERE x.user_id = v_uid FOR UPDATE;                       /*FILES:lock*/
  -- one computer (as turning Keepr Cloud off): while the switch is on, a computer is active and the caller is licensed,
  -- only the active computer changes the setting
  IF coalesce((SELECT w.one_computer FROM public.cloud_release_switches w WHERE w.id), false)
     AND s.active_install_id IS NOT NULL
     AND (SELECT l.licensed FROM public._cloud_autosave_license(v_uid) l) IS TRUE THEN               /*FILES:active*/
    IF p_source_install_id IS NULL THEN
      RETURN jsonb_build_object('ok', false, 'error', 'install_required');
    END IF;
    IF p_source_install_id IS DISTINCT FROM s.active_install_id THEN
      RETURN jsonb_build_object('ok', false, 'error', 'computer_not_active');
    END IF;
  END IF;
  PERFORM 1 FROM public.cloud_file_purges p WHERE p.owner_user_id = v_uid FOR UPDATE;               /*FILES:owed_lock*/
  v_owed := FOUND;
  IF p_enabled THEN
    IF v_owed THEN                                                                                   /*FILES:purge_pending*/
      RETURN jsonb_build_object('ok', false, 'error', 'purge_pending');
    END IF;
    UPDATE public.cloud_autosave_settings x SET files_enabled = true, files_changed_at = now(), updated_at = now()
     WHERE x.user_id = v_uid AND x.files_enabled IS NOT TRUE;                                       /*FILES:on*/
    RETURN jsonb_build_object('ok', true, 'files_enabled', true, 'changed', s.files_enabled IS NOT TRUE);
  END IF;
  -- the in-call scrub's volume, measured like turning Keepr Cloud off (rows and stored text bytes)
  SELECT count(*), coalesce(sum(pg_column_size(f.text_content)), 0) INTO v_rows, v_bytes
    FROM public.cloud_message_files f WHERE f.owner_user_id = v_uid AND f.removed_at IS NULL;     /*FILES:measure*/
  v_batched := (v_bytes > public._cloud_off_inline_max_bytes() OR v_rows > public._cloud_off_inline_max_rows())
               AND public._cloud_erase_job_live();                                                /*FILES:batched*/
  BEGIN
    UPDATE public.cloud_autosave_settings x SET files_enabled = false, files_changed_at = now(), updated_at = now()
     WHERE x.user_id = v_uid;                                                                       /*FILES:flag*/
    IF v_batched THEN
      INSERT INTO public.{TABLE} (owner_user_id, bytes) VALUES (v_uid, v_bytes)
      ON CONFLICT (owner_user_id) DO UPDATE SET bytes = excluded.bytes;                            /*FILES:owed*/
    ELSE
      UPDATE public.cloud_message_files f
         SET {SCRUB}
       WHERE f.owner_user_id = v_uid AND f.removed_at IS NULL;                                      /*FILES:scrub*/
      GET DIAGNOSTICS v_removed = ROW_COUNT;
      DELETE FROM public.{TABLE} p WHERE p.owner_user_id = v_uid;                                   /*FILES:owed_clear*/
    END IF;
    UPDATE public.cloud_blobs b SET purge_requested_at = now()
     WHERE b.owner_user_id = v_uid AND b.purge_requested_at IS NULL;                                /*FILES:fence*/
    GET DIAGNOSTICS v_fenced = ROW_COUNT;
  EXCEPTION WHEN OTHERS THEN                                                                         /*FILES:unit*/
    RETURN jsonb_build_object('ok', false, 'error', 'turn_off_failed');
  END;
  RETURN jsonb_build_object('ok', true, 'files_enabled', false, 'changed', s.files_enabled IS NOT FALSE, 'batched', v_batched,
                            'removed', v_removed, 'blobs_fenced', v_fenced);
END $f$;
REVOKE ALL ON FUNCTION public.set_my_cloud_files(uuid, uuid, boolean) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.set_my_cloud_files(uuid, uuid, boolean) TO authenticated;
""", {'authenticated'})
FN_PIN = {n: md5(prosrc(s)) for n, (_, s, _) in FN.items()}
FN_GSIG = {n: re.search(r'REVOKE ALL ON FUNCTION (public\.\w+\([^)]*\))', s).group(1) for n, (_, s, _) in FN.items()}
FN_VOL = {'_cloud_files_upload_open': 's', 'set_my_cloud_files': 'v'}

NEW_STMT = {'gate': _gate(), 'quota': _quota(), 'confirm': _confirm(), 'set': _set(), 'purge': _purge()}
NEW_PIN = {k: md5(prosrc(s)) for k, s in NEW_STMT.items()}
for _k in OLD:
    assert NEW_STMT[_k].endswith(OLD_GRANTS[_k]) and NEW_STMT[_k][:60] == OLD_STMT[_k][:60], _k

# ------------------------------------------------------------------------------------------------ pre-check and post-check
fp = G1.fp
MEMBERS = G2.MEMBERS
effective = G2.effective


def exec_rows(sig, allowed):
    return G1.exec_rows(sig, effective(allowed))


WRITE_FNS = G2.WRITE_FNS + ('set_my_cloud_files', '_cloud_files_upload_open')
WRITE_TARGETS = G2.WRITE_TARGETS + ('set_my_cloud_files',)
READ_PATH_SQL = ("NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace"
                 " AND (p.proowner = (SELECT r.oid FROM pg_catalog.pg_roles r WHERE r.rolname = 'mcp_reader') OR p.proname ~ '^_?mcp_')"
                 " AND p.prosrc ~ '\\m(" + '|'.join(WRITE_FNS) + ")\\M')")
LATER = (f"EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '{PREV}' AND m.version < '{NEXT_DAY}')")
TABLE_ROLES = ('anon', 'authenticated', 'service_role', 'mcp_reader')
TABLE_PRIV = "'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER'"
TABLE_OK = (f"(SELECT c.relrowsecurity FROM pg_catalog.pg_class c WHERE c.oid = pg_catalog.to_regclass('public.{TABLE}')) IS TRUE"
            + ''.join(f" AND NOT has_table_privilege('{r}', 'public.{TABLE}', {TABLE_PRIV})" for r in TABLE_ROLES))

PRE = f"""DO $pre4275f3$
DECLARE bad text[] := '{{}}'; meta jsonb := '{{}}'; f jsonb;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{PREV}') THEN
    bad := bad || 'ledger {PREV} missing'::text;
  END IF;
  -- this version and any later version of this item (the same day) absent; other items' later versions do not matter
  IF {LATER} THEN
    bad := bad || 'ledger {V} or a later version of this item already present'::text;
  END IF;
""" + ''.join(f"""  f := {fp(OLD[k][2])};
  IF (f ->> 'md5' = '{OLD_PIN[k]}' AND f ->> 'owner' = 'postgres' AND f -> 'secdef' = '{str(SECDEF[k]).lower()}'::jsonb AND f ->> 'vol' = '{OLD[k][3]}'
      AND f -> 'config' = to_jsonb(ARRAY['search_path=""'])) IS NOT TRUE THEN
    bad := bad || ('{OLD[k][2]} is ' || coalesce(f::text, 'missing') || ', expected body {OLD_PIN[k]}, owner postgres');
  END IF;
  meta := meta || jsonb_build_object('{k}', f);
""" for k in OLD) + f"""  IF {' OR '.join(f"pg_catalog.to_regprocedure({lit(s)}) IS NOT NULL" for s, _, _ in FN.values())}
     OR pg_catalog.to_regclass('public.{TABLE}') IS NOT NULL THEN
    bad := bad || 'an object of {V} already present'::text;
  END IF;
  IF ({POLICY_OLD_OK}) IS NOT TRUE THEN
    bad := bad || ('storage policy {POLICY.replace("'", "''")} is ' || coalesce({POLICY_DEF}, 'missing') || ', expected the 20261112190000 definition');
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'MIGRATION {V} REFUSED, nothing changed: %', bad;
  END IF;
  PERFORM set_config('keepr.m{V}_pre', meta::text, true);
END
$pre4275f3$;
"""


def post_rows():
    rows = ["    ('pre-check facts read', pre IS NOT NULL)"]
    for k in OLD:
        rows.append(f"    ('{k} body, owner, mode, config, ACL as before', (SELECT f ->> 'md5' = '{NEW_PIN[k]}' AND (f - 'md5') = (pre -> '{k}') - 'md5' FROM (SELECT {fp(OLD[k][2])} AS f) x) IS TRUE)")
        rows += exec_rows(OLD[k][2], EXEC[k])
    for n, (sig, s, granted) in FN.items():
        rows.append(f"    ('{n} body owner definer config', (SELECT f ->> 'md5' = '{FN_PIN[n]}' AND f ->> 'owner' = 'postgres' AND f -> 'secdef' = 'true'::jsonb"
                    f" AND f ->> 'vol' = '{FN_VOL[n]}' AND f -> 'config' = to_jsonb(ARRAY['search_path=\"\"']) FROM (SELECT {fp(sig)} AS f) x) IS TRUE)")
        rows += exec_rows(sig, granted)
    rows.append(f"    ('table {TABLE}: RLS on, no privilege for an API role', {TABLE_OK})")
    rows.append(f"    ('storage policy with the upload helper', ({POLICY_NEW_OK}) IS TRUE)")
    rows.append(f"    ('no mcp_reader-owned or mcp_ function names a write function', {READ_PATH_SQL})")
    return rows


POST = (f"DO $post4275f3$\nDECLARE pre jsonb := nullif(current_setting('keepr.m{V}_pre', true), '')::jsonb; bad text[];\nBEGIN\n"
        "  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n" + ',\n'.join(post_rows()) + "\n  ) c(k, ok)\n"
        "   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n"
        f"    RAISE EXCEPTION 'POST-CHECK {V} FAILED: %', bad;\n  END IF;\nEND\n$post4275f3$;\n")

HEADER = f"""-- ============================================================================
-- Migration {V}: attachments off (BACKLOG-4275 PR-2b)
--
-- New: set_my_cloud_files(uuid, uuid, boolean) (the person's attachments setting; off scrubs the person's online
--   files), _cloud_files_upload_open(text) (the storage INSERT policy's helper), table {TABLE} (an
--   attachments-off scrub owed to the erase job's purge above the in-call threshold).
-- Replaced (same signature, owner, settings, grants):
--   _cloud_files_gate: a support (impersonation) session is refused (impersonating).
--   _cloud_files_quota: the pending cap counts every unconfirmed blob row and the counted bytes every blob row, fenced
--     or not, until the erase job deletes the row (a size-mismatch fence no longer frees a slot).
--   cloud_confirm_blob: the attachments gate.
--   set_my_cloud_autosave: the turn-off byte measure counts file text; the in-call path clears an owed attachments
--     purge.
--   the erase job's purge after a turn-off: each message's batch bytes count its files' text; an attachments-off batch
--     when no message purge is owed.
-- Storage policy "{POLICY}" re-created with the helper as a fourth conjunct.
-- Writes no notice (attachments on/off has no notice kind; none for a test or an AI app).
--
-- ACID. Atomic: each call is one transaction; turning attachments off is one unit (an error refuses the whole call:
--   turn_off_failed), and this migration is one transaction. Isolation: set_my_cloud_files takes the person's settings
--   row FOR UPDATE before it reads the flag or measures anything; cloud_register_blob (FOR NO KEY UPDATE), the writer,
--   the file tombstone and cloud_confirm_blob (FOR SHARE) take that row first, so a write that started first commits
--   before the off reads the rows, and one that starts after sees files_enabled false and is refused (files_off). A
--   Storage upload runs outside that lock: the off fences every blob of the person, the INSERT policy and its helper
--   need an unfenced, unconfirmed blob, confirm refuses a fenced one, and the erase job removes fenced bytes. Lock
--   order: settings, the owed-purge row, file rows, blobs. Durable before the call returns: the flag, the scrub (or the
--   owed record) and the fences. The purge batch locks its owed row SKIP LOCKED, so turning attachments on waits for a
--   running batch and is refused while anything is owed.
-- Locks until commit: the pg_proc rows of the five functions; ACCESS EXCLUSIVE on storage.objects (the policy is
--   dropped and created: every bucket's Storage reads and writes wait); SHARE ROW EXCLUSIVE on auth.users (the new
--   table's foreign key to it: sign-ups and sign-in updates of auth.users wait). The foreign key is kept on purpose:
--   cloud_off_purges (20261209100000) has the same one, and it removes an owed purge with the account. The rollback's
--   DROP TABLE takes ACCESS EXCLUSIVE on auth.users (the foreign key's triggers go): every auth read waits until it
--   commits. lock_timeout 3s first: a lock not obtained in 3 seconds fails the migration, nothing applied. The staged
--   calls report the modes held on both tables (I_locks, I_locks_rb).
-- Pre-check: {PREV} in the ledger, no version of this item after it; the five functions at their pinned bodies, owners
--   and settings; the policy at its 20261112190000 definition; no object of this migration present. Post-check: the five
--   new bodies with the owners, settings and ACLs read by the pre-check; EXECUTE per role (members with inherit
--   included); the new functions; the table's RLS and privileges; the policy; the AI-app read path.
-- Rollback: {REL}/rollback-{V}.sql. Generated by {REL}/gen_f3.py; do not hand-edit.
-- ============================================================================

SET LOCAL lock_timeout = '3s';
"""


def migration(over=None, fn_over=None, policy=None, table=None):
    s = dict(NEW_STMT, **(over or {}))
    fns = {n: t for n, (_, t, _) in FN.items()}
    fns.update(fn_over or {})
    return (HEADER + '\n' + PRE + '\n'
            + '-- ============================================================================ the gate, the quota rule, confirm\n'
            + s['gate'] + '\n' + s['quota'] + '\n' + s['confirm'] + '\n'
            + '-- ============================================================================ the storage INSERT policy\n'
            + fns['_cloud_files_upload_open'] + (POLICY_SQL if policy is None else policy) + '\n'
            + '-- ============================================================================ attachments off\n'
            + (TABLE_SQL if table is None else table) + '\n' + fns['set_my_cloud_files'] + '\n'
            + '-- ============================================================================ Keepr Cloud off counts file text; the purge\n'
            + s['set'] + '\n' + s['purge'] + '\n'
            + '-- ============================================================================ post-check\n' + POST)


MIGRATION = migration()
MIG_MD5 = md5(MIGRATION)

APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen_f3.py; do not hand-edit) marker: pre4275f3\n"
         f"-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n"
         "-- Re-run: the pre-check refuses (the ledger row is present and the five bodies have moved).\n\n"
         + MIGRATION + "\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
         f"VALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

# ------------------------------------------------------------------------------------------------ rollback
RB_PRE = f"""DO $pre4275f3rb$
DECLARE bad text[] := '{{}}'; v text; meta jsonb := '{{}}';
BEGIN
""" + ''.join(f"""  v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(OLD[k][2])}));
  IF v IS DISTINCT FROM '{NEW_PIN[k]}' THEN
    bad := bad || ('{k} is ' || coalesce(v, 'missing') || ', expected {NEW_PIN[k]}');
  END IF;
  meta := meta || jsonb_build_object('{k}', {fp(OLD[k][2])});
""" for k in OLD) + ''.join(f"""  v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(sig)}));
  IF v IS DISTINCT FROM '{FN_PIN[n]}' THEN
    bad := bad || ('{n} is ' || coalesce(v, 'missing') || ', expected {FN_PIN[n]}');
  END IF;
""" for n, (sig, _, _) in FN.items()) + f"""  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}' AND m.version < '{NEXT_DAY}') THEN
    bad := bad || ('later version of this item in the ledger: ' || (SELECT min(m.version) FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}' AND m.version < '{NEXT_DAY}'));
  END IF;
  -- an owed attachments purge would be lost with the table (the files would stay while the setting reads off)
  IF EXISTS (SELECT 1 FROM public.{TABLE}) THEN
    bad := bad || 'an attachments purge is owed ({TABLE} has rows): let the erase job finish it first'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
  PERFORM set_config('keepr.r{V}_pre', meta::text, true);
END
$pre4275f3rb$;
"""


def rb_post_rows():
    rows = ["    ('pre-check facts read', pre IS NOT NULL)"]
    for k in OLD:
        rows.append(f"    ('{k} back at its body with the owner, mode, config and ACL it had', (SELECT f ->> 'md5' = '{OLD_PIN[k]}' AND (f - 'md5') = (pre -> '{k}') - 'md5'"
                    f" FROM (SELECT {fp(OLD[k][2])} AS f) x) IS TRUE)")
        rows += exec_rows(OLD[k][2], EXEC[k])
    rows.append("    ('new functions gone', " + ' AND '.join(f"pg_catalog.to_regprocedure({lit(sig)}) IS NULL" for sig, _, _ in FN.values()) + ')')
    rows.append(f"    ('table {TABLE} gone', pg_catalog.to_regclass('public.{TABLE}') IS NULL)")
    rows.append(f"    ('storage policy back at its 20261112190000 definition', ({POLICY_OLD_OK}) IS TRUE)")
    rows.append(f"    ('no ledger row', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}'))")
    return rows


RB_POST = (f"DO $post4275f3rb$\nDECLARE pre jsonb := nullif(current_setting('keepr.r{V}_pre', true), '')::jsonb; bad text[];\nBEGIN\n"
           "  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n" + ',\n'.join(rb_post_rows()) + "\n  ) c(k, ok)\n"
           "   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n"
           f"    RAISE EXCEPTION 'POST-CHECK ROLLBACK {V} FAILED: %', bad;\n  END IF;\nEND\n$post4275f3rb$;\n")


def rollback(over=None):
    s = dict(OLD_STMT, **(over or {}))
    return (f"-- rollback-{V}.sql (generated by {REL}/gen_f3.py; do not hand-edit)\n"
            f"-- Undoes {MIG}: the five functions' statements and the storage INSERT policy put back byte for byte\n"
            f"-- (the policy first: it names the helper); the two new functions and the table {TABLE} dropped; the ledger\n"
            "-- row deleted. File rows scrubbed and blobs fenced meanwhile stay as they are.\n"
            f"-- Pre-check: every body is the one {V} wrote; no later version of this item in the ledger; no attachments\n"
            "--   purge owed. Else nothing changes.\n"
            "-- Post-check: the five old bodies with the owner, mode, config and ACL the new ones had; EXECUTE per role; the\n"
            "--   new objects gone; the policy at its old definition; no ledger row.\n"
            f"-- ORDER: run this BEFORE rollback-{PREV}.sql.\n"
            "-- One transaction. lock_timeout 3s first.\n"
            "SET LOCAL lock_timeout = '3s';\n" + RB_PRE + '\n'
            + OLD_POLICY_SQL
            + s['gate'] + s['quota'] + s['confirm'] + s['set'] + s['purge']
            + ''.join(f"DROP FUNCTION {FN_GSIG[n]};\n" for n in FN)
            + f"DROP TABLE public.{TABLE};\n"
            + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';\n\n" + RB_POST)


ROLLBACK = rollback()

# ------------------------------------------------------------------------------------------------ the harness
import harness_f3 as H  # noqa: E402

FILES = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK}


def all_files():
    out = dict(FILES)
    out.update(H.files(sys.modules[__name__]))
    return out


def stray_sql(files, names):
    """every .sql in the folder is written by gen_f3.py (files), gen_f2.py, gen_f1.py or probe_files.py"""
    owned = set(files) | set(G2.all_files()) | set(G1.all_files()) | set(H.PF.PATHS.values())
    return [f'{REL}/{x}: a .sql file no generator of this folder writes (stray)' for x in sorted(names)
            if x.endswith('.sql') and f'{REL}/{x}' not in owned]


def fn_in(mig, name):
    t = mig[mig.index(f'CREATE OR REPLACE FUNCTION public.{name}('):]
    m = re.search(r'\bAS (\$\w*\$)', t)
    return t[:t.index(';\n', t.index(m.group(1), m.end())) + 2]


def static_problems(files):
    """text rules on the generated migration and rollback (the harness rules are in harness_f3)"""
    bad = []
    mig, rb = files[MIG], files[f'{REL}/rollback-{V}.sql']
    code = re.sub(r'--[^\n]*', '', mig)
    if re.search(r'\bmcp_settings\b', code):
        bad.append('migration: names mcp_settings')
    if rd(M_F1) != G1.MIGRATION or rd(M_F2) != G2.MIGRATION:
        bad.append('an earlier migration file of this item moved (it is applied on the test database)')
    for k, s in NEW_STMT.items():
        if mig.count(s) != 1:
            bad.append(f'migration: the {k} statement is not the generated one')
        grants = [l for l in s.split('\n') if l.startswith(('REVOKE ', 'GRANT '))]
        if grants != [l for l in OLD_GRANTS[k].split('\n') if l]:
            bad.append(f"migration: the {k} REVOKE / GRANT are not today's lines")
    for n, (_, s, granted) in FN.items():
        if f'REVOKE ALL ON FUNCTION {FN_GSIG[n]} FROM PUBLIC, anon, authenticated, service_role;' not in s:
            bad.append(f'migration: {n} without its REVOKE')
        gl = [l for l in s.split('\n') if l.startswith('GRANT ')]
        if gl != [f'GRANT EXECUTE ON FUNCTION {FN_GSIG[n]} TO {r};' for r in sorted(granted)]:
            bad.append(f'migration: {n} grants other than {sorted(granted)}')
        if 'SECURITY DEFINER' not in s.split(' AS $')[0] or 'auth.uid()' not in prosrc(s):
            bad.append(f'migration: {n} must be SECURITY DEFINER and check its caller (auth.uid()) inside')
    for k, s in NEW_STMT.items():
        if 'SECURITY DEFINER' in s.split(' AS $')[0] and k != 'purge' and 'auth.uid()' not in s:
            bad.append(f'migration: {k} is SECURITY DEFINER without a caller check')
    if "IF auth.role() IS DISTINCT FROM 'service_role' THEN" not in NEW_STMT['purge']:
        bad.append('migration: the purge without its service_role caller check')
    # every GRANT in the migration is one of today's lines or one of the two new functions' lines
    want = sorted([l for k in OLD for l in NEW_STMT[k].split('\n') if l.startswith('GRANT ')]
                  + [l for _, s, _ in FN.values() for l in s.split('\n') if l.startswith('GRANT ')])
    if sorted(l for l in mig.split('\n') if l.startswith('GRANT ')) != want:
        bad.append('migration: a GRANT other than the listed ones')
    # the new table: RLS on, every privilege revoked from the API roles, TRUNCATE revoked explicitly
    if TABLE_SQL not in mig or f'REVOKE TRUNCATE ON TABLE public.{TABLE} FROM anon, authenticated;' not in mig \
            or re.search(rf'GRANT [^;]* ON (TABLE )?public\.{TABLE}\b', mig):
        bad.append(f'migration: table {TABLE} without RLS / its REVOKEs, or granted')
    # the lock rule (a single-session harness cannot show it): the setter locks the settings row FOR UPDATE before it
    # reads the flag, measures, scrubs or fences
    st = fn_in(mig, 'set_my_cloud_files')
    lock = "    FROM public.cloud_autosave_settings x WHERE x.user_id = v_uid FOR UPDATE;                       /*FILES:lock*/\n"
    if st.count(lock) != 1 or not (st.index(lock) < st.index('/*FILES:owed_lock*/') < st.index('/*FILES:measure*/')
                                   < st.index('/*FILES:scrub*/') < st.index('/*FILES:fence*/')) or 'FOR SHARE' in st:
        bad.append('migration: set_my_cloud_files does not lock the settings row FOR UPDATE before the purge row, the measure, the scrub and the fence (lock rule)')
    # the scrub nulls every column the CHECKs require, explicitly (the trigger does not clear blob_id and does not fire
    # under replica)
    for name in ('set_my_cloud_files', 'cloud_off_purge'):
        if SCRUB not in fn_in(mig, name):
            bad.append(f'migration: {name} does not null name, type, size, blob and text explicitly in its scrub')
    # the upload helper writes nothing and reads the one gate; the gate refuses a support session
    op = prosrc(fn_in(mig, '_cloud_files_upload_open'))
    if re.search(r'\b(INSERT|UPDATE|DELETE)\b', op) or op.count('public._cloud_files_gate(') != 1:
        bad.append('migration: the upload helper writes, or does not read the gate exactly once')
    if 'public._mcp_impersonating(p_user_id) IS NOT FALSE' not in fn_in(mig, '_cloud_files_gate'):
        bad.append('migration: the gate does not refuse a support session')
    if 'public._mcp_impersonating(v_uid) IS NOT FALSE' not in st:
        bad.append('migration: set_my_cloud_files does not refuse a support session')
    if fn_in(mig, 'cloud_confirm_blob').count('public._cloud_files_gate(') != 1:
        bad.append('migration: confirm does not read the gate exactly once')
    if POLICY_SQL not in mig or mig.index(FN['_cloud_files_upload_open'][1]) > mig.index(POLICY_SQL):
        bad.append('migration: the policy is not the generated one, or comes before its helper')
    # no notice from any of this
    if re.search(r'\b(cloud_account_notices|ai_app_connect_notices|cloud_computer_move_notices)\b', code):
        bad.append('migration: names a notice table (no notice is written)')
    # the quota rule never removes; the cap counts fenced rows
    q = prosrc(fn_in(mig, '_cloud_files_quota'))
    if re.search(r'\b(UPDATE|DELETE)\b', q) or '   WHERE b.owner_user_id = p_user_id;' not in q:
        bad.append('migration: the quota rule writes, or still counts unfenced rows only')
    # rollback
    for k, s in OLD_STMT.items():
        if rb.count(s) != 1:
            bad.append(f"rollback: the {k} restore is not today's statement byte for byte")
    if rb.count(OLD_POLICY_SQL) != 1 or rb.index(OLD_POLICY_SQL) > rb.index('DROP FUNCTION'):
        bad.append('rollback: the policy is not put back byte for byte before the helper is dropped')
    if rb.index(f'$pre4275f3rb$;') > rb.index('CREATE OR REPLACE FUNCTION'):
        bad.append('rollback: the restore does not come after the pre-check')
    for k in NEW_PIN:
        if f"'{NEW_PIN[k]}'" not in rb.split('CREATE OR REPLACE FUNCTION')[0]:
            bad.append(f'rollback: the pre-check does not require the new {k} body')
    # the ledger rules: no ">= V" (the test database holds other items' later versions)
    for what, text in (('migration', mig), ('rollback', rb)):
        if re.search(r"m\.version >= '" + V, text) or re.search(r"m\.version > '" + V + r"'\)", text):
            bad.append(f'{what}: refuses on any later version (other items\' later versions are on the test database)')
    # EXECUTE rows follow role membership (read from the migrations)
    pm = G2.parsed_members()
    if pm != MEMBERS:
        bad.append(f'membership constant {MEMBERS} differs from the migrations {pm}')
    for what, text in (('migration', mig), ('rollback', rb)):
        for m in re.finditer(r'^GRANT EXECUTE ON FUNCTION (public\.\w+)\(([^)]*)\) TO (\w+);', text, re.M):
            sig = m.group(1) + '(' + ','.join(x.strip() for x in m.group(2).split(',') if x.strip()) + ')'
            for member in pm.get(m.group(3), ()):
                row = f"('{sig} execute {member}', has_function_privilege('{member}', pg_catalog.to_regprocedure({lit(sig)}), 'EXECUTE') = true)"
                if text.count(row) != 1:
                    bad.append(f'{what}: {sig} is granted to {m.group(3)}, so its member {member} must be expected able to EXECUTE it (membership row)')
    # the read path reaches no write: no mcp_ / _mcp_ function, transitively, over the latest bodies up to and with this one
    bodies = {}
    for f in sorted(os.listdir(os.path.join(REPO, 'supabase', 'migrations'))):
        if f.endswith('.sql') and f[:14] < V:
            t = rd('supabase/migrations/' + f)
            for m in re.finditer(r'^CREATE OR REPLACE FUNCTION public\.(\w+)\(', t, re.M):
                bodies[m.group(1)] = prosrc(t[m.start():])
    for m in re.finditer(r'^CREATE OR REPLACE FUNCTION public\.(\w+)\(', mig, re.M):
        bodies[m.group(1)] = prosrc(mig[m.start():])
    edges = {n: {c for c in re.findall(r'\b([a-z_][a-z0-9_]*)\s*\(', b.lower()) if c in bodies and c != n} for n, b in bodies.items()}
    for n in sorted(x for x in bodies if re.match(r'_?mcp_', x)):
        if any(re.search(r'\b' + w + r'\b', bodies[n]) for w in WRITE_FNS):
            bad.append(f'read path: {n} names a write function')
        seen, todo = {n}, [n]
        while todo:
            for c in edges[todo.pop()]:
                if c not in seen:
                    seen.add(c)
                    todo.append(c)
        hit = sorted(seen & set(WRITE_TARGETS))
        if hit:
            bad.append(f'read path: {n} reaches {", ".join(hit)} through a chain of calls')
    if f"('no mcp_reader-owned or mcp_ function names a write function', {READ_PATH_SQL})" not in mig:
        bad.append('migration: the post-check does not read the read-path rule from the catalog')
    bad += H.static_problems(files, sys.modules[__name__])
    return bad


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'write'
    if cmd == 'write':
        files = all_files()
        for p, t in files.items():
            with open(os.path.join(REPO, p), 'w', encoding='utf-8') as f:
                f.write(t)
            print(f'wrote {p} ({md5(t)})')
        bad = static_problems(files)
        print('\n'.join(bad) if bad else 'static rules: OK')
        return 1 if bad else 0
    if cmd == 'check':
        files = all_files()
        bad = []
        for p, t in files.items():
            fp_ = os.path.join(REPO, p)
            if not os.path.exists(fp_) or open(fp_, encoding='utf-8').read() != t:
                bad.append(f'{p} differs from what gen_f3.py writes')
        bad += stray_sql(files, os.listdir(HERE))
        bad += static_problems(files)
        print('\n'.join(bad) if bad else f'all generated files match; static rules OK ({len(files)} files)')
        return 1 if bad else 0
    if cmd == 'bodies':
        for k in OLD:
            print(f'{k:8s} before {OLD_PIN[k]}  after {NEW_PIN[k]}')
        for n in FN:
            print(f'{n:28s} new {FN_PIN[n]}')
        print(f'migration file md5 {MIG_MD5}')
        print(f'rollback file md5  {md5(ROLLBACK)}')
        return 0
    if cmd == 'footprint':
        print(H.footprint(sys.modules[__name__]))
        return 0
    if cmd == 'judge' and len(argv) in (3, 4):
        want = argv[3] if len(argv) == 4 else None
        probs, lines = H.judge(open(argv[2], encoding='utf-8').read(), sys.modules[__name__], want)
        print('\n'.join(lines))
        print('\n'.join(probs) if probs else ('s0: structure OK' if want == 's0' else
                                              'F3 controls: OK (every clean unit all PASS; every mutation unit red on its named checks)'))
        return 1 if probs else 0
    if cmd == 'selftest':
        return H.selftest(sys.modules[__name__], green_ok='--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
