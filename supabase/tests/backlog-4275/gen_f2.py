#!/usr/bin/env python3
"""BACKLOG-4275 PR-2a: migration 20261221110000 "file writes" and its rolled-back controls.

Writes (python3 -I gen_f2.py):
  supabase/migrations/20261221110000_backlog_4275_file_writes.sql   the migration
  supabase/tests/backlog-4275/apply-20261221110000.sql              the migration text unchanged, then its ledger row
  supabase/tests/backlog-4275/rollback-20261221110000.sql           puts the five functions and the trigger back byte for
                                                                    byte, drops the new objects, deletes the ledger row
  supabase/tests/backlog-4275/harness-4275f2-*.sql                  staged rolled-back calls (WRITTEN, NOT SENT): s0 first
  supabase/tests/backlog-4275/race-4275f2-*.sql                     the two-session quota call pair (NOT for the staged
                                                                    sitting; needs its own before-note)

What the migration does:
  - One write gate for attachments, public._cloud_files_gate(person, computer): entitled, computer not removed and
    active, release switches messages_upload AND files_upload on, the erase job live (_cloud_erase_job_live), the
    person's files_enabled on. Fail closed: a missing row reads as off.
  - One quota rule, public._cloud_files_quota(person, sha256, size): the person's unfenced blobs (pending and uploaded)
    are counted; a blob of the same content already held adds nothing; over the limit refuses a new blob and never
    removes one. The limit is _cloud_file_quota_mb(person)::bigint * 1048576.
  - cloud_register_blob: the settings row FOR NO KEY UPDATE (two registers of one person serialize), the gate, then the
    quota (quota_exceeded). Same signature, grants and answers otherwise.
  - cloud_upsert_files made real: file rows of this computer's messages that a live link ties to the deal; a blob only
    when it is the person's own, uploaded and unfenced; a re-sent row with the same content_hash is unchanged. Same
    signature and grants.
  - cloud_tombstone kind 'file': removes file rows of this computer's messages (never gated on the attachments switch
    or setting) and fences their blobs.
  - get_my_cloud_autosave_state: storage.quota_bytes filled, counted_bytes and over_quota added (from the quota rule).
  - A removed file row keeps no name, type, size or text: the PR-1 trigger function clears all four and its WHEN is
    widened; CHECK cloud_message_files_removed_meta_ck (removed => filename, mime_type, size_bytes, blob_id NULL) holds
    when triggers are off.

  python3 -I gen_f2.py                 write the files
  python3 -I gen_f2.py check           regenerate in memory; fail if any written file differs or a static rule is red
  python3 -I gen_f2.py bodies          every body md5
  python3 -I gen_f2.py footprint       what the harness calls write, for the send note
  python3 -I gen_f2.py judge <answers> [s0]   verdict on the saved answers (all calls, or s0 alone)
  python3 -I gen_f2.py selftest [--control-green-ok]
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

V = '20261221110000'
NAME = 'backlog_4275_file_writes'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
PREV = '20261221100000'
M_REG = 'supabase/migrations/20261123130000_backlog_4263_messages_up_server.sql'
M_M1 = 'supabase/migrations/20261203100000_backlog_4271_message_layout.sql'
M_S3A = 'supabase/migrations/20261209100000_backlog_4271_message_scope_setting.sql'
M_S3B = 'supabase/migrations/20261209110000_backlog_4271_message_scope_storage.sql'
M_F1 = 'supabase/migrations/20261221100000_backlog_4275_files_gate.sql'
F1_MD5 = 'f23f96514b2b81acc6c0d947363b4730'   # the PR-1 migration file, applied on the test database: must not move

sys.path.insert(0, os.path.join(REPO, 'supabase', 'tests', 'backlog-4276'))
sys.path.insert(0, HERE)
from gen_t1 import edit  # noqa: E402
import gen_f1 as G1  # noqa: E402

assert md5(rd(M_F1)) == F1_MD5, 'the PR-1 migration file moved'


def stmt_of(path, name):
    """the last CREATE OR REPLACE FUNCTION public.<name>( statement of a migration through the ';' after its closing
    dollar quote, plus the REVOKE / GRANT lines right after it that name the function"""
    t = rd(path)
    i = t.rindex(f'CREATE OR REPLACE FUNCTION public.{name}(')
    m = re.compile(r'\bAS (\$\w*\$)').search(t, i)
    j = t.index(m.group(1), m.end()) + len(m.group(1))
    k = t.index(';\n', j) + 2
    out = t[i:k]
    for line in t[k:].split('\n'):
        if line.startswith(('REVOKE ', 'GRANT ')) and f'public.{name}(' in line:
            out += line + '\n'
        else:
            break
    return out


def prosrc(stmt):
    m = re.compile(r'\bAS (\$\w*\$)').search(stmt)
    return stmt[m.end():stmt.index(m.group(1), m.end())]


def last_file(name):
    hit = None
    for f in sorted(os.listdir(os.path.join(REPO, 'supabase', 'migrations'))):
        if f.endswith('.sql') and f[:14] <= PREV and f'CREATE OR REPLACE FUNCTION public.{name}(' in rd('supabase/migrations/' + f):
            hit = 'supabase/migrations/' + f
    return hit


# ------------------------------------------------------------------------------------------------ the five statements today
OLD = {  # key -> (function name, file of its last definition, signature as pg_proc prints it, owner, secdef, volatility)
    'register': ('cloud_register_blob', M_REG, 'public.cloud_register_blob(uuid,uuid,text,bigint,text)', 'v'),
    'writer': ('cloud_upsert_files', M_M1, 'public.cloud_upsert_files(uuid,uuid,uuid,jsonb)', 'v'),
    'tombstone': ('cloud_tombstone', M_S3B, 'public.cloud_tombstone(uuid,uuid,text,uuid[])', 'v'),
    'state': ('get_my_cloud_autosave_state', M_S3A, 'public.get_my_cloud_autosave_state()', 's'),
    'text_clear': ('_cloud_message_file_text_clear', M_F1, 'public._cloud_message_file_text_clear()', 'v'),
}
SECDEF = {'register': True, 'writer': True, 'tombstone': True, 'state': True, 'text_clear': False}
OLD_STMT = {k: stmt_of(f, n) for k, (n, f, _, _) in OLD.items()}
OLD_PIN = {k: md5(prosrc(s)) for k, s in OLD_STMT.items()}
assert OLD_PIN == {'register': 'e93b0145e909eb893e4a8be7ab05e160', 'writer': 'c582353b0008f98ec084830cd762a3b2',
                   'tombstone': '61c12e91055760ad1f38aea9a95887c2', 'state': '00f3f758ac7a8827141f117bc431775e',
                   'text_clear': 'be7c8d3d5a05312980182168de898e8c'}, OLD_PIN
assert OLD_STMT['text_clear'] == G1.FN['_cloud_message_file_text_clear'][1][G1.FN['_cloud_message_file_text_clear'][1].index('CREATE OR REPLACE'):]
for _k, (_n, _f, _, _) in OLD.items():
    assert last_file(_n) == _f, (_k, last_file(_n))
OLD_GRANTS = {k: s[s.index('\nREVOKE ALL ON FUNCTION') + 1:] for k, s in OLD_STMT.items()}
for _k in OLD:
    assert OLD_GRANTS[_k].startswith(f'REVOKE ALL ON FUNCTION public.{OLD[_k][0]}(') and 'FROM PUBLIC, anon, authenticated, service_role;\n' in OLD_GRANTS[_k], _k
EXEC = {'register': {'authenticated'}, 'writer': {'authenticated'}, 'tombstone': {'authenticated'}, 'state': {'authenticated'},
        'text_clear': set()}
for _k in OLD:
    assert (f'TO authenticated;' in OLD_GRANTS[_k]) == ('authenticated' in EXEC[_k]), _k

# the remover the purge control rests on (not changed by this migration; the control's mutant replaces it)
PURGE_STMT = stmt_of(M_M1, '_cloud_todo_purge_deal')
PURGE_SIG = 'public._cloud_todo_purge_deal(uuid,uuid)'
PURGE_PIN = md5(prosrc(PURGE_STMT))
assert PURGE_PIN == '682278137a4b376696d45d118f4f6913' and last_file('_cloud_todo_purge_deal') == M_M1

# ------------------------------------------------------------------------------------------------ new functions
QUOTA_UNIT = 1048576
FN = {}  # name -> (signature as pg_proc prints it, statement)
FN['_cloud_files_gate'] = ('public._cloud_files_gate(uuid,uuid)', """-- The attachments write gate of one person and computer (the rule in one place). NULL when a file may be written, else
-- the refusal: not_entitled | install_removed | computer_not_active | feature_off (a release switch off, or the erase
-- job not live: bytes are accepted only where removed bytes are erased) | files_off (the person's attachments setting).
-- A missing switch or settings row reads as off. Called by cloud_register_blob and cloud_upsert_files with
-- auth.uid() as p_user_id; no API role may execute it.
CREATE OR REPLACE FUNCTION public._cloud_files_gate(p_user_id uuid, p_source_install_id uuid)
RETURNS text LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path = '' AS $fn$
BEGIN
  IF p_user_id IS NULL OR public.cloud_autosave_entitled() IS NOT TRUE THEN                       /*FGATE:entitled*/
    RETURN 'not_entitled';
  END IF;
  IF public._cloud_install_removed(p_user_id, p_source_install_id) THEN                            /*FGATE:install*/
    RETURN 'install_removed';
  END IF;
  IF public._cloud_install_inactive(p_user_id, p_source_install_id) THEN                           /*FGATE:active*/
    RETURN 'computer_not_active';
  END IF;
  IF coalesce((SELECT w.messages_upload FROM public.cloud_release_switches w WHERE w.id), false) IS NOT TRUE THEN   /*FGATE:messages_upload*/
    RETURN 'feature_off';
  END IF;
  IF coalesce((SELECT w.files_upload FROM public.cloud_release_switches w WHERE w.id), false) IS NOT TRUE THEN      /*FGATE:files_upload*/
    RETURN 'feature_off';
  END IF;
  IF public._cloud_erase_job_live() IS NOT TRUE THEN                                                 /*FGATE:erase_live*/
    RETURN 'feature_off';
  END IF;
  IF coalesce((SELECT s.files_enabled FROM public.cloud_autosave_settings s WHERE s.user_id = p_user_id), false) IS NOT TRUE THEN   /*FGATE:files_enabled*/
    RETURN 'files_off';
  END IF;
  RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION public._cloud_files_gate(uuid, uuid) FROM PUBLIC, anon, authenticated, service_role;
""")
PENDING_MAX = 40
FN['_cloud_files_quota'] = ('public._cloud_files_quota(uuid,text,bigint)', f"""-- The attachment quota rule (in one place). Counts the person's unfenced blobs, pending and uploaded; a blob of the same
-- content the person already holds unfenced adds nothing. A new blob is refused when the person already has
-- {PENDING_MAX} pending blobs (registered, not confirmed, not fenced: too_many_pending; a pending blob is counted at its
-- declared size, so this bounds what can be uploaded and not yet counted) or when counted + its size would pass the
-- limit (quota_exceeded). Over the limit, stored blobs are kept: this rule refuses, it never removes. The limit is
-- _cloud_file_quota_mb(person) MB, in bigint. Answers {{quota_bytes, counted_bytes, pending, adds_bytes, reason, allowed}}.
-- Called by cloud_register_blob (under the person's settings row lock) and get_my_cloud_autosave_state; no API role may
-- execute it.
CREATE OR REPLACE FUNCTION public._cloud_files_quota(p_user_id uuid, p_sha256 text, p_size_bytes bigint)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path = '' AS $fn$
DECLARE v_quota bigint; v_counted bigint; v_pending bigint; v_adds bigint; v_reason text;
BEGIN
  v_quota := public._cloud_file_quota_mb(p_user_id)::bigint * {QUOTA_UNIT};                                  /*QUOTA:bytes*/
  SELECT coalesce(sum(b.size_bytes), 0), count(*) FILTER (WHERE b.uploaded_at IS NULL) INTO v_counted, v_pending
    FROM public.cloud_blobs b
   WHERE b.owner_user_id = p_user_id AND b.purge_requested_at IS NULL;                               /*QUOTA:counted*/
  v_adds := CASE WHEN p_sha256 IS NOT NULL AND EXISTS (SELECT 1 FROM public.cloud_blobs b
                        WHERE b.owner_user_id = p_user_id AND b.sha256 = p_sha256 AND b.purge_requested_at IS NULL)
                 THEN 0                                                                              /*QUOTA:same_content*/
                 ELSE greatest(coalesce(p_size_bytes, 0), 0) END;
  v_reason := CASE WHEN v_adds = 0 THEN NULL
                   WHEN v_pending >= {PENDING_MAX} THEN 'too_many_pending'                                     /*QUOTA:pending_cap*/
                   WHEN v_counted + v_adds <= v_quota THEN NULL                                     /*QUOTA:total*/
                   ELSE 'quota_exceeded' END;
  RETURN jsonb_build_object('quota_bytes', v_quota, 'counted_bytes', v_counted, 'pending', v_pending, 'adds_bytes', v_adds,
                            'reason', v_reason, 'allowed', v_reason IS NULL);
END
$fn$;
REVOKE ALL ON FUNCTION public._cloud_files_quota(uuid, text, bigint) FROM PUBLIC, anon, authenticated, service_role;
""")
FN_PIN = {n: md5(prosrc(s)) for n, (_, s) in FN.items()}
FN_GSIG = {n: re.search(r'REVOKE ALL ON FUNCTION (public\.\w+\([^)]*\))', s).group(1) for n, (_, s) in FN.items()}


# ------------------------------------------------------------------------------------------------ the new statements
def _seg(text, start_marker, end_marker, extra_lines=0):
    """the lines from the one holding start_marker through the one holding end_marker, plus extra_lines more"""
    ls = text.split('\n')
    a = [i for i, l in enumerate(ls) if start_marker in l]
    b = [i for i, l in enumerate(ls) if end_marker in l]
    assert len(a) == 1 and len(b) == 1 and a[0] <= b[0], (start_marker, end_marker, a, b)
    return '\n'.join(ls[a[0]:b[0] + 1 + extra_lines]) + '\n'


def _register():
    s = OLD_STMT['register']
    s = edit(s, '/*BODY:4263-s1*/', '/*BODY:4275-f2*/', 'register marker')
    s = edit(s, 'DECLARE v_uid uuid := auth.uid(); b record; v_id uuid := gen_random_uuid();\n',
             'DECLARE v_uid uuid := auth.uid(); b record; v_id uuid := gen_random_uuid(); v_gate text; v_q jsonb;\n', 'register declare')
    s = edit(s, _seg(s, '/*LOCK:register*/', '/*GATE:upload:register*/', 2),
             "  -- the person's settings row FOR NO KEY UPDATE: two registers of one person run one after the other, so the quota\n"
             "  -- below always counts the blobs the other one registered (lock order: settings, then blobs)\n"
             "  PERFORM 1 FROM public.cloud_autosave_settings WHERE user_id = v_uid FOR NO KEY UPDATE;        /*LOCK:register*/\n"
             "  v_gate := public._cloud_files_gate(v_uid, p_source_install_id);                              /*GATE:files:register*/\n"
             "  IF v_gate IS NOT NULL THEN\n"
             "    RETURN jsonb_build_object('ok', false, 'error', v_gate);\n"
             "  END IF;\n", 'register gate')
    s = edit(s, "  IF p_size_bytes > 52428800 THEN RETURN jsonb_build_object('ok', false, 'error', 'too_large'); END IF;   /*CAP:blob*/\n",
             "  IF p_size_bytes > 52428800 THEN RETURN jsonb_build_object('ok', false, 'error', 'too_large'); END IF;   /*CAP:blob*/\n"
             "  v_q := public._cloud_files_quota(v_uid, p_sha256, p_size_bytes);                             /*QUOTA:register*/\n"
             "  IF (v_q ->> 'allowed')::boolean IS NOT TRUE THEN\n"
             "    RETURN jsonb_build_object('ok', false, 'error', coalesce(v_q ->> 'reason', 'quota_exceeded'), 'quota_bytes', v_q -> 'quota_bytes',\n"
             "                              'counted_bytes', v_q -> 'counted_bytes', 'pending', v_q -> 'pending');\n"
             "  END IF;\n", 'register quota')
    return s


WRITER_BODY = r"""
/*BODY:4275-f2*/
-- File rows of this computer's messages on one deal. p_rows: [{local_id (the attachment id), content_hash, base_version?,
-- message_channel_kind (email | text), message_local_id, filename, mime_type?, size_bytes?, not_saved_reason?,
-- blob_sha256?, text_content?, text_state?, source_updated_at?}]. The message must be live, this computer's, and tied to
-- the deal by a live link; a blob only when it is the person's own, uploaded and unfenced (no row ever points at bytes
-- that are not there). A row whose content_hash is the stored one is unchanged (a re-sent batch writes nothing).
-- Lock order: settings (FOR SHARE), the deal, the blobs (id order), the file rows.
DECLARE v_uid uuid := auth.uid(); v_deal uuid; r jsonb; i integer := 0; out jsonb := '[]'::jsonb;
        cur record; v_status text; v_bad text; v_msg uuid; v_blob uuid; v_old_blob uuid; v_old_blobs uuid[] := '{}'; v_gate text;
        v_bsize bigint;
BEGIN
  IF v_uid IS NULL THEN RETURN jsonb_build_object('ok', false, 'error', 'not_entitled'); END IF;
  IF p_expected_user_id IS DISTINCT FROM v_uid THEN RETURN jsonb_build_object('ok', false, 'error', 'wrong_account'); END IF;   /*WHO:files*/
  PERFORM 1 FROM public.cloud_autosave_settings WHERE user_id = v_uid FOR SHARE;
  v_gate := public._cloud_files_gate(v_uid, p_source_install_id);                                /*GATE:files:write*/
  IF v_gate IS NOT NULL THEN
    RETURN jsonb_build_object('ok', false, 'error', v_gate);
  END IF;
  SELECT d.id INTO v_deal FROM public.cloud_deals d
   WHERE d.id = p_cloud_deal_id AND d.owner_user_id = v_uid                                  /*OWNER:files*/
     AND d.source_install_id = p_source_install_id                                           /*INSTALL:files*/
     AND d.removed_at IS NULL                                                                /*GATE:live:files*/
   FOR NO KEY UPDATE;
  IF v_deal IS NULL THEN RETURN jsonb_build_object('ok', false, 'error', 'not_found'); END IF;
  IF jsonb_typeof(p_rows) IS DISTINCT FROM 'array' THEN RETURN jsonb_build_object('ok', false, 'error', 'invalid_input'); END IF;
  IF jsonb_array_length(p_rows) > 500 THEN RETURN jsonb_build_object('ok', false, 'error', 'batch_too_large'); END IF;   /*CAP:rows:files*/
  IF octet_length(p_rows::text) > 16777216 THEN RETURN jsonb_build_object('ok', false, 'error', 'batch_too_large'); END IF;   /*CAP:bytes:files*/
  FOR r IN SELECT value FROM jsonb_array_elements(p_rows) LOOP
    IF jsonb_typeof(r) IS DISTINCT FROM 'object'
       OR jsonb_typeof(r -> 'local_id') IS DISTINCT FROM 'string' OR (length(r ->> 'local_id') BETWEEN 1 AND 200) IS NOT TRUE
       OR ((r ->> 'content_hash') ~ '^[0-9a-f]{64}$') IS NOT TRUE
       OR (r ->> 'message_channel_kind') IN ('email', 'text') IS NOT TRUE
       OR jsonb_typeof(r -> 'message_local_id') IS DISTINCT FROM 'string' OR (length(r ->> 'message_local_id') BETWEEN 1 AND 200) IS NOT TRUE
       OR (r ? 'base_version' AND jsonb_typeof(r -> 'base_version') <> 'null'
           AND (jsonb_typeof(r -> 'base_version') <> 'number' OR NOT pg_input_is_valid(r ->> 'base_version', 'bigint'))) THEN
      RETURN jsonb_build_object('ok', false, 'error', 'invalid_input', 'detail', jsonb_build_object('index', i));
    END IF;
    i := i + 1;
  END LOOP;
  -- every blob this call can attach or replace, locked once, in id order
  PERFORM 1 FROM public.cloud_blobs b
   WHERE b.owner_user_id = v_uid
     AND ((b.purge_requested_at IS NULL AND b.sha256 IN (SELECT e ->> 'blob_sha256' FROM jsonb_array_elements(p_rows) e))
          OR b.id IN (SELECT f.blob_id FROM public.cloud_message_files f
                       WHERE f.owner_user_id = v_uid
                         AND f.local_attachment_id IN (SELECT e ->> 'local_id' FROM jsonb_array_elements(p_rows) e)))
   ORDER BY b.id FOR UPDATE;                                                                 /*FILE:lockblobs*/
  FOR r IN SELECT value FROM jsonb_array_elements(p_rows) LOOP
    v_bad := public._cloud_bad_field(r, ARRAY['source_updated_at'], ARRAY[]::text[], ARRAY[]::text[], ARRAY[]::text[]);
    IF v_bad IS NULL AND (jsonb_typeof(r -> 'filename') IS DISTINCT FROM 'string' OR (length(r ->> 'filename') BETWEEN 1 AND 1000) IS NOT TRUE) THEN v_bad := 'filename'; END IF;
    IF v_bad IS NULL AND r ? 'mime_type' AND jsonb_typeof(r -> 'mime_type') <> 'null'
       AND (jsonb_typeof(r -> 'mime_type') <> 'string' OR length(r ->> 'mime_type') > 255) THEN v_bad := 'mime_type'; END IF;
    IF v_bad IS NULL AND r ? 'size_bytes' AND jsonb_typeof(r -> 'size_bytes') <> 'null'
       AND (jsonb_typeof(r -> 'size_bytes') <> 'number' OR NOT pg_input_is_valid(r ->> 'size_bytes', 'bigint')
            OR (r ->> 'size_bytes')::numeric < 0) THEN v_bad := 'size_bytes'; END IF;
    IF v_bad IS NULL AND r ->> 'not_saved_reason' IS NOT NULL
       AND (r ->> 'not_saved_reason') NOT IN ('too_large', 'no_local_file', 'quota_exceeded') THEN v_bad := 'not_saved_reason'; END IF;
    IF v_bad IS NULL AND r ->> 'blob_sha256' IS NOT NULL AND ((r ->> 'blob_sha256') ~ '^[0-9a-f]{64}$') IS NOT TRUE THEN v_bad := 'blob_sha256'; END IF;
    IF v_bad IS NULL AND r ? 'text_content' AND jsonb_typeof(r -> 'text_content') <> 'null'
       AND (jsonb_typeof(r -> 'text_content') <> 'string' OR char_length(r ->> 'text_content') > 200000) THEN v_bad := 'text_content'; END IF;
    IF v_bad IS NULL AND coalesce(r ->> 'text_state', 'none') NOT IN ('none', 'extracted', 'empty', 'not_extracted') THEN v_bad := 'text_state'; END IF;
    IF v_bad IS NOT NULL THEN
      out := out || jsonb_build_object('local_id', r ->> 'local_id', 'status', 'rejected', 'reason', 'invalid_value', 'field', v_bad);
      CONTINUE;
    END IF;
    SELECT m.id INTO v_msg FROM public.cloud_messages m
     WHERE m.owner_user_id = v_uid AND m.source_install_id = p_source_install_id               /*OWNER:filemessage*/
       AND m.channel_kind = r ->> 'message_channel_kind' AND m.local_message_id = r ->> 'message_local_id'
       AND m.removed_at IS NULL
       AND EXISTS (SELECT 1 FROM public.cloud_message_links l
                    WHERE l.cloud_message_id = m.id AND l.cloud_deal_id = v_deal AND l.owner_user_id = v_uid
                      AND l.removed_at IS NULL);                                             /*FILE:livelink*/
    IF v_msg IS NULL THEN
      out := out || jsonb_build_object('local_id', r ->> 'local_id', 'status', 'rejected', 'reason', 'parent_missing');
      CONTINUE;
    END IF;
    v_blob := NULL; v_bsize := NULL;
    IF r ->> 'blob_sha256' IS NOT NULL THEN
      SELECT b.id, b.size_bytes INTO v_blob, v_bsize FROM public.cloud_blobs b
       WHERE b.owner_user_id = v_uid                                                          /*OWNER:fileblob*/
         AND b.sha256 = r ->> 'blob_sha256'
         AND b.uploaded_at IS NOT NULL                                                        /*FILE:uploaded*/
         AND b.purge_requested_at IS NULL;                                                    /*FILE:unfenced*/
      IF v_blob IS NULL THEN
        out := out || jsonb_build_object('local_id', r ->> 'local_id', 'status', 'rejected', 'reason', 'blob_unavailable');
        CONTINUE;
      END IF;
    END IF;
    INSERT INTO public.cloud_message_files (owner_user_id, cloud_message_id, local_attachment_id, filename, content_hash, version)
    VALUES (v_uid, v_msg, r ->> 'local_id', r ->> 'filename', r ->> 'content_hash', 0)
    ON CONFLICT (cloud_message_id, local_attachment_id) DO NOTHING;                           /*FILE:key*/
    SELECT * INTO cur FROM public.cloud_message_files f
     WHERE f.cloud_message_id = v_msg AND f.local_attachment_id = r ->> 'local_id' FOR UPDATE;
    v_status := public._cloud_row_status(cur.version, cur.removed_at, cur.content_hash, r ->> 'content_hash',
                                         (r ->> 'base_version')::bigint);                    /*FILE:status*/
    IF v_status = 'applied' THEN
      v_old_blob := cur.blob_id;
      UPDATE public.cloud_message_files SET
        blob_id = v_blob, filename = r ->> 'filename', mime_type = r ->> 'mime_type',
        size_bytes = CASE WHEN v_blob IS NOT NULL THEN v_bsize ELSE (r ->> 'size_bytes')::bigint END,   /*FILE:size_from_blob*/
        not_saved_reason = r ->> 'not_saved_reason',
        text_content = r ->> 'text_content', text_state = coalesce(r ->> 'text_state', 'none'),
        source_updated_at = (r ->> 'source_updated_at')::timestamptz,
        content_hash = r ->> 'content_hash', version = cur.version + 1, updated_at = now(), removed_at = NULL
       WHERE id = cur.id RETURNING * INTO cur;
      IF v_old_blob IS NOT NULL AND v_old_blob IS DISTINCT FROM v_blob THEN
        v_old_blobs := v_old_blobs || v_old_blob;
      END IF;
    END IF;
    out := out || jsonb_build_object('local_id', r ->> 'local_id', 'cloud_id', cur.id, 'version', cur.version,
                                     'content_hash', cur.content_hash, 'status', v_status);
  END LOOP;
  PERFORM public._cloud_fence_unreferenced(v_uid, v_old_blobs);                              /*FILE:fence*/
  UPDATE public.cloud_deals SET last_synced_at = greatest(last_synced_at, clock_timestamp()) WHERE id = v_deal;   /*CLOCK:files*/
  RETURN jsonb_build_object('ok', true, 'results', out);
END """


def _writer():
    s = OLD_STMT['writer']
    return s[:s.index('AS $f$') + len('AS $f$')] + WRITER_BODY + s[s.index('$f$;\n'):]


TOMB_FILE = """  IF p_kind = 'file' THEN                                                                    /*TOMB:file*/
    -- file rows (ids = cloud_message_files.id) of this computer's own messages. Never gated on the attachments switch or
    -- setting: a removal is always taken. The deals that hold them locked first (id order), then the rows (id order); the
    -- trigger clears the name, type, size and text; the blobs no row holds any more are fenced.
    SELECT coalesce(array_agg(x.id), '{}') INTO v_deals FROM (
      SELECT d.id FROM public.cloud_deals d
       WHERE d.owner_user_id = v_uid AND d.source_install_id = p_source_install_id
         AND d.id IN (SELECT l.cloud_deal_id FROM public.cloud_message_links l
                       WHERE l.owner_user_id = v_uid
                         AND l.cloud_message_id IN (SELECT f.cloud_message_id FROM public.cloud_message_files f
                                                     WHERE f.id = ANY (p_cloud_ids) AND f.owner_user_id = v_uid))
       ORDER BY d.id FOR NO KEY UPDATE) x;                                                    /*TOMB:file_lockdeals*/
    SELECT coalesce(array_agg(x.id), '{}') INTO v_ids FROM (
      SELECT f.id FROM public.cloud_message_files f
       WHERE f.owner_user_id = v_uid AND f.id = ANY (p_cloud_ids)                             /*OWNER:file_tombstone*/
         AND EXISTS (SELECT 1 FROM public.cloud_messages m
                      WHERE m.id = f.cloud_message_id AND m.source_install_id = p_source_install_id)   /*INSTALL:file_tombstone*/
       ORDER BY f.id FOR UPDATE OF f) x;
    SELECT coalesce(array_agg(f.id), '{}'), coalesce(array_agg(f.blob_id) FILTER (WHERE f.blob_id IS NOT NULL), '{}')
      INTO v_live, v_fence FROM public.cloud_message_files f WHERE f.id = ANY (v_ids) AND f.removed_at IS NULL;
    UPDATE public.cloud_message_files f SET removed_at = now(), version = f.version + 1, updated_at = now(),
           filename = NULL, blob_id = NULL
     WHERE f.id = ANY (v_live);                                                                /*TOMB:file_remove*/
    -- as the message arm does for its deal: the deals that hold a removed file are marked as changed now
    UPDATE public.cloud_deals SET last_synced_at = greatest(last_synced_at, clock_timestamp())
     WHERE id = ANY (v_deals) AND cardinality(v_live) > 0;                                     /*CLOCK:file_tombstone*/
    FOREACH v_id IN ARRAY p_cloud_ids LOOP
      out := out || jsonb_strip_nulls(jsonb_build_object('cloud_id', v_id, 'status',
               CASE WHEN v_id = ANY (v_live) THEN 'removed' WHEN v_id = ANY (v_ids) THEN 'unchanged' ELSE 'not_found' END,
               'version', (SELECT f.version FROM public.cloud_message_files f WHERE f.id = v_id AND f.id = ANY (v_ids))));
    END LOOP;
    PERFORM public._cloud_fence_unreferenced(v_uid, v_fence);                                  /*TOMB:file_fence*/
    RETURN jsonb_build_object('ok', true, 'results', out);
  END IF;
"""


def _tombstone():
    s = OLD_STMT['tombstone']
    s = edit(s, '/*BODY:4271-s3b*/', '/*BODY:4275-f2*/', 'tombstone marker')
    s = edit(s, "  IF p_kind = 'file' THEN RETURN jsonb_build_object('ok', false, 'error', 'feature_off'); END IF;   /*TOMB:file_off*/\n", '',
             'tombstone file off')
    s = edit(s, "  EXECUTE format(\n    'SELECT array_agg(x.id) FROM (SELECT d.id FROM public.cloud_deals d\n",
             TOMB_FILE + "  EXECUTE format(\n    'SELECT array_agg(x.id) FROM (SELECT d.id FROM public.cloud_deals d\n", 'tombstone file arm')
    # the loop's old file arm joined cloud_message_files to a deal column it has no longer: kind 'file' returns above
    s = edit(s, _seg(s, 'SELECT f.blob_id INTO v_blob FROM public.cloud_message_files f WHERE f.id = v_row_id;',
                     '      v_fence := v_fence || v_blob;'),
             "      RAISE EXCEPTION 'cloud_tombstone: kind file is answered above';                       /*TOMB:file_above*/\n",
             'tombstone old file arm')
    return s


def _state():
    s = OLD_STMT['state']
    s = edit(s, "    'storage', jsonb_build_object('used_bytes', v_used, 'quota_bytes', NULL));\n",
             "    'storage', (SELECT jsonb_build_object('used_bytes', v_used, 'quota_bytes', (q ->> 'quota_bytes')::bigint,          /*STATE:quota*/\n"
             "                                          'counted_bytes', (q ->> 'counted_bytes')::bigint,\n"
             "                                          'over_quota', (q ->> 'counted_bytes')::bigint > (q ->> 'quota_bytes')::bigint)\n"
             "                  FROM (SELECT public._cloud_files_quota(v_uid, NULL, 0) AS q) z));\n", 'state quota')
    return s


def _text_clear():
    s = OLD_STMT['text_clear']
    s = edit(s, "    NEW.text_content := NULL;                                                                      /*TEXT:clear*/\n",
             "    NEW.text_content := NULL;                                                                      /*TEXT:clear*/\n"
             "    NEW.filename := NULL;                                                                          /*META:clear:name*/\n"
             "    NEW.mime_type := NULL;                                                                         /*META:clear:mime*/\n"
             "    NEW.size_bytes := NULL;                                                                        /*META:clear:size*/\n", 'text_clear meta')
    return s


NEW_STMT = {'register': _register(), 'writer': _writer(), 'tombstone': _tombstone(), 'state': _state(), 'text_clear': _text_clear()}
NEW_PIN = {k: md5(prosrc(s)) for k, s in NEW_STMT.items()}
for _k in OLD:
    assert NEW_STMT[_k].endswith(OLD_GRANTS[_k]) and NEW_STMT[_k][:60] == OLD_STMT[_k][:60], _k

TRIGGER = G1.TRIGGER
OLD_TRIGGER_SQL = G1.TRIGGER_SQL
TRIGGER_SQL = edit(OLD_TRIGGER_SQL, 'FOR EACH ROW WHEN (NEW.removed_at IS NOT NULL AND NEW.text_content IS NOT NULL)',
                   'FOR EACH ROW WHEN (NEW.removed_at IS NOT NULL\n'
                   '                   AND (NEW.text_content IS NOT NULL OR NEW.filename IS NOT NULL OR NEW.mime_type IS NOT NULL OR NEW.size_bytes IS NOT NULL))',
                   'trigger when')
META_CK = 'cloud_message_files_removed_meta_ck'
TEXT_CLEAR_NOTE = ("-- A removed file row keeps no name, type, size or text: the trigger clears all four first, so every remover keeps\n"
                   "-- working; with triggers off the CHECKs cloud_message_files_removed_text_ck and cloud_message_files_removed_meta_ck\n"
                   "-- refuse the write instead.\n")
META_CK_SQL = (f"ALTER TABLE public.cloud_message_files ADD CONSTRAINT {META_CK}\n"
               "  CHECK (removed_at IS NULL OR (filename IS NULL AND mime_type IS NULL AND size_bytes IS NULL AND blob_id IS NULL));\n")


# ------------------------------------------------------------------------------------------------ pre-check and post-check
fp = G1.fp
ROLES = G1.ROLES


# Role membership that has_function_privilege follows (a member with INHERIT holds what its granted role holds).
# mcp_reader is NOLOGIN and a member of authenticated with inherit: 20261112170000_backlog_4238_mcp_oauth_server.sql:33
# (GRANT authenticated TO mcp_reader). The only other role-to-role grant in the migrations is
# 20261112170000:34 GRANT mcp_reader TO postgres WITH INHERIT FALSE (no privilege inherited; postgres is not a checked
# role). static_problems re-derives this from the migration texts.
MEMBERS = {'authenticated': ('mcp_reader',)}


def effective(allowed):
    """the checked roles that can EXECUTE: the granted ones and their members with inherit"""
    out = set(allowed)
    for r in allowed:
        out |= set(MEMBERS.get(r, ()))
    return out


def exec_rows(sig, allowed):
    return G1.exec_rows(sig, effective(allowed))


def parsed_members():
    """role -> members with inherit, from every GRANT <role> TO <role> statement in the migrations up to V"""
    out = {}
    for f in sorted(os.listdir(os.path.join(REPO, 'supabase', 'migrations'))):
        if not f.endswith('.sql') or f[:14] > V:
            continue
        for m in re.finditer(r'^GRANT (\w+) TO (\w+)([^;]*);', rd('supabase/migrations/' + f), re.M):
            if 'INHERIT FALSE' not in m.group(3).upper():
                out.setdefault(m.group(1), set()).add(m.group(2))
    return {k: tuple(sorted(v)) for k, v in out.items()}


# the AI-app read path must not reach a write: no function owned by mcp_reader and no mcp_ / _mcp_ function names one of
# these in its body. get_my_cloud_autosave_state is not on the list: it is a read (STABLE) every reader already calls.
WRITE_FNS = ('cloud_register_blob', 'cloud_tombstone', 'cloud_upsert_files', 'cloud_confirm_blob', '_cloud_files_gate', '_cloud_files_quota')
# the transitive local rule targets the writes only (_cloud_files_quota is a read every reader reaches through the state)
WRITE_TARGETS = ('cloud_register_blob', 'cloud_tombstone', 'cloud_upsert_files', 'cloud_confirm_blob')
READ_PATH_SQL = ("NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace"
                 " AND (p.proowner = (SELECT r.oid FROM pg_catalog.pg_roles r WHERE r.rolname = 'mcp_reader') OR p.proname ~ '^_?mcp_')"
                 " AND p.prosrc ~ '\\m(" + '|'.join(WRITE_FNS) + ")\\M')")


TRIG_DEF = ("(SELECT pg_catalog.pg_get_triggerdef(t.oid) FROM pg_catalog.pg_trigger t WHERE t.tgrelid = pg_catalog.to_regclass('public.cloud_message_files')"
            f" AND t.tgname = '{TRIGGER}' AND t.tgenabled = 'O' AND t.tgfoid = pg_catalog.to_regprocedure('public._cloud_message_file_text_clear()'))")

# the trigger's WHEN read through pg_get_triggerdef: its exact deparsed text is not pinned (NOT MEASURED); the columns it tests are
TRIG_NARROW = (f"{TRIG_DEF} LIKE '%BEFORE UPDATE ON %cloud_message_files FOR EACH ROW WHEN%(new.removed_at IS NOT NULL)%(new.text_content IS NOT NULL)%'"
               f" AND {TRIG_DEF} NOT LIKE '%mime_type%'")
TRIG_WIDE = (f"{TRIG_DEF} LIKE '%BEFORE UPDATE ON %cloud_message_files FOR EACH ROW WHEN%(new.removed_at IS NOT NULL)%'"
             + ''.join(f" AND {TRIG_DEF} LIKE '%(new.{c} IS NOT NULL)%'" for c in ('text_content', 'filename', 'mime_type', 'size_bytes')))

PRE = f"""DO $pre4275f2$
DECLARE bad text[] := '{{}}'; meta jsonb := '{{}}'; f jsonb;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{PREV}') THEN
    bad := bad || 'ledger {PREV} missing'::text;
  END IF;
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version >= '{V}') THEN
    bad := bad || 'ledger {V} or a later version already present'::text;
  END IF;
""" + ''.join(f"""  f := {fp(OLD[k][2])};
  IF (f ->> 'md5' = '{OLD_PIN[k]}' AND f ->> 'owner' = 'postgres' AND f -> 'secdef' = '{str(SECDEF[k]).lower()}'::jsonb AND f ->> 'vol' = '{OLD[k][3]}'
      AND f -> 'config' = to_jsonb(ARRAY['search_path=""'])) IS NOT TRUE THEN
    bad := bad || ('{OLD[k][2]} is ' || coalesce(f::text, 'missing') || ', expected body {OLD_PIN[k]}, owner postgres');
  END IF;
  meta := meta || jsonb_build_object('{k}', f);
""" for k in OLD) + f"""  IF {' OR '.join(f"pg_catalog.to_regprocedure({lit(s)}) IS NOT NULL" for s, _ in FN.values())} THEN
    bad := bad || 'a function of {V} already present'::text;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conrelid = pg_catalog.to_regclass('public.cloud_message_files') AND k.conname = '{META_CK}') THEN
    bad := bad || 'the constraint {META_CK} already present'::text;
  END IF;
  IF ({TRIG_NARROW}) IS NOT TRUE THEN
    bad := bad || ('trigger {TRIGGER} is ' || coalesce({TRIG_DEF}, 'missing') || ', expected the {PREV} definition');
  END IF;
  -- the new CHECK must hold on the rows as they are (a removed row that still names a file, a type, a size, a blob or text):
  -- refuse rather than change any row here
  IF EXISTS (SELECT 1 FROM public.cloud_message_files f WHERE f.removed_at IS NOT NULL
               AND (f.filename IS NOT NULL OR f.mime_type IS NOT NULL OR f.size_bytes IS NOT NULL OR f.blob_id IS NOT NULL OR f.text_content IS NOT NULL)) THEN
    bad := bad || 'a removed file row still holds a name, type, size, blob or text'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'MIGRATION {V} REFUSED, nothing changed: %', bad;
  END IF;
  PERFORM set_config('keepr.m{V}_pre', meta::text, true);
END
$pre4275f2$;
"""


def post_rows():
    rows = ["    ('pre-check facts read', pre IS NOT NULL)"]
    for k in OLD:
        rows.append(f"    ('{k} body, owner, mode, config, ACL as before', (SELECT f ->> 'md5' = '{NEW_PIN[k]}' AND (f - 'md5') = (pre -> '{k}') - 'md5' FROM (SELECT {fp(OLD[k][2])} AS f) x) IS TRUE)")
        rows += exec_rows(OLD[k][2], EXEC[k])
    for n, (sig, s) in FN.items():
        rows.append(f"    ('{n} body owner config', (SELECT f ->> 'md5' = '{FN_PIN[n]}' AND f ->> 'owner' = 'postgres' AND f -> 'secdef' = 'false'::jsonb"
                    f" AND f -> 'config' = to_jsonb(ARRAY['search_path=\"\"']) FROM (SELECT {fp(sig)} AS f) x) IS TRUE)")
        rows += exec_rows(sig, set())
    rows.append(f"    ('trigger {TRIGGER} widened', ({TRIG_WIDE}) IS TRUE)")
    rows.append(f"    ('no mcp_reader-owned or mcp_ function names a write function', {READ_PATH_SQL})")
    rows.append(f"    ('constraint {META_CK} validated', EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conrelid = pg_catalog.to_regclass('public.cloud_message_files')"
                f" AND k.conname = '{META_CK}' AND k.contype = 'c' AND k.convalidated))")
    rows.append("    ('constraint cloud_message_files_removed_text_ck kept', EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conrelid = pg_catalog.to_regclass('public.cloud_message_files')"
                " AND k.conname = 'cloud_message_files_removed_text_ck' AND k.convalidated))")
    return rows


POST = (f"DO $post4275f2$\nDECLARE pre jsonb := nullif(current_setting('keepr.m{V}_pre', true), '')::jsonb; bad text[];\nBEGIN\n"
        "  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n" + ',\n'.join(post_rows()) + "\n  ) c(k, ok)\n"
        "   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n"
        f"    RAISE EXCEPTION 'POST-CHECK {V} FAILED: %', bad;\n  END IF;\nEND\n$post4275f2$;\n")

HEADER = f"""-- ============================================================================
-- Migration {V}: attachment writes (BACKLOG-4275 PR-2a)
--
-- New: _cloud_files_gate(uuid, uuid) (the write gate: entitled, computer not removed and active, messages_upload AND
--   files_upload switches on, the erase job live, the person's files_enabled on; NULL or the refusal) and
--   _cloud_files_quota(uuid, text, bigint) (the quota rule: unfenced blobs, pending and uploaded, counted; same content
--   adds nothing; over the limit refuses, never removes; limit _cloud_file_quota_mb(person)::bigint * {QUOTA_UNIT}).
--   No API role may execute either.
-- Replaced (same signature, owner, settings, grants):
--   cloud_register_blob: the settings row FOR NO KEY UPDATE, the gate, the quota (quota_exceeded).
--   cloud_upsert_files: writes file rows of this computer's messages tied to the deal by a live link; a blob only when
--     the person's own, uploaded and unfenced; a re-sent row with its stored content_hash is unchanged.
--   cloud_tombstone: kind 'file' removes file rows of this computer's messages and fences their blobs (never gated on
--     the attachments switch or setting).
--   get_my_cloud_autosave_state: storage.quota_bytes, counted_bytes, over_quota.
--   _cloud_message_file_text_clear (trigger function of {TRIGGER}): also clears filename, mime_type, size_bytes;
--     the trigger's WHEN fires when any of the four is set on a removed row.
-- New CHECK {META_CK}: a removed row has no filename, mime_type, size_bytes or blob_id (holds when
--   triggers are off).
-- Not changed: deal deletion (soft delete keeps file rows and blobs for the restore window; the purge removes them and
--   fences the blobs), turning Keepr Cloud off, the readers, the storage policies, the release switches' values.
-- Locks until commit: the pg_proc rows of the five functions; SHARE ROW EXCLUSIVE on cloud_message_files (the trigger)
--   and ACCESS EXCLUSIVE for the CHECK (it scans cloud_message_files). lock_timeout 3s first: a lock not obtained in 3
--   seconds fails the migration and nothing is applied.
-- Pre-check: {PREV} in the ledger, {V} absent; the five functions at their pinned bodies, owners and settings; the
--   trigger at its {PREV} definition; no removed row holding a name, type, size, blob or text; no object of this
--   migration present. Post-check: the five new bodies with the owners, settings and ACLs read by the pre-check; EXECUTE
--   per role; the new functions, trigger and CHECK.
-- Rollback: {REL}/rollback-{V}.sql. Generated by {REL}/gen_f2.py; do not hand-edit.
-- ============================================================================

SET LOCAL lock_timeout = '3s';
"""


def migration(over=None):
    s = dict(NEW_STMT, **(over or {}))
    return (HEADER + '\n' + PRE + '\n'
            + '-- ============================================================================ the write gate and the quota rule (owner postgres)\n'
            + FN['_cloud_files_gate'][1] + '\n' + FN['_cloud_files_quota'][1] + '\n'
            + '-- ============================================================================ a removed row keeps no name, type, size or text\n'
            + TEXT_CLEAR_NOTE + s['text_clear'] + TRIGGER_SQL + META_CK_SQL + '\n'
            + '-- ============================================================================ register: lock, gate, quota\n'
            + s['register'] + '\n'
            + '-- ============================================================================ file rows\n'
            + s['writer'] + '\n'
            + '-- ============================================================================ removal of file rows\n'
            + s['tombstone'] + '\n'
            + '-- ============================================================================ the state answer: quota keys\n'
            + s['state'] + '\n'
            + '-- ============================================================================ post-check\n' + POST)


MIGRATION = migration()
MIG_MD5 = md5(MIGRATION)

APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen_f2.py; do not hand-edit) marker: pre4275f2\n"
         f"-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n"
         "-- Re-run: the pre-check refuses (the ledger row is present and the five bodies have moved).\n\n"
         + MIGRATION + "\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
         f"VALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

# ------------------------------------------------------------------------------------------------ rollback
RB_PRE = f"""DO $pre4275f2rb$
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
""" for n, (sig, _) in FN.items()) + f"""  -- a later version of THIS item (the same day; BACKLOG-4275 S4 5556af96): other items' later versions do not depend on it
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}' AND m.version < '20261222000000') THEN
    bad := bad || ('later version of this item in the ledger: ' || (SELECT min(m.version) FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}' AND m.version < '20261222000000'));
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
  PERFORM set_config('keepr.r{V}_pre', meta::text, true);
END
$pre4275f2rb$;
"""


def rb_post_rows():
    rows = ["    ('pre-check facts read', pre IS NOT NULL)"]
    for k in OLD:
        rows.append(f"    ('{k} back at its body with the owner, mode, config and ACL it had', (SELECT f ->> 'md5' = '{OLD_PIN[k]}' AND (f - 'md5') = (pre -> '{k}') - 'md5'"
                    f" FROM (SELECT {fp(OLD[k][2])} AS f) x) IS TRUE)")
        rows += exec_rows(OLD[k][2], EXEC[k])
    rows.append("    ('new functions gone', " + ' AND '.join(f"pg_catalog.to_regprocedure({lit(sig)}) IS NULL" for sig, _ in FN.values()) + ')')
    rows.append(f"    ('trigger {TRIGGER} back at its {PREV} definition', ({TRIG_NARROW}) IS TRUE)")
    rows.append(f"    ('constraint {META_CK} gone', NOT EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conrelid = pg_catalog.to_regclass('public.cloud_message_files') AND k.conname = '{META_CK}'))")
    rows.append(f"    ('no ledger row', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}'))")
    return rows


RB_POST = (f"DO $post4275f2rb$\nDECLARE pre jsonb := nullif(current_setting('keepr.r{V}_pre', true), '')::jsonb; bad text[];\nBEGIN\n"
           "  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n" + ',\n'.join(rb_post_rows()) + "\n  ) c(k, ok)\n"
           "   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n"
           f"    RAISE EXCEPTION 'POST-CHECK ROLLBACK {V} FAILED: %', bad;\n  END IF;\nEND\n$post4275f2rb$;\n")


def rollback(over=None):
    s = dict(OLD_STMT, **(over or {}))
    return (f"-- rollback-{V}.sql (generated by {REL}/gen_f2.py; do not hand-edit)\n"
            f"-- Undoes {MIG}: the five functions' statements put back byte for byte; the trigger back at its {PREV}\n"
            f"-- definition; the CHECK {META_CK} and the two new functions dropped; the ledger row deleted. File rows and\n"
            "-- blobs written meanwhile stay (the readers stay gated by 20261221100000); a removed row keeps what it has.\n"
            f"-- Pre-check: every body is the one {V} wrote; no later version in the ledger. Else nothing changes.\n"
            "-- Post-check: the five old bodies with the owner, mode, config and ACL the new ones had; EXECUTE per role; the\n"
            "--   new objects gone; the trigger at its old definition; no ledger row.\n"
            f"-- ORDER: run this BEFORE rollback-{PREV}.sql (that rollback refuses while {V} is in the ledger).\n"
            "-- One transaction. lock_timeout 3s first.\n"
            "SET LOCAL lock_timeout = '3s';\n" + RB_PRE + '\n'
            + s['register'] + s['writer'] + s['tombstone'] + s['state'] + s['text_clear'] + OLD_TRIGGER_SQL
            + f"ALTER TABLE public.cloud_message_files DROP CONSTRAINT IF EXISTS {META_CK};\n"
            + ''.join(f"DROP FUNCTION {FN_GSIG[n]};\n" for n in FN)
            + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';\n\n" + RB_POST)


ROLLBACK = rollback()

# ------------------------------------------------------------------------------------------------ the harness
import harness_f2 as H  # noqa: E402

FILES = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK}


def all_files():
    out = dict(FILES)
    out.update(H.files(sys.modules[__name__]))
    return out


def stray_sql(files, names):
    """every .sql in the folder is written by gen_f2.py (files), gen_f1.py or probe_files.py: anything else is stray"""
    import gen_f3  # noqa: E402  (lazy: gen_f3 imports this module; PR-2b, BACKLOG-4275)
    owned = set(files) | set(G1.all_files()) | set(H.PF.PATHS.values()) | set(gen_f3.all_files())
    return [f'{REL}/{x}: a .sql file neither gen_f2.py, gen_f1.py, gen_f3.py nor probe_files.py writes (stray)' for x in sorted(names)
            if x.endswith('.sql') and f'{REL}/{x}' not in owned]


def static_problems(files):
    """text rules on the generated migration and rollback (the harness rules are in harness_f2)"""
    bad = []
    mig, rb = files[MIG], files[f'{REL}/rollback-{V}.sql']
    code = re.sub(r'--[^\n]*', '', mig)
    if re.search(r'\bmcp_settings\b', code):
        bad.append('migration: names mcp_settings (team-readers-4276.test.ts allows that only by file name)')
    if rd(M_F1) != G1.MIGRATION or md5(rd(M_F1)) != F1_MD5:
        bad.append('the PR-1 migration file moved (it is applied on the test database)')
    for k, s in NEW_STMT.items():
        if mig.count(s) != 1:
            bad.append(f'migration: the {k} statement is not the generated one')
        grants = [l for l in s.split('\n') if l.startswith(('REVOKE ', 'GRANT '))]
        if grants != [l for l in OLD_GRANTS[k].split('\n') if l]:
            bad.append(f"migration: the {k} REVOKE / GRANT are not today's lines")
    for n, (_, s) in FN.items():
        if f'REVOKE ALL ON FUNCTION {FN_GSIG[n]} FROM PUBLIC, anon, authenticated, service_role;' not in s:
            bad.append(f'migration: {n} without its REVOKE')
        if 'SECURITY INVOKER' not in s.split('$fn$')[0]:
            bad.append(f'migration: {n} must be SECURITY INVOKER (no API role executes it; its callers are SECURITY DEFINER)')
    for k, s in NEW_STMT.items():
        if 'SECURITY DEFINER' in s.split('$f')[0] and 'auth.uid()' not in s:
            bad.append(f'migration: {k} is SECURITY DEFINER without a caller check')
    # the race rule (a single-session harness cannot show it): register locks the settings row FOR NO KEY UPDATE before the
    # gate and the quota, and takes no weaker lock on it
    fn_in = lambda name: (lambda t: t[:t.index(';\n', t.index(re.search(r'\bAS (\$\w*\$)', t).group(1), t.index(' AS $') + 5)) + 2])(
        mig[mig.index(f'CREATE OR REPLACE FUNCTION public.{name}('):])
    reg = fn_in('cloud_register_blob')
    lock = "  PERFORM 1 FROM public.cloud_autosave_settings WHERE user_id = v_uid FOR NO KEY UPDATE;        /*LOCK:register*/\n"
    if reg.count(lock) != 1 or 'FOR SHARE' in reg or not (reg.index(lock) < reg.index('/*GATE:files:register*/') < reg.index('/*QUOTA:register*/') < reg.index('INSERT INTO public.cloud_blobs')):
        bad.append('migration: register does not lock the settings row FOR NO KEY UPDATE before the gate, the quota and the insert (race rule)')
    # the quota in bigint (5120 MB in bytes overflows integer)
    q = fn_in('_cloud_files_quota')
    if f'public._cloud_file_quota_mb(p_user_id)::bigint * {QUOTA_UNIT}' not in q:
        bad.append('migration: the quota is not computed in bigint')
    # one rule: register and the state call the quota function; the writer and register call the gate; nobody else counts
    for k, needle in (('register', '_cloud_files_quota('), ('state', '_cloud_files_quota('), ('register', '_cloud_files_gate('), ('writer', '_cloud_files_gate(')):
        if fn_in(OLD[k][0]).count(needle) != 1:
            bad.append(f'migration: {k} does not call {needle.rstrip("(")} exactly once')
    # the quota rule never removes
    if re.search(r'\b(UPDATE|DELETE)\b', prosrc(q)):
        bad.append('migration: the quota rule writes (it must refuse, never remove)')
    if 'TOMB:file_off' in NEW_STMT['tombstone'] or NEW_STMT['tombstone'].count('/*TOMB:file*/') != 1:
        bad.append('migration: tombstone kind file still answers feature_off')
    if META_CK_SQL not in mig or TRIGGER_SQL not in mig:
        bad.append('migration: the metadata CHECK or the widened trigger is missing')
    gl = [l for l in mig.split('\n') if l.startswith('GRANT ')]
    if sorted(gl) != sorted(l for k in OLD for l in NEW_STMT[k].split('\n') if l.startswith('GRANT ')):
        bad.append("migration: a GRANT other than today's grants of the five functions")
    for k, s in OLD_STMT.items():
        if rb.count(s) != 1:
            bad.append(f"rollback: the {k} restore is not today's statement byte for byte")
    if rb.count(OLD_TRIGGER_SQL) != 1:
        bad.append('rollback: the trigger is not put back at its old definition')
    if rb.index('$pre4275f2rb$;') > rb.index('CREATE OR REPLACE FUNCTION'):
        bad.append('rollback: the restore does not come after the pre-check')
    for k in NEW_PIN:
        if f"'{NEW_PIN[k]}'" not in rb.split('CREATE OR REPLACE FUNCTION')[0]:
            bad.append(f'rollback: the pre-check does not require the new {k} body')
    # EXECUTE rows follow role membership: every function granted to a role must expect that role's members (with
    # inherit) able to EXECUTE it, in the migration and the rollback post-checks. Membership read from the migrations.
    pm = parsed_members()
    if pm != MEMBERS:
        bad.append(f'membership constant {MEMBERS} differs from the migrations {pm}')
    for what, text in (('migration', mig), ('rollback', rb)):
        for m in re.finditer(r'^GRANT EXECUTE ON FUNCTION (public\.\w+)\(([^)]*)\) TO (\w+);', text, re.M):
            sig = m.group(1) + '(' + ','.join(x.strip().replace('timestamptz', 'timestamp with time zone') for x in m.group(2).split(',') if x.strip()) + ')'
            for member in pm.get(m.group(3), ()):
                row = f"('{sig} execute {member}', has_function_privilege('{member}', pg_catalog.to_regprocedure({lit(sig)}), 'EXECUTE') = true)"
                if text.count(row) != 1:
                    bad.append(f'{what}: {sig} is granted to {m.group(3)}, so its member {member} must be expected able to EXECUTE it (membership row)')
    # the read path reaches no write: the latest body of every mcp_ / _mcp_ function, in the migrations up to V and this one
    last = {}
    for f in sorted(os.listdir(os.path.join(REPO, 'supabase', 'migrations'))):
        if f.endswith('.sql') and f[:14] < V:
            t = rd('supabase/migrations/' + f)
            for m in re.finditer(r'^CREATE OR REPLACE FUNCTION public\.(_?mcp_\w+)\(', t, re.M):
                last[m.group(1)] = t[m.start():]
    for m in re.finditer(r'^CREATE OR REPLACE FUNCTION public\.(_?mcp_\w+)\(', mig, re.M):
        last[m.group(1)] = mig[m.start():]
    for n, t in sorted(last.items()):
        body = prosrc(t)
        hit = [w for w in WRITE_FNS if re.search(r'\b' + w + r'\b', body)]
        if hit:
            bad.append(f'read path: {n} names {", ".join(hit)} (no mcp_ / _mcp_ function may name a write function)')
    # transitive (SR 589da945 S1): over the latest body of every public function (the migrations up to V, then this one),
    # no mcp_ / _mcp_ function reaches one of the four write functions through any chain of calls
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
                bad.append(f'{p} differs from what gen_f2.py writes')
        bad += stray_sql(files, os.listdir(HERE))
        bad += static_problems(files)
        print('\n'.join(bad) if bad else f'all generated files match; static rules OK ({len(files)} files)')
        return 1 if bad else 0
    if cmd == 'bodies':
        for k in OLD:
            print(f'{k:12s} before {OLD_PIN[k]}  after {NEW_PIN[k]}')
        for n in FN:
            print(f'{n:32s} new {FN_PIN[n]}')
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
                                              'F2 controls: OK (every clean unit all PASS; every mutation unit red on its named checks)'))
        return 1 if probs else 0
    if cmd == 'selftest':
        return H.selftest(sys.modules[__name__], green_ok='--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
