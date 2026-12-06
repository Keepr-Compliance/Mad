"""BACKLOG-4272 (K1): the text of migration 20261203100000 (message layout, M1), its apply file and its rollback file.
Imported by gen.py (by file location), which is the only writer of the generated files.

Statement order (plan b.1): lock_timeout; pre-check; the four tables with their internal keys only; the conversion;
message_scope and its gate, the retired tables' refusing triggers, the orphan helper; the eleven replaced functions; the
five cross-table keys as the last DDL; the post-check.

The eleven replaced functions are extracted from the frozen migration that last defined each. Nine are edited by exact
string replacements (EDITS below; each OLD fragment must match exactly once in the extracted body or this module stops).
Three are written as whole new bodies: cloud_blob_erase_claim and cloud_blob_erase_scrub (their every message and file
statement changes), and cloud_upsert_files (its caller checks, then feature_off). The rollback restores every old
statement byte for byte from the same frozen files.
"""
import hashlib
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4271-m1'
VERSION, NAME = '20261203100000', 'backlog_4271_message_layout'
MIG_PATH = f'supabase/migrations/{VERSION}_{NAME}.sql'
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()


class EditNotApplied(SystemExit):
    pass


def one(text, old, new, what):
    n = text.count(old)
    if n != 1:
        raise EditNotApplied(f'EDIT NOT APPLIED {what}: fragment matched {n} times: {old[:120]!r}')
    return text.replace(old, new)


# ------------------------------------------------------------------------------------------------ the eleven, extracted
SOURCES = {   # function: (frozen migration, file md5, signature for the catalogue, old body md5)
    'cloud_upsert_messages': ('20261123130000_backlog_4263_messages_up_server.sql', 'public.cloud_upsert_messages(uuid,uuid,uuid,jsonb)', 'bf47b37b6978a5fd28900f325ad7dccb'),
    'cloud_upsert_files': ('20261123130000_backlog_4263_messages_up_server.sql', 'public.cloud_upsert_files(uuid,uuid,uuid,jsonb)', '1c451a46774bd4795a62ca3f0b506d1d'),
    'cloud_tombstone': ('20261123130000_backlog_4263_messages_up_server.sql', 'public.cloud_tombstone(uuid,uuid,text,uuid[])', '0377717bb08178e111b2bff2767ffd85'),
    'cloud_list_install_rows': ('20261123130000_backlog_4263_messages_up_server.sql', 'public.cloud_list_install_rows(uuid,uuid,text,uuid,integer)', 'fc083af905f66bcd6dfc8c0e5aa20636'),
    'set_my_cloud_autosave': ('20261123100000_backlog_4263_one_computer.sql', 'public.set_my_cloud_autosave(uuid,boolean,integer,uuid)', 'a7c3e96f6503fadf85dc2f6980d8942d'),
    'cloud_delete_deal': ('20261118110000_backlog_4263_todo_server_core.sql', 'public.cloud_delete_deal(uuid,uuid)', 'b7f555fedb57401163b6bc14545ffd74'),
    '_cloud_todo_purge_deal': ('20261118110000_backlog_4263_todo_server_core.sql', 'public._cloud_todo_purge_deal(uuid,uuid)', '58ed310964e9a1ff42f71df20b597c47'),
    '_cloud_fence_unreferenced': ('20261112190000_backlog_4236_cloud_autosave_schema.sql', 'public._cloud_fence_unreferenced(uuid,uuid[])', '3c9306f59e5d3e0ee74613a7e5d2b1a4'),
    'cloud_blob_erase_claim': ('20261123110000_backlog_4263_cloud_blob_erase.sql', 'public.cloud_blob_erase_claim(boolean,integer,integer)', '3eac70008dafbee6985acb8f5a9e9ba8'),
    'cloud_blob_erase_finish': ('20261123110000_backlog_4263_cloud_blob_erase.sql', 'public.cloud_blob_erase_finish(uuid,uuid[],jsonb,text)', 'f4423f812a90172c431f0083805598be'),
    'cloud_blob_erase_scrub': ('20261123110000_backlog_4263_cloud_blob_erase.sql', 'public.cloud_blob_erase_scrub(uuid,uuid,boolean,integer)', '8ef3f7c2277b9c2e1be3e640ba45f676'),
}
ROLES = {   # EXECUTE grantees (besides the owner), as the old statements grant them
    'cloud_upsert_messages': ['authenticated'], 'cloud_upsert_files': ['authenticated'], 'cloud_tombstone': ['authenticated'],
    'cloud_list_install_rows': ['authenticated'], 'set_my_cloud_autosave': ['authenticated'], 'cloud_delete_deal': ['authenticated'],
    '_cloud_todo_purge_deal': [], '_cloud_fence_unreferenced': [], 'cloud_blob_erase_claim': ['service_role'],
    'cloud_blob_erase_finish': ['service_role'], 'cloud_blob_erase_scrub': ['service_role'],
    '_cloud_message_orphans': [], '_cloud_message_scope_gate': [], '_cloud_retired_table_refuse': [],
}


def extract(fn):
    """(statement as written in its frozen file, head through 'AS $f$', body, trailing REVOKE/GRANT text, args text)"""
    path = f'supabase/migrations/{SOURCES[fn][0]}'
    s = rd(path)
    starts = [m.start() for m in re.finditer(r'CREATE OR REPLACE FUNCTION public\.' + re.escape(fn) + r'\(', s)]
    if len(starts) != 1:
        raise SystemExit(f'{fn}: {len(starts)} definitions in {path}')
    i = starts[0]
    m = re.compile(r'AS \$f\$(.*?)\$f\$;\n', re.S).search(s, i)
    head, body = s[i:m.start()] + 'AS $f$', m.group(1)
    j = m.end()
    tail = re.match(r'((?:(?:REVOKE|GRANT)[^\n]*\n)*)', s[j:]).group(1)
    stmt = s[i:j] + tail
    if md5(body) != SOURCES[fn][2]:
        raise SystemExit(f'{fn}: the extracted body md5 {md5(body)} is not the pinned {SOURCES[fn][2]}')
    args = re.search(r'ON FUNCTION public\.' + re.escape(fn) + r'\(([^)]*)\)', tail).group(1)
    return stmt, head, body, tail, args


OLD = {fn: extract(fn) for fn in SOURCES}

# ------------------------------------------------------------------------------------------------ EDITS (nine functions)
PREPASS = """  -- the call's messages in key order (owner, install, kind, local_message_id): the missing rows are inserted in that
  -- order, then every message of the call is locked in that order; the deal is locked first, above
  INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, thread_key, scope_reason, version)
  SELECT v_uid, p_source_install_id, k.kind, k.local_id, k.thread_key, 'none', 0                 /*SCOPE:none*/
    FROM (SELECT DISTINCT ON (e ->> 'channel_kind', e ->> 'local_id')
                 e ->> 'channel_kind' AS kind, e ->> 'local_id' AS local_id, e ->> 'thread_key' AS thread_key
            FROM jsonb_array_elements(p_rows) e
           WHERE coalesce(e ->> 'link_origin', 'link') <> 'review_queue'
             AND (e ->> 'channel_kind' = 'email' OR e ->> 'thread_key' IS NOT NULL)
           ORDER BY e ->> 'channel_kind', e ->> 'local_id') k
   ORDER BY k.kind, k.local_id
  ON CONFLICT (owner_user_id, source_install_id, channel_kind, local_message_id) DO NOTHING;     /*MSG:keyorder_insert*/
  PERFORM 1 FROM public.cloud_messages m
   WHERE m.owner_user_id = v_uid AND m.source_install_id = p_source_install_id
     AND (m.channel_kind, m.local_message_id) IN (SELECT e ->> 'channel_kind', e ->> 'local_id' FROM jsonb_array_elements(p_rows) e)
   ORDER BY m.channel_kind, m.local_message_id
   FOR UPDATE;                                                                                    /*MSG:keyorder_lock*/
"""

EDITS = {
    'cloud_upsert_messages': [
        ('M0 variables', "cur record; v_status text; v_body text; v_trunc boolean; v_kind text; v_state text; v_bad text;",
         "cur record; v_status text; v_body text; v_trunc boolean; v_kind text; v_state text; v_bad text;\n        v_msg uuid; v_mtrunc boolean;"),
        ('M1 key-order insert and lock of the call\'s messages',
         "  FOR r IN SELECT value FROM jsonb_array_elements(p_rows) LOOP\n    v_kind := r ->> 'channel_kind';",
         PREPASS + "  FOR r IN SELECT value FROM jsonb_array_elements(p_rows) LOOP\n    v_kind := r ->> 'channel_kind';"),
        ('M2/M3 the message, then the link of (message, deal)',
         """    INSERT INTO public.cloud_deal_messages (owner_user_id, cloud_deal_id, channel_kind, local_message_id, thread_key, content_hash, version)
    VALUES (v_uid, v_deal, v_kind, r ->> 'local_id', r ->> 'thread_key', r ->> 'content_hash', 0)
    ON CONFLICT (cloud_deal_id, channel_kind, local_message_id) DO NOTHING;
    SELECT * INTO cur FROM public.cloud_deal_messages
     WHERE cloud_deal_id = v_deal AND channel_kind = v_kind AND local_message_id = r ->> 'local_id' FOR UPDATE;
""",
         """    INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, thread_key, version)
    VALUES (v_uid, p_source_install_id, v_kind, r ->> 'local_id', r ->> 'thread_key', 0)
    ON CONFLICT (owner_user_id, source_install_id, channel_kind, local_message_id) DO NOTHING;
    SELECT m.id INTO v_msg FROM public.cloud_messages m
     WHERE m.owner_user_id = v_uid AND m.source_install_id = p_source_install_id
       AND m.channel_kind = v_kind AND m.local_message_id = r ->> 'local_id' FOR UPDATE;      /*MSG:message*/
    INSERT INTO public.cloud_message_links (owner_user_id, cloud_message_id, cloud_deal_id, content_hash, version)
    VALUES (v_uid, v_msg, v_deal, r ->> 'content_hash', 0)
    ON CONFLICT (cloud_message_id, cloud_deal_id) DO NOTHING;
    SELECT * INTO cur FROM public.cloud_message_links
     WHERE cloud_message_id = v_msg AND cloud_deal_id = v_deal FOR UPDATE;                      /*MSG:link*/
"""),
        ('M4 link facts on the link; content on the message when a column differs',
         """      UPDATE public.cloud_deal_messages SET
        local_link_id = r ->> 'local_link_id', channel = r ->> 'channel', direction = r ->> 'direction',
        subject = r ->> 'subject', body_text = v_body, body_truncated = v_trunc,
        participants = CASE WHEN jsonb_typeof(r -> 'participants') = 'null' THEN NULL ELSE r -> 'participants' END,
        thread_key = r ->> 'thread_key',
        sent_at = (r ->> 'sent_at')::timestamptz, received_at = (r ->> 'received_at')::timestamptz,
        link_source = r ->> 'link_source', link_confidence = (r ->> 'link_confidence')::double precision,
        match_reason = r ->> 'match_reason', linked_at = (r ->> 'linked_at')::timestamptz,
        link_origin = coalesce(r ->> 'link_origin', 'link'), link_state = v_state,
        hidden_from_export = (r ->> 'hidden_from_export')::boolean,
        source_updated_at = (r ->> 'source_updated_at')::timestamptz,
        content_hash = r ->> 'content_hash', version = cur.version + 1, updated_at = now(), removed_at = NULL
       WHERE id = cur.id RETURNING * INTO cur;
""",
         """      UPDATE public.cloud_message_links SET
        local_link_id = r ->> 'local_link_id',
        link_source = r ->> 'link_source', link_confidence = (r ->> 'link_confidence')::double precision,
        match_reason = r ->> 'match_reason', linked_at = (r ->> 'linked_at')::timestamptz,
        link_origin = coalesce(r ->> 'link_origin', 'link'), link_state = v_state,
        hidden_from_export = (r ->> 'hidden_from_export')::boolean,
        source_updated_at = (r ->> 'source_updated_at')::timestamptz,
        content_hash = r ->> 'content_hash', version = cur.version + 1, updated_at = now(), removed_at = NULL
       WHERE id = cur.id RETURNING * INTO cur;
      UPDATE public.cloud_messages m SET
        channel = r ->> 'channel', direction = r ->> 'direction',
        subject = r ->> 'subject', body_text = v_body, body_truncated = v_trunc,
        participants = CASE WHEN jsonb_typeof(r -> 'participants') = 'null' THEN NULL ELSE r -> 'participants' END,
        thread_key = r ->> 'thread_key',
        sent_at = (r ->> 'sent_at')::timestamptz, received_at = (r ->> 'received_at')::timestamptz,
        version = m.version + 1, updated_at = now(), removed_at = NULL
       WHERE m.id = v_msg
         AND (m.removed_at IS NOT NULL OR m.version = 0
              OR (m.channel, m.direction, m.subject, m.body_text, m.body_truncated, m.participants, m.thread_key, m.sent_at, m.received_at)
                 IS DISTINCT FROM (r ->> 'channel', r ->> 'direction', r ->> 'subject', v_body, v_trunc,
                                   CASE WHEN jsonb_typeof(r -> 'participants') = 'null' THEN NULL ELSE r -> 'participants' END,
                                   r ->> 'thread_key', (r ->> 'sent_at')::timestamptz, (r ->> 'received_at')::timestamptz));   /*MSG:content*/
"""),
        ('M5 body_truncated read from the message',
         """    out := out || jsonb_build_object('local_id', r ->> 'local_id', 'cloud_id', cur.id, 'version', cur.version,
                                     'content_hash', cur.content_hash, 'status', v_status, 'body_truncated', cur.body_truncated);
""",
         """    SELECT m.body_truncated INTO v_mtrunc FROM public.cloud_messages m WHERE m.id = v_msg;
    out := out || jsonb_build_object('local_id', r ->> 'local_id', 'cloud_id', cur.id, 'version', cur.version,
                                     'content_hash', cur.content_hash, 'status', v_status, 'body_truncated', v_mtrunc);
"""),
        ('M6 message rows inserted for rows the call then refused are removed again',
         "  UPDATE public.cloud_deals SET last_synced_at = greatest(last_synced_at, clock_timestamp()) WHERE id = v_deal;   /*MSG:touch*/",
         """  DELETE FROM public.cloud_messages m
   WHERE m.owner_user_id = v_uid AND m.source_install_id = p_source_install_id AND m.version = 0
     AND (m.channel_kind, m.local_message_id) IN (SELECT e ->> 'channel_kind', e ->> 'local_id' FROM jsonb_array_elements(p_rows) e)
     AND NOT EXISTS (SELECT 1 FROM public.cloud_message_links l WHERE l.cloud_message_id = m.id);       /*MSG:unused*/
  UPDATE public.cloud_deals SET last_synced_at = greatest(last_synced_at, clock_timestamp()) WHERE id = v_deal;   /*MSG:touch*/"""),
    ],
    'cloud_tombstone': [
        ('T1 kinds: a message tombstone removes the link',
         "  v_tab := CASE p_kind WHEN 'party' THEN 'cloud_deal_parties' WHEN 'message' THEN 'cloud_deal_messages'\n                       WHEN 'file' THEN 'cloud_deal_files' END;",
         "  v_tab := CASE p_kind WHEN 'party' THEN 'cloud_deal_parties' WHEN 'message' THEN 'cloud_message_links'\n                       WHEN 'file' THEN 'cloud_message_files' END;"),
        ('T2 file kind: feature_off (no file rows exist in step 1)',
         "  PERFORM 1 FROM public.cloud_autosave_settings WHERE user_id = v_uid FOR SHARE;\n  IF public._cloud_install_removed(v_uid, p_source_install_id) THEN                       /*GATE:install:tombstone*/",
         "  IF p_kind = 'file' THEN RETURN jsonb_build_object('ok', false, 'error', 'feature_off'); END IF;   /*TOMB:file_off*/\n"
         "  PERFORM 1 FROM public.cloud_autosave_settings WHERE user_id = v_uid FOR SHARE;\n  IF public._cloud_install_removed(v_uid, p_source_install_id) THEN                       /*GATE:install:tombstone*/"),
        ('T0 the messages of the links, locked in key order after the deals',
         "    INTO v_deals USING v_uid, p_source_install_id, p_cloud_ids;                              /*TOMB:lockdeals*/\n",
         "    INTO v_deals USING v_uid, p_source_install_id, p_cloud_ids;                              /*TOMB:lockdeals*/\n"
         "  IF p_kind = 'message' THEN\n"
         "    PERFORM 1 FROM public.cloud_messages m\n"
         "     WHERE m.owner_user_id = v_uid\n"
         "       AND m.id IN (SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.id = ANY (p_cloud_ids) AND l.owner_user_id = v_uid)\n"
         "     ORDER BY m.source_install_id, m.channel_kind, m.local_message_id FOR UPDATE;           /*TOMB:lockmessages*/\n"
         "  END IF;\n"),
        ('T3 message: the link is removed; the message goes with its last live link (orphan rule)',
         """      UPDATE public.cloud_deal_messages SET removed_at = now(), version = version + 1, updated_at = now(),
             subject = NULL, body_text = NULL, body_truncated = false, participants = NULL          /*TOMB:scrub*/
       WHERE id = v_row_id RETURNING version INTO v_row_version;
      -- the message's live file rows are removed in the same call, as kind 'file' removes them; their blobs are fenced below
      SELECT v_fence || coalesce(array_agg(x.blob_id ORDER BY x.id) FILTER (WHERE x.blob_id IS NOT NULL), '{}')
        INTO v_fence
        FROM (SELECT f.id, f.blob_id FROM public.cloud_deal_files f
               WHERE f.cloud_message_id = v_row_id AND f.cloud_deal_id = v_row_deal AND f.owner_user_id = v_uid
                 AND f.removed_at IS NULL
               ORDER BY f.id FOR UPDATE) x;                                                     /*TOMB:msgfiles:lock*/
      UPDATE public.cloud_deal_files f SET removed_at = now(), version = f.version + 1, updated_at = now(),
             filename = NULL, blob_id = NULL
       WHERE f.cloud_message_id = v_row_id AND f.cloud_deal_id = v_row_deal AND f.owner_user_id = v_uid
         AND f.removed_at IS NULL;                                                              /*TOMB:msgfiles*/
""",
         """      UPDATE public.cloud_message_links SET removed_at = now(), version = version + 1, updated_at = now()   /*TOMB:link*/
       WHERE id = v_row_id RETURNING version INTO v_row_version;
      -- the link's message is scrubbed and removed, with its files, only when no other live link remains; its blobs are
      -- fenced below
      v_fence := v_fence || public._cloud_message_orphans(v_uid,
                   ARRAY(SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.id = v_row_id));   /*TOMB:orphans*/
"""),
        ('T6 file branch: the file table', "      SELECT f.blob_id INTO v_blob FROM public.cloud_deal_files f WHERE f.id = v_row_id;",
         "      SELECT f.blob_id INTO v_blob FROM public.cloud_message_files f WHERE f.id = v_row_id;"),
        ('T7 file branch: the file table', "      UPDATE public.cloud_deal_files f SET removed_at = now(), version = version + 1, updated_at = now(),\n             filename = NULL, blob_id = NULL\n       WHERE f.id = v_row_id",
         "      UPDATE public.cloud_message_files f SET removed_at = now(), version = version + 1, updated_at = now(),\n             filename = NULL, blob_id = NULL\n       WHERE f.id = v_row_id"),
    ],
    'cloud_list_install_rows': [
        ('L1 message kind: the links (local id and channel kind from the message, below)',
         ",('message',       'cloud_deal_messages',        'local_message_id',",
         ",('message',       'cloud_message_links',        'cloud_message_id',"),
        ('L2 file kind: the file table, its deal through its message\'s first live link',
         ",('file',          'cloud_deal_files',           'local_attachment_id',  't.cloud_deal_id',",
         ",('file',          'cloud_message_files',        'local_attachment_id',  '(SELECT l.cloud_deal_id FROM public.cloud_message_links l WHERE l.cloud_message_id = t.cloud_message_id AND l.removed_at IS NULL ORDER BY l.id LIMIT 1)',"),
        ('L3 message rows: local id, channel kind and removed from the message',
         """    SELECT coalesce(jsonb_agg(e.value || jsonb_build_object('channel_kind', m.channel_kind) ORDER BY e.n), '[]'::jsonb)
      INTO v_rows
      FROM jsonb_array_elements(v_rows) WITH ORDINALITY e(value, n)
      LEFT JOIN public.cloud_deal_messages m ON m.id = (e.value ->> 'cloud_id')::uuid;
""",
         """    SELECT coalesce(jsonb_agg(e.value || jsonb_build_object('channel_kind', m.channel_kind, 'local_id', m.local_message_id,
                                                            'removed', (e.value ->> 'removed')::boolean OR m.removed_at IS NOT NULL)
                              ORDER BY e.n), '[]'::jsonb)
      INTO v_rows
      FROM jsonb_array_elements(v_rows) WITH ORDINALITY e(value, n)
      LEFT JOIN public.cloud_message_links l ON l.id = (e.value ->> 'cloud_id')::uuid
      LEFT JOIN public.cloud_messages m ON m.id = l.cloud_message_id;                          /*LIST:message_row*/
"""),
    ],
    'set_my_cloud_autosave': [
        ('S1 count', "      'messages', (SELECT count(*) FROM public.cloud_deal_messages WHERE owner_user_id = v_uid),",
         "      'messages', (SELECT count(*) FROM public.cloud_messages WHERE owner_user_id = v_uid),"),
        ('S2 count', "      'files', (SELECT count(*) FROM public.cloud_deal_files WHERE owner_user_id = v_uid),",
         "      'files', (SELECT count(*) FROM public.cloud_message_files WHERE owner_user_id = v_uid),"),
        ('S3 explicit delete of the owner\'s messages after the deals',
         "    DELETE FROM public.cloud_deals WHERE owner_user_id = v_uid;                                  /*SET:delete*/\n",
         "    DELETE FROM public.cloud_deals WHERE owner_user_id = v_uid;                                  /*SET:delete*/\n"
         "    DELETE FROM public.cloud_messages WHERE owner_user_id = v_uid;                               /*SET:messages*/\n"),
    ],
    'cloud_delete_deal': [
        ('D1 count: the links of the deal', "    'messages', (SELECT count(*) FROM public.cloud_deal_messages WHERE cloud_deal_id = v_deal),",
         "    'messages', (SELECT count(*) FROM public.cloud_message_links WHERE cloud_deal_id = v_deal),"),
        ('D2 count: files of messages whose only live link is this deal',
         "    'files', (SELECT count(*) FROM public.cloud_deal_files WHERE cloud_deal_id = v_deal)) INTO v_d;",
         "    'files', (SELECT count(*) FROM public.cloud_message_files f\n"
         "               WHERE f.cloud_message_id IN (SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.cloud_deal_id = v_deal)\n"
         "                 AND NOT EXISTS (SELECT 1 FROM public.cloud_message_links o\n"
         "                                  WHERE o.cloud_message_id = f.cloud_message_id AND o.cloud_deal_id <> v_deal AND o.removed_at IS NULL))) INTO v_d;"),
    ],
    '_cloud_todo_purge_deal': [
        ('P0 variables', "DECLARE v_rem timestamptz; v_found boolean; v_blobs uuid[]; v_max bigint; v_mark bigint;",
         "DECLARE v_rem timestamptz; v_found boolean; v_blobs uuid[]; v_max bigint; v_mark bigint; v_msgs uuid[];"),
        ('P1 the deal\'s linked messages, locked in key order',
         "  SELECT array_agg(DISTINCT f.blob_id) INTO v_blobs FROM public.cloud_deal_files f\n   WHERE f.cloud_deal_id = p_deal AND f.owner_user_id = p_owner AND f.blob_id IS NOT NULL;\n",
         "  SELECT coalesce(array_agg(x.id), '{}') INTO v_msgs FROM (\n"
         "    SELECT m.id FROM public.cloud_messages m\n"
         "     WHERE m.owner_user_id = p_owner\n"
         "       AND m.id IN (SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.cloud_deal_id = p_deal AND l.owner_user_id = p_owner)\n"
         "     ORDER BY m.source_install_id, m.channel_kind, m.local_message_id FOR UPDATE) x;           /*PURGEDEAL:messages*/\n"),
        ('P2 after the deal (its links cascade): the orphan rule, whose blobs are fenced',
         "  PERFORM public._cloud_fence_unreferenced(p_owner, v_blobs);                                      /*PURGEDEAL:fence*/",
         "  v_blobs := public._cloud_message_orphans(p_owner, v_msgs);                                       /*PURGEDEAL:orphans*/\n"
         "  PERFORM public._cloud_fence_unreferenced(p_owner, v_blobs);                                      /*PURGEDEAL:fence*/"),
    ],
    '_cloud_fence_unreferenced': [
        ('N1 reference: the message files', "     AND NOT EXISTS (SELECT 1 FROM public.cloud_deal_files f WHERE f.blob_id = b.id);       /*FENCE:unreferenced*/",
         "     AND NOT EXISTS (SELECT 1 FROM public.cloud_message_files f WHERE f.blob_id = b.id);    /*FENCE:unreferenced*/"),
    ],
    'cloud_blob_erase_finish': [
        ('E1 reference: the message files', "     AND NOT EXISTS (SELECT 1 FROM public.cloud_deal_files f WHERE f.blob_id = b.id)         /*FINISH:unreferenced*/",
         "     AND NOT EXISTS (SELECT 1 FROM public.cloud_message_files f WHERE f.blob_id = b.id)      /*FINISH:unreferenced*/"),
    ],
}

# ------------------------------------------------------------------------------------------------ whole new bodies
_uf = OLD['cloud_upsert_files'][2]
_cut = "  IF coalesce((SELECT w.messages_upload FROM public.cloud_release_switches w WHERE w.id), false) IS NOT TRUE THEN      /*GATE:upload:files*/\n"
assert _uf.count(_cut) == 1
NEW_UPSERT_FILES = (_uf[:_uf.index(_cut)].replace('/*BODY:4263*/', '/*BODY:4271*/', 1)
                    + "  -- file rows are written from step 4 on (cloud_message_files); until then every call answers feature_off\n"
                      "  RETURN jsonb_build_object('ok', false, 'error', 'feature_off');                            /*FILE:off*/\nEND ")

NEW_CLAIM = """
DECLARE
  v_run uuid;
  v_cut timestamptz := now() - interval '24 hours';                                          /*AGE:cut*/
  v_msg uuid[] := '{}';
  v_link uuid[] := '{}';
  r record;
  v_k integer;
  v_n_msg integer := 0;
  v_n_link integer := 0;
  v_n_file integer := 0;
  v_n_dep integer := 0;
  v_n_fence integer := 0;
  v_n_orphan integer := 0;
  v_n_blobs integer := 0;
  v_n_rowless integer := 0;
  v_blobs jsonb := '[]'::jsonb;
  v_rowless jsonb := '[]'::jsonb;
  v_owners jsonb := '[]'::jsonb;
  v_counts jsonb;
BEGIN
  IF auth.role() IS DISTINCT FROM 'service_role' THEN
    RAISE EXCEPTION 'service_role only' USING ERRCODE = '42501';
  END IF;
  IF p_dry_run IS NULL OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 1000
     OR p_row_limit IS NULL OR p_row_limit NOT BETWEEN 1 AND 20000 THEN
    RAISE EXCEPTION 'erase parameter outside its allowed range' USING ERRCODE = '22023';
  END IF;

  INSERT INTO public.cloud_blob_erase_runs (mode)
    VALUES (CASE WHEN p_dry_run THEN 'dry_run' ELSE 'live' END)
    RETURNING id INTO v_run;

  IF p_dry_run THEN                                                                          /*MODE:claim*/
    SELECT count(*) INTO v_n_msg FROM (
      SELECT 1 FROM public.cloud_messages m WHERE m.removed_at < v_cut LIMIT p_row_limit) x;
    SELECT count(*) INTO v_n_link FROM (
      SELECT 1 FROM public.cloud_message_links l WHERE l.removed_at < v_cut LIMIT p_row_limit) x;
    SELECT count(*) INTO v_n_dep FROM public.cloud_message_files f
     WHERE f.removed_at IS NULL
       AND f.cloud_message_id IN (SELECT m.id FROM public.cloud_messages m WHERE m.removed_at < v_cut LIMIT p_row_limit);
    SELECT count(*) INTO v_n_file FROM (
      SELECT 1 FROM public.cloud_message_files f WHERE f.removed_at < v_cut LIMIT p_row_limit) x;
    SELECT count(*) INTO v_n_orphan FROM (
      SELECT 1 FROM public.cloud_blobs b
       WHERE b.purge_requested_at IS NULL
         AND greatest(b.created_at, coalesce(b.uploaded_at, b.created_at)) < v_cut
         AND NOT EXISTS (SELECT 1 FROM public.cloud_message_files f WHERE f.blob_id = b.id)
       LIMIT p_limit) x;
    SELECT count(*) INTO v_n_blobs FROM (
      SELECT 1 FROM public.cloud_blobs b
       WHERE b.purge_requested_at IS NOT NULL
         AND NOT EXISTS (SELECT 1 FROM public.cloud_message_files f WHERE f.blob_id = b.id)
       LIMIT p_limit) x;
    SELECT count(*) INTO v_n_rowless FROM (
      SELECT 1 FROM storage.objects o
       WHERE o.bucket_id = 'cloud-deal-files' AND o.created_at < v_cut
         AND NOT EXISTS (SELECT 1 FROM public.cloud_blobs b WHERE b.storage_path = o.name)
       LIMIT p_limit) x;
  ELSE
    DELETE FROM public.cloud_blob_erase_runs WHERE started_at < now() - interval '30 days';
    DELETE FROM public.cloud_blob_erase_leases WHERE leased_until < now();

    -- a. messages removed more than 24 h ago (rows another call holds are skipped)
    SELECT coalesce(array_agg(x.id ORDER BY x.id), '{}') INTO v_msg FROM (
      SELECT m.id FROM public.cloud_messages m
       WHERE m.removed_at < v_cut                                                            /*HARD:messages_age*/
       ORDER BY m.id LIMIT p_row_limit FOR UPDATE SKIP LOCKED) x;
    -- their live file rows are removed first, their blobs fenced
    FOR r IN SELECT f.owner_user_id AS owner, array_agg(f.id ORDER BY f.id) AS ids,
                    coalesce(array_agg(f.blob_id) FILTER (WHERE f.blob_id IS NOT NULL), '{}') AS blobs
               FROM (SELECT x.id, x.owner_user_id, x.blob_id FROM public.cloud_message_files x
                      WHERE x.cloud_message_id = ANY (v_msg) AND x.removed_at IS NULL
                      ORDER BY x.id FOR UPDATE) f
              GROUP BY f.owner_user_id ORDER BY f.owner_user_id LOOP
      UPDATE public.cloud_message_files f SET removed_at = now(), version = f.version + 1, updated_at = now(),
             filename = NULL, blob_id = NULL                                                 /*HARD:message_files*/
       WHERE f.id = ANY (r.ids) AND f.removed_at IS NULL;
      GET DIAGNOSTICS v_k = ROW_COUNT;
      v_n_dep := v_n_dep + v_k;
      v_n_fence := v_n_fence + public._cloud_fence_unreferenced(r.owner, r.blobs);
    END LOOP;
    -- re-checked inside the DELETE: a message written again since it was selected is kept (its links and files go
    -- with it by their keys)
    DELETE FROM public.cloud_messages m WHERE m.id = ANY (v_msg) AND m.removed_at < v_cut;   /*HARD:messages_recheck*/
    GET DIAGNOSTICS v_n_msg = ROW_COUNT;

    -- b. links removed more than 24 h ago (whatever their message's state; they hold no content)
    SELECT coalesce(array_agg(x.id ORDER BY x.id), '{}') INTO v_link FROM (
      SELECT l.id FROM public.cloud_message_links l
       WHERE l.removed_at < v_cut                                                            /*HARD:links_age*/
       ORDER BY l.id LIMIT p_row_limit FOR UPDATE SKIP LOCKED) x;
    DELETE FROM public.cloud_message_links l WHERE l.id = ANY (v_link) AND l.removed_at < v_cut;
    GET DIAGNOSTICS v_n_link = ROW_COUNT;

    -- c. file rows removed more than 24 h ago; a blob such a row still holds is fenced after the row is gone
    FOR r IN SELECT f.owner_user_id AS owner, array_agg(f.id ORDER BY f.id) AS ids,
                    coalesce(array_agg(f.blob_id) FILTER (WHERE f.blob_id IS NOT NULL), '{}') AS blobs
               FROM (SELECT x.id, x.owner_user_id, x.blob_id FROM public.cloud_message_files x
                      WHERE x.removed_at < v_cut                                             /*HARD:files_age*/
                      ORDER BY x.id LIMIT p_row_limit FOR UPDATE SKIP LOCKED) f
              GROUP BY f.owner_user_id ORDER BY f.owner_user_id LOOP
      DELETE FROM public.cloud_message_files f WHERE f.id = ANY (r.ids) AND f.removed_at < v_cut;
      GET DIAGNOSTICS v_k = ROW_COUNT;
      v_n_file := v_n_file + v_k;
      v_n_fence := v_n_fence + public._cloud_fence_unreferenced(r.owner, r.blobs);
    END LOOP;

    -- d. blobs older than 24 h that no file row references: lock, then check references (in the helper)
    FOR r IN SELECT b.owner_user_id AS owner, array_agg(b.id ORDER BY b.id) AS ids
               FROM (SELECT x.id, x.owner_user_id FROM public.cloud_blobs x
                      WHERE x.purge_requested_at IS NULL
                        AND greatest(x.created_at, coalesce(x.uploaded_at, x.created_at)) < v_cut   /*ORPHAN:age*/
                        AND NOT EXISTS (SELECT 1 FROM public.cloud_message_files f WHERE f.blob_id = x.id)
                      ORDER BY x.created_at, x.id LIMIT p_limit) b
              GROUP BY b.owner_user_id ORDER BY b.owner_user_id LOOP
      v_n_orphan := v_n_orphan + public._cloud_fence_unreferenced(r.owner, r.ids);          /*ORPHAN:fence*/
    END LOOP;

    -- e. fenced blobs that no file row references and no other run holds
    WITH c AS (
      SELECT b.id, b.storage_path FROM public.cloud_blobs b
       WHERE b.purge_requested_at IS NOT NULL                                                /*ERASE:fenced*/
         AND NOT EXISTS (SELECT 1 FROM public.cloud_message_files f WHERE f.blob_id = b.id)  /*ERASE:unreferenced*/
         AND NOT EXISTS (SELECT 1 FROM public.cloud_blob_erase_leases l
                          WHERE l.blob_id = b.id AND l.leased_until >= now())                /*ERASE:lease*/
       ORDER BY b.purge_requested_at, b.id LIMIT p_limit
       FOR UPDATE OF b SKIP LOCKED
    ), l AS (
      INSERT INTO public.cloud_blob_erase_leases (blob_id, run_id, leased_until)
      SELECT c.id, v_run, now() + interval '5 minutes' FROM c
      ON CONFLICT (blob_id) DO UPDATE SET run_id = EXCLUDED.run_id, leased_until = EXCLUDED.leased_until
      RETURNING blob_id
    )
    SELECT coalesce(jsonb_agg(jsonb_build_object('id', c.id, 'path', c.storage_path) ORDER BY c.id), '[]'::jsonb),
           count(*)::integer
      INTO v_blobs, v_n_blobs FROM c;

    -- f. objects with no cloud_blobs row (left when a user's rows cascaded away)
    SELECT coalesce(jsonb_agg(z.name ORDER BY z.name), '[]'::jsonb), count(*)::integer INTO v_rowless, v_n_rowless FROM (
      SELECT o.name FROM storage.objects o
       WHERE o.bucket_id = 'cloud-deal-files' AND o.created_at < v_cut                       /*ROWLESS:age*/
         AND NOT EXISTS (SELECT 1 FROM public.cloud_blobs b WHERE b.storage_path = o.name)
       ORDER BY o.created_at, o.name LIMIT p_limit) z;
  END IF;

  -- g. owners whose live messages (or their live files) belong to a computer that is not the active one, by the
  -- message's own computer; oldest move first
  SELECT coalesce(jsonb_agg(o.user_id ORDER BY o.since NULLS FIRST, o.user_id), '[]'::jsonb) INTO v_owners FROM (
    SELECT s.user_id, s.active_since AS since FROM public.cloud_autosave_settings s
     WHERE coalesce((SELECT bool_or(w.one_computer) FROM public.cloud_release_switches w), false)   /*OWNERS:switch*/
       AND s.active_install_id IS NOT NULL
       AND EXISTS (SELECT 1 FROM public.cloud_messages m
                    WHERE m.owner_user_id = s.user_id AND m.removed_at IS NULL
                      AND m.source_install_id IS DISTINCT FROM s.active_install_id)                 /*OWNERS:message_install*/
     ORDER BY s.active_since NULLS FIRST, s.user_id
     LIMIT 200) o;

  v_counts := jsonb_build_object(
    'messages_hard_deleted', v_n_msg, 'links_hard_deleted', v_n_link, 'files_hard_deleted', v_n_file,
    'files_removed_with_message', v_n_dep,
    'blobs_fenced_by_delete', v_n_fence, 'orphans_fenced', v_n_orphan, 'blobs_listed', v_n_blobs,
    'rowless_listed', v_n_rowless, 'scrub_owners', jsonb_array_length(v_owners),
    'listing_capped', (v_n_blobs >= p_limit)::integer + (v_n_rowless >= p_limit)::integer);   /*COUNT:listing_capped*/
  UPDATE public.cloud_blob_erase_runs SET counts = v_counts WHERE id = v_run;

  RETURN jsonb_build_object('run_id', v_run, 'dry_run', p_dry_run, 'counts', v_counts,
                            'blobs', v_blobs, 'rowless', v_rowless, 'scrub_owners', v_owners);
END """

NEW_SCRUB = """
DECLARE
  v_found boolean;
  v_active uuid;
  v_on boolean;
  v_files uuid[] := '{}';
  v_msgs uuid[] := '{}';
  v_blobs uuid[] := '{}';
  v_nf integer := 0;
  v_nm integer := 0;
  v_fenced integer := 0;
BEGIN
  IF auth.role() IS DISTINCT FROM 'service_role' THEN
    RAISE EXCEPTION 'service_role only' USING ERRCODE = '42501';
  END IF;
  IF p_owner IS NULL OR p_dry_run IS NULL OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 1000 THEN
    RAISE EXCEPTION 'scrub parameter outside its allowed range' USING ERRCODE = '22023';
  END IF;

  IF p_dry_run THEN                                                                          /*MODE:scrub*/
    SELECT true, s.active_install_id INTO v_found, v_active
      FROM public.cloud_autosave_settings s WHERE s.user_id = p_owner;
  ELSE
    SELECT true, s.active_install_id INTO v_found, v_active
      FROM public.cloud_autosave_settings s WHERE s.user_id = p_owner
       FOR SHARE SKIP LOCKED;                                                                /*SCRUB:settings_lock*/
  END IF;
  IF v_found IS NOT TRUE THEN
    IF EXISTS (SELECT 1 FROM public.cloud_autosave_settings s WHERE s.user_id = p_owner) THEN
      UPDATE public.cloud_blob_erase_runs r
         SET counts = r.counts || jsonb_build_object('scrub_skipped', coalesce((r.counts ->> 'scrub_skipped')::bigint, 0) + 1)
       WHERE r.id = p_run_id;
      RETURN jsonb_build_object('state', 'skipped', 'scrubbed', 0, 'more', false);
    END IF;
    RETURN jsonb_build_object('state', 'none', 'scrubbed', 0, 'more', false);
  END IF;
  IF p_dry_run THEN
    v_on := coalesce((SELECT bool_or(w.one_computer) FROM public.cloud_release_switches w), false);
  ELSE
    v_on := coalesce((SELECT bool_or(x.one_computer)
                        FROM (SELECT w.one_computer FROM public.cloud_release_switches w FOR SHARE) x), false);   /*SCRUB:switch*/
  END IF;
  IF NOT v_on OR v_active IS NULL THEN                                                       /*SCRUB:applies*/
    RETURN jsonb_build_object('state', 'not_applicable', 'scrubbed', 0, 'more', false);
  END IF;

  IF p_dry_run THEN
    SELECT count(*) INTO v_nf FROM (
      SELECT 1 FROM public.cloud_message_files f
       WHERE f.owner_user_id = p_owner AND f.removed_at IS NULL
         AND EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = f.cloud_message_id AND m.owner_user_id = p_owner
                      AND m.source_install_id IS DISTINCT FROM v_active)
       LIMIT p_limit) x;
    SELECT count(*) INTO v_nm FROM (
      SELECT 1 FROM public.cloud_messages m
       WHERE m.owner_user_id = p_owner AND m.removed_at IS NULL
         AND m.source_install_id IS DISTINCT FROM v_active
       LIMIT p_limit - v_nf) x;
    UPDATE public.cloud_blob_erase_runs r
       SET counts = r.counts || jsonb_build_object('rows_would_scrub',
                      coalesce((r.counts ->> 'rows_would_scrub')::bigint, 0) + v_nf + v_nm)
     WHERE r.id = p_run_id;
    RETURN jsonb_build_object('state', 'dry_run', 'scrubbed', 0, 'would_scrub', v_nf + v_nm, 'more', false);
  END IF;

  -- file rows first (they hold the blobs), id order; a file belongs to the computer of its message
  SELECT coalesce(array_agg(x.id ORDER BY x.id), '{}'),
         coalesce(array_agg(x.blob_id) FILTER (WHERE x.blob_id IS NOT NULL), '{}')
    INTO v_files, v_blobs FROM (
    SELECT f.id, f.blob_id FROM public.cloud_message_files f
     WHERE f.owner_user_id = p_owner AND f.removed_at IS NULL
       AND EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = f.cloud_message_id AND m.owner_user_id = p_owner
                    AND m.source_install_id IS DISTINCT FROM v_active)                       /*SCRUB:inactive_files*/
     ORDER BY f.id LIMIT p_limit
     FOR UPDATE OF f) x;
  UPDATE public.cloud_message_files f SET removed_at = now(), version = f.version + 1, updated_at = now(),
         filename = NULL, blob_id = NULL                                                     /*SCRUB:files*/
   WHERE f.id = ANY (v_files) AND f.removed_at IS NULL
     AND EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = f.cloud_message_id
                  AND m.source_install_id IS DISTINCT FROM v_active);                        /*SCRUB:recheck_files*/
  GET DIAGNOSTICS v_nf = ROW_COUNT;

  IF v_nf < p_limit THEN
    -- messages of another computer, by the message's own computer, key order; scrubbed and removed with their links
    SELECT coalesce(array_agg(x.id), '{}') INTO v_msgs FROM (
      SELECT m.id FROM public.cloud_messages m
       WHERE m.owner_user_id = p_owner AND m.removed_at IS NULL
         AND m.source_install_id IS DISTINCT FROM v_active                                   /*SCRUB:inactive_messages*/
       ORDER BY m.source_install_id, m.channel_kind, m.local_message_id LIMIT p_limit - v_nf
       FOR UPDATE OF m) x;
    UPDATE public.cloud_messages m SET removed_at = now(), version = m.version + 1, updated_at = now(),
           subject = NULL, body_text = NULL, body_truncated = false, participants = NULL      /*SCRUB:messages*/
     WHERE m.id = ANY (v_msgs) AND m.removed_at IS NULL
       AND m.source_install_id IS DISTINCT FROM v_active;                                    /*SCRUB:recheck_messages*/
    GET DIAGNOSTICS v_nm = ROW_COUNT;
    UPDATE public.cloud_message_links l SET removed_at = now(), version = l.version + 1, updated_at = now()
     WHERE l.cloud_message_id = ANY (v_msgs) AND l.removed_at IS NULL
       AND EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = l.cloud_message_id AND m.removed_at IS NOT NULL);   /*SCRUB:links*/
  END IF;

  v_fenced := public._cloud_fence_unreferenced(p_owner, v_blobs);                            /*SCRUB:fence*/

  UPDATE public.cloud_blob_erase_runs r
     SET counts = r.counts || jsonb_build_object(
           'rows_scrubbed', coalesce((r.counts ->> 'rows_scrubbed')::bigint, 0) + v_nf + v_nm,
           'scrub_batches', coalesce((r.counts ->> 'scrub_batches')::bigint, 0) + 1,
           'blobs_fenced_by_scrub', coalesce((r.counts ->> 'blobs_fenced_by_scrub')::bigint, 0) + v_fenced)
   WHERE r.id = p_run_id;

  RETURN jsonb_build_object('state', 'scrubbed', 'scrubbed', v_nf + v_nm, 'files', v_nf, 'messages', v_nm,
                            'fenced', v_fenced, 'more', (v_nf + v_nm) >= p_limit);
END """

WHOLE = {'cloud_upsert_files': NEW_UPSERT_FILES, 'cloud_blob_erase_claim': NEW_CLAIM, 'cloud_blob_erase_scrub': NEW_SCRUB}
assert set(EDITS) | set(WHOLE) == set(SOURCES) and not set(EDITS) & set(WHOLE)


def new_body(fn, edits=None):
    if fn in WHOLE:
        return WHOLE[fn]
    b = OLD[fn][2]
    for name, o_, n_ in (EDITS if edits is None else edits)[fn]:
        b = one(b, o_, n_, f'{fn} {name}')
    return b


NEW = {fn: new_body(fn) for fn in SOURCES}


def grant_lines(fn, args):
    s = f'REVOKE ALL ON FUNCTION public.{fn}({args}) FROM PUBLIC, anon, authenticated, service_role;\n'
    for r in ROLES[fn]:
        s += f'GRANT EXECUTE ON FUNCTION public.{fn}({args}) TO {r};\n'
    return s


def statement(fn):
    _stmt, head, _b, _tail, args = OLD[fn]
    return head + NEW[fn] + '$f$;\n' + grant_lines(fn, args)


# ------------------------------------------------------------------------------------------------ new helpers
ORPHANS = """CREATE OR REPLACE FUNCTION public._cloud_message_orphans(p_owner uuid, p_message_ids uuid[]) RETURNS uuid[]
LANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path = '' AS $f$
/*BODY:4271*/
-- The orphan rule: of the given messages of p_owner (locked in key order), each live message with scope_reason 'none'
-- and no live link goes. One that still has link rows (all removed, by a tombstone) is scrubbed and removed with its
-- live files (the erase job deletes it after 24 h); one with no link row at all (its deal was deleted) is deleted with
-- its files. Returns the blob ids its files held, to be fenced by the caller.
DECLARE v_ids uuid[]; v_soft uuid[]; v_hard uuid[]; v_blobs uuid[];
BEGIN
  IF p_owner IS NULL OR p_message_ids IS NULL OR cardinality(p_message_ids) = 0 THEN RETURN '{}'; END IF;
  SELECT coalesce(array_agg(x.id), '{}') INTO v_ids FROM (
    SELECT m.id FROM public.cloud_messages m
     WHERE m.owner_user_id = p_owner AND m.id = ANY (p_message_ids)
     ORDER BY m.source_install_id, m.channel_kind, m.local_message_id FOR UPDATE) x;          /*ORPHAN:keyorder*/
  SELECT coalesce(array_agg(m.id) FILTER (WHERE EXISTS (SELECT 1 FROM public.cloud_message_links a WHERE a.cloud_message_id = m.id)), '{}'),
         coalesce(array_agg(m.id) FILTER (WHERE NOT EXISTS (SELECT 1 FROM public.cloud_message_links a WHERE a.cloud_message_id = m.id)), '{}')
    INTO v_soft, v_hard
    FROM public.cloud_messages m
   WHERE m.id = ANY (v_ids) AND m.removed_at IS NULL
     AND m.scope_reason = 'none'                                                               /*ORPHAN:scope*/
     AND NOT EXISTS (SELECT 1 FROM public.cloud_message_links l
                      WHERE l.cloud_message_id = m.id AND l.removed_at IS NULL);               /*ORPHAN:no_live_link*/
  SELECT coalesce(array_agg(f.blob_id ORDER BY f.id) FILTER (WHERE f.blob_id IS NOT NULL), '{}') INTO v_blobs
    FROM (SELECT x.id, x.blob_id FROM public.cloud_message_files x
           WHERE x.cloud_message_id = ANY (v_soft || v_hard) ORDER BY x.id FOR UPDATE) f;
  UPDATE public.cloud_message_files f SET removed_at = now(), version = f.version + 1, updated_at = now(),
         filename = NULL, blob_id = NULL
   WHERE f.cloud_message_id = ANY (v_soft) AND f.removed_at IS NULL;
  UPDATE public.cloud_messages m SET removed_at = now(), version = m.version + 1, updated_at = now(),
         subject = NULL, body_text = NULL, body_truncated = false, participants = NULL
   WHERE m.id = ANY (v_soft);                                                                 /*ORPHAN:soft*/
  DELETE FROM public.cloud_messages m WHERE m.id = ANY (v_hard);                              /*ORPHAN:hard*/
  RETURN v_blobs;
END $f$;
REVOKE ALL ON FUNCTION public._cloud_message_orphans(uuid, uuid[]) FROM PUBLIC, anon, authenticated, service_role;
"""

SCOPE = """-- ============================================================================ message_scope (only 'deal' in step 1)
ALTER TABLE public.cloud_autosave_settings ADD COLUMN IF NOT EXISTS message_scope text NOT NULL DEFAULT 'deal'
  CONSTRAINT cloud_autosave_settings_message_scope_ck CHECK (message_scope IN ('deal', 'people', 'all'));
CREATE OR REPLACE FUNCTION public._cloud_message_scope_gate() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $f$
/*BODY:4271*/
BEGIN
  IF NEW.message_scope IS DISTINCT FROM 'deal' THEN
    RAISE EXCEPTION 'message_scope % is not available', NEW.message_scope USING ERRCODE = '22023';
  END IF;
  RETURN NEW;
END $f$;
REVOKE ALL ON FUNCTION public._cloud_message_scope_gate() FROM PUBLIC, anon, authenticated, service_role;
CREATE OR REPLACE TRIGGER cloud_autosave_settings_scope_gate
  BEFORE INSERT OR UPDATE OF message_scope ON public.cloud_autosave_settings
  FOR EACH ROW EXECUTE FUNCTION public._cloud_message_scope_gate();

-- ============================================================================ retired tables: kept empty, writes refused
CREATE OR REPLACE FUNCTION public._cloud_retired_table_refuse() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $f$
/*BODY:4271*/
BEGIN
  RAISE EXCEPTION 'table % is retired: messages and their files are stored in cloud_messages, cloud_message_links and cloud_message_files', TG_TABLE_NAME
    USING ERRCODE = '42809';
END $f$;
REVOKE ALL ON FUNCTION public._cloud_retired_table_refuse() FROM PUBLIC, anon, authenticated, service_role;
CREATE OR REPLACE TRIGGER cloud_deal_messages_retired
  BEFORE INSERT OR UPDATE ON public.cloud_deal_messages
  FOR EACH ROW EXECUTE FUNCTION public._cloud_retired_table_refuse();
CREATE OR REPLACE TRIGGER cloud_deal_files_retired
  BEFORE INSERT OR UPDATE ON public.cloud_deal_files
  FOR EACH ROW EXECUTE FUNCTION public._cloud_retired_table_refuse();

-- ============================================================================ the orphan rule
""" + ORPHANS


def fn_body(text, fn):
    m = re.search(r'FUNCTION public\.' + re.escape(fn) + r'\(.*?AS \$f\$(.*?)\$f\$;', text, re.S)
    return m.group(1)


NEW_FN_MD5 = {fn: md5(NEW[fn]) for fn in SOURCES}
NEW_FN_MD5.update({fn: md5(fn_body(SCOPE, fn)) for fn in ('_cloud_message_orphans', '_cloud_message_scope_gate', '_cloud_retired_table_refuse')})
HELPER_SIGS = {'_cloud_message_orphans': 'public._cloud_message_orphans(uuid,uuid[])', '_cloud_message_scope_gate': 'public._cloud_message_scope_gate()',
               '_cloud_retired_table_refuse': 'public._cloud_retired_table_refuse()'}
SIGS = {**{fn: SOURCES[fn][1] for fn in SOURCES}, **HELPER_SIGS}
GRANTS = {fn: ROLES[fn] for fn in SIGS}


def secdef_vol(fn):
    head = OLD[fn][1] if fn in OLD else re.search(r'FUNCTION public\.' + re.escape(fn) + r'\(.*?AS \$f\$', SCOPE, re.S).group(0)
    return ('true' if 'SECURITY DEFINER' in head else 'false'), ('s' if ' STABLE ' in head else 'v')


# the three readers M2 replaces: the only functions besides none that may still name the retired tables after M1
READERS_180000 = {'public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamp with time zone,uuid)': '6425dc966b1c478e3f0fb6e2631cf9d9',
                  'public._mcp_r_get_message(uuid,integer)': '9ca086720cde47ec1c00397aabf4b78a',
                  'public.mcp_list_my_message_reads(text,integer)': '98591cf030d80fe8742b00c231d65f76'}
# as the post-check spells them: name(argument types), sorted bytewise
_rd = lambda s: s[len('public.'):].replace(',', ', ')
READERS_SPELLED = sorted(f'{_rd(s)} {m}' for s, m in READERS_180000.items())

# ------------------------------------------------------------------------------------------------ tables
TABLES = """-- ============================================================================ tables (internal keys only)
CREATE TABLE IF NOT EXISTS public.cloud_messages (
  id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_user_id          uuid NOT NULL,
  source_install_id      uuid NOT NULL,
  channel_kind           text NOT NULL CHECK (channel_kind IN ('email', 'text')),
  local_message_id       text NOT NULL CHECK (length(local_message_id) BETWEEN 1 AND 200),
  channel                text NULL CHECK (channel IN ('email', 'sms', 'imessage')),
  direction              text NULL,
  subject                text NULL,
  body_text              text NULL CHECK (body_text IS NULL OR char_length(body_text) <= 1000000),
  body_truncated         boolean NOT NULL DEFAULT false,
  participants           jsonb NULL,
  thread_key             text NULL,
  sent_at                timestamptz NULL,
  received_at            timestamptz NULL,
  scope_reason           text NOT NULL DEFAULT 'none' CHECK (scope_reason IN ('none', 'people', 'all')),
  version                bigint NOT NULL DEFAULT 1,
  origin                 text NOT NULL DEFAULT 'desktop' CHECK (origin IN ('desktop', 'cloud_user', 'ai_app')),
  created_at             timestamptz NOT NULL DEFAULT now(),
  updated_at             timestamptz NOT NULL DEFAULT now(),
  removed_at             timestamptz NULL,
  CONSTRAINT cloud_messages_text_thread_ck CHECK (channel_kind <> 'text' OR thread_key IS NOT NULL),
  CONSTRAINT cloud_messages_removed_scrubbed_ck CHECK (removed_at IS NULL OR (subject IS NULL AND body_text IS NULL AND participants IS NULL)),
  CONSTRAINT cloud_messages_local_uq UNIQUE (owner_user_id, source_install_id, channel_kind, local_message_id),
  CONSTRAINT cloud_messages_id_owner_uq UNIQUE (id, owner_user_id)
);
CREATE INDEX IF NOT EXISTS cloud_messages_install_idx ON public.cloud_messages (owner_user_id, source_install_id);
CREATE INDEX IF NOT EXISTS cloud_messages_removed_idx ON public.cloud_messages (removed_at) WHERE removed_at IS NOT NULL;

CREATE TABLE IF NOT EXISTS public.cloud_message_links (
  id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_user_id          uuid NOT NULL,
  cloud_message_id       uuid NOT NULL,
  cloud_deal_id          uuid NOT NULL,
  local_link_id          text NULL,
  link_source            text NULL,
  link_confidence        double precision NULL,
  match_reason           text NULL,
  linked_at              timestamptz NULL,
  link_origin            text NOT NULL DEFAULT 'link' CHECK (link_origin IN ('link', 'review_queue')),
  link_state             text NOT NULL DEFAULT 'linked' CHECK (link_state IN ('linked', 'needs_review', 'suggested')),
  hidden_from_export     boolean NOT NULL DEFAULT false,
  content_hash           text NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
  version                bigint NOT NULL DEFAULT 1,
  origin                 text NOT NULL DEFAULT 'desktop' CHECK (origin IN ('desktop', 'cloud_user', 'ai_app')),
  source_updated_at      timestamptz NULL,
  last_change_request_id uuid NULL,
  created_at             timestamptz NOT NULL DEFAULT now(),
  updated_at             timestamptz NOT NULL DEFAULT now(),
  removed_at             timestamptz NULL,
  CONSTRAINT cloud_message_links_message_fk FOREIGN KEY (cloud_message_id, owner_user_id)
    REFERENCES public.cloud_messages(id, owner_user_id) ON DELETE CASCADE,
  CONSTRAINT cloud_message_links_uq UNIQUE (cloud_message_id, cloud_deal_id)
);
CREATE INDEX IF NOT EXISTS cloud_message_links_deal_idx ON public.cloud_message_links (cloud_deal_id, cloud_message_id);
CREATE INDEX IF NOT EXISTS cloud_message_links_owner_idx ON public.cloud_message_links (owner_user_id);
CREATE INDEX IF NOT EXISTS cloud_message_links_removed_idx ON public.cloud_message_links (removed_at) WHERE removed_at IS NOT NULL;

CREATE TABLE IF NOT EXISTS public.cloud_message_files (
  id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_user_id          uuid NOT NULL,
  cloud_message_id       uuid NOT NULL,
  local_attachment_id    text NOT NULL CHECK (length(local_attachment_id) BETWEEN 1 AND 200),
  blob_id                uuid NULL,
  filename               text NULL,
  mime_type              text NULL,
  size_bytes             bigint NULL,
  not_saved_reason       text NULL CHECK (not_saved_reason IN ('too_large', 'no_local_file', 'quota_exceeded')),
  content_hash           text NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
  version                bigint NOT NULL DEFAULT 1,
  origin                 text NOT NULL DEFAULT 'desktop' CHECK (origin IN ('desktop', 'cloud_user', 'ai_app')),
  source_updated_at      timestamptz NULL,
  last_change_request_id uuid NULL,
  created_at             timestamptz NOT NULL DEFAULT now(),
  updated_at             timestamptz NOT NULL DEFAULT now(),
  removed_at             timestamptz NULL,
  CONSTRAINT cloud_message_files_live_name_ck CHECK (removed_at IS NOT NULL OR filename IS NOT NULL),
  CONSTRAINT cloud_message_files_message_fk FOREIGN KEY (cloud_message_id, owner_user_id)
    REFERENCES public.cloud_messages(id, owner_user_id) ON DELETE CASCADE,
  CONSTRAINT cloud_message_files_local_uq UNIQUE (cloud_message_id, local_attachment_id)
);
CREATE INDEX IF NOT EXISTS cloud_message_files_blob_idx ON public.cloud_message_files (blob_id);
CREATE INDEX IF NOT EXISTS cloud_message_files_message_idx ON public.cloud_message_files (cloud_message_id);
CREATE INDEX IF NOT EXISTS cloud_message_files_owner_idx ON public.cloud_message_files (owner_user_id);

CREATE TABLE IF NOT EXISTS public.cloud_message_conversion_4271 (
  read_id                uuid PRIMARY KEY,
  old_message_id         uuid NOT NULL
);

-- ============================================================================ table privileges and policies
ALTER TABLE public.cloud_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.cloud_message_links ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.cloud_message_files ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.cloud_message_conversion_4271 ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.cloud_messages FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON TABLE public.cloud_message_links FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON TABLE public.cloud_message_files FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON TABLE public.cloud_message_conversion_4271 FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON TABLE public.cloud_messages TO mcp_reader;
GRANT SELECT ON TABLE public.cloud_message_links TO mcp_reader;
GRANT SELECT ON TABLE public.cloud_message_files TO mcp_reader;
DROP POLICY IF EXISTS cloud_messages_select_own ON public.cloud_messages;
CREATE POLICY cloud_messages_select_own ON public.cloud_messages
  FOR SELECT TO mcp_reader USING (owner_user_id = (SELECT auth.uid()));
DROP POLICY IF EXISTS cloud_message_links_select_own ON public.cloud_message_links;
CREATE POLICY cloud_message_links_select_own ON public.cloud_message_links
  FOR SELECT TO mcp_reader USING (owner_user_id = (SELECT auth.uid()));
DROP POLICY IF EXISTS cloud_message_files_select_own ON public.cloud_message_files;
CREATE POLICY cloud_message_files_select_own ON public.cloud_message_files
  FOR SELECT TO mcp_reader USING (owner_user_id = (SELECT auth.uid()));
"""
NEW_TABLES = ['cloud_messages', 'cloud_message_links', 'cloud_message_files', 'cloud_message_conversion_4271']
TYPE = {'uuid': 'uuid', 'text': 'text', 'boolean': 'boolean', 'jsonb': 'jsonb', 'timestamptz': 'timestamp with time zone',
        'bigint': 'bigint', 'double': 'double precision'}


def columns(table):
    blk = TABLES[TABLES.index(f'CREATE TABLE IF NOT EXISTS public.{table} ('):]
    blk = blk[:blk.index('\n);')]
    cols = re.findall(r'^  ([a-z_]+)\s+(uuid|text|boolean|jsonb|timestamptz|bigint|double)\b', blk, re.M)
    return ','.join(f'{c} {TYPE[t]}' for c, t in cols)


COLUMNS = {t: columns(t) for t in NEW_TABLES}

# ------------------------------------------------------------------------------------------------ the migration
_pre_rows = ',\n      '.join(f"('{SIGS[fn]}', '{SOURCES[fn][2]}', '{NEW_FN_MD5[fn]}')" for fn in SOURCES)
PRECHECK = f"""DO $pre4271m1$
DECLARE r record; bad text[] := '{{}}'; v text;
BEGIN
  FOR r IN SELECT * FROM (VALUES
      {_pre_rows}
    ) x(sig, old_md5, new_md5) LOOP
    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.sig));
    IF v IS NULL OR v NOT IN (r.old_md5, r.new_md5) THEN bad := bad || (r.sig || ' ' || coalesce(v, 'missing')); END IF;
  END LOOP;
  IF pg_catalog.to_regclass('public.cloud_release_switches') IS NULL
     OR NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass('public.cloud_release_switches')
                     AND a.attname = 'messages_upload' AND NOT a.attisdropped)
     OR NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass('public.cloud_release_switches')
                     AND a.attname = 'one_computer' AND NOT a.attisdropped) THEN
    bad := bad || 'cloud_release_switches'::text;
  END IF;
  IF pg_catalog.to_regclass('public.cloud_messages') IS NOT NULL
     AND (SELECT string_agg(a.attname || ' ' || pg_catalog.format_type(a.atttypid, a.atttypmod), ',' ORDER BY a.attnum)
            FROM pg_catalog.pg_attribute a
           WHERE a.attrelid = pg_catalog.to_regclass('public.cloud_messages') AND a.attnum > 0 AND NOT a.attisdropped)
         IS DISTINCT FROM '{COLUMNS['cloud_messages']}' THEN
    bad := bad || 'cloud_messages'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'BACKLOG-4272 M1: the database is not at the state this migration needs: %', bad;
  END IF;
END
$pre4271m1$;
"""

_old_row = ("row(m.id, m.owner_user_id, m.cloud_deal_id, m.channel_kind, m.local_message_id, m.local_link_id, m.channel, m.direction, "
            "m.subject, m.body_text, m.body_truncated, m.participants, m.thread_key, m.sent_at, m.received_at, m.link_source, "
            "m.link_confidence, m.match_reason, m.linked_at, m.link_origin, m.link_state, m.hidden_from_export, m.content_hash, "
            "m.version, m.origin, m.source_updated_at, m.last_change_request_id, m.created_at, m.updated_at, m.removed_at)")
# a link and its message, as the old row: content is NULL on a removed link (as cloud_tombstone left it)
REBUILT = ("row(l.id, l.owner_user_id, l.cloud_deal_id, c.channel_kind, c.local_message_id, l.local_link_id, c.channel, c.direction, "
           "CASE WHEN l.removed_at IS NULL THEN c.subject END, CASE WHEN l.removed_at IS NULL THEN c.body_text END, "
           "CASE WHEN l.removed_at IS NULL THEN c.body_truncated ELSE false END, CASE WHEN l.removed_at IS NULL THEN c.participants END, "
           "c.thread_key, c.sent_at, c.received_at, l.link_source, l.link_confidence, l.match_reason, l.linked_at, l.link_origin, "
           "l.link_state, l.hidden_from_export, l.content_hash, l.version, l.origin, l.source_updated_at, l.last_change_request_id, "
           "l.created_at, l.updated_at, l.removed_at)")
CONVERSION = f"""-- ============================================================================ conversion (only while the old table has rows and the new one none)
DO $conv4271m1$
DECLARE n_rows bigint; n_files bigint; n_blobs bigint; n_mis bigint; n_groups bigint; n_msg bigint; n_link bigint; n_map bigint;
        v_before text; v_after text;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM public.cloud_deal_messages) OR EXISTS (SELECT 1 FROM public.cloud_messages) THEN
    RAISE NOTICE 'BACKLOG-4272 M1 conversion: nothing to convert';
    RETURN;
  END IF;
  SELECT count(*) INTO n_files FROM public.cloud_deal_files;
  SELECT count(*) INTO n_blobs FROM public.cloud_blobs;
  IF n_files > 0 OR n_blobs > 0 THEN                                                           /*CONV:no_files*/
    RAISE EXCEPTION 'BACKLOG-4272 M1 conversion refused: % file rows and % blob rows (the conversion carries no files)', n_files, n_blobs;
  END IF;
  -- the live copies of one message (same owner, computer, kind and local id) must carry the same content
  SELECT count(*) INTO n_mis FROM (
    SELECT 1 FROM public.cloud_deal_messages m JOIN public.cloud_deals d ON d.id = m.cloud_deal_id
     WHERE m.removed_at IS NULL
     GROUP BY m.owner_user_id, d.source_install_id, m.channel_kind, m.local_message_id
    HAVING count(DISTINCT md5(row(m.channel, m.direction, m.subject, m.body_text, m.body_truncated, m.participants,
                                  m.thread_key, m.sent_at, m.received_at)::text)) > 1) x;
  IF n_mis > 0 THEN                                                                             /*CONV:mismatch*/
    RAISE EXCEPTION 'BACKLOG-4272 M1 conversion refused: % messages whose live copies differ in content', n_mis;
  END IF;
  SELECT count(*), md5(string_agg({_old_row}::text, '|' ORDER BY m.id)) INTO n_rows, v_before FROM public.cloud_deal_messages m;

  -- one message per (owner, computer, kind, local id); its id is the id of its representative row: the live row
  -- updated last (ties: smallest id), or, when every row is removed, the row removed last
  INSERT INTO public.cloud_messages (id, owner_user_id, source_install_id, channel_kind, local_message_id, channel, direction,
                                     subject, body_text, body_truncated, participants, thread_key, sent_at, received_at,
                                     scope_reason, version, origin, created_at, updated_at, removed_at)
  SELECT g.id, g.owner_user_id, g.inst, g.channel_kind, g.local_message_id, g.channel, g.direction,
         CASE WHEN g.all_removed THEN NULL ELSE g.subject END, CASE WHEN g.all_removed THEN NULL ELSE g.body_text END,
         CASE WHEN g.all_removed THEN false ELSE g.body_truncated END, CASE WHEN g.all_removed THEN NULL ELSE g.participants END,
         g.thread_key, g.sent_at, g.received_at, 'none', g.version, g.origin, g.g_created, g.g_updated,
         CASE WHEN g.all_removed THEN g.g_removed END
    FROM (SELECT DISTINCT ON (m.owner_user_id, d.source_install_id, m.channel_kind, m.local_message_id)
                 m.*, d.source_install_id AS inst,
                 min(m.created_at) OVER w AS g_created, max(m.updated_at) OVER w AS g_updated,
                 bool_and(m.removed_at IS NOT NULL) OVER w AS all_removed, max(m.removed_at) OVER w AS g_removed
            FROM public.cloud_deal_messages m JOIN public.cloud_deals d ON d.id = m.cloud_deal_id
          WINDOW w AS (PARTITION BY m.owner_user_id, d.source_install_id, m.channel_kind, m.local_message_id)
           ORDER BY m.owner_user_id, d.source_install_id, m.channel_kind, m.local_message_id,
                    (m.removed_at IS NULL) DESC, CASE WHEN m.removed_at IS NULL THEN m.updated_at END DESC NULLS LAST,
                    m.removed_at DESC NULLS LAST, m.id) g;                                        /*CONV:representative*/
  GET DIAGNOSTICS n_msg = ROW_COUNT;

  -- one link per old row, with the old row's id and every link column unchanged
  INSERT INTO public.cloud_message_links (id, owner_user_id, cloud_message_id, cloud_deal_id, local_link_id, link_source,
                                          link_confidence, match_reason, linked_at, link_origin, link_state, hidden_from_export,
                                          content_hash, version, origin, source_updated_at, last_change_request_id,
                                          created_at, updated_at, removed_at)
  SELECT m.id, m.owner_user_id, c.id, m.cloud_deal_id, m.local_link_id, m.link_source, m.link_confidence, m.match_reason,
         m.linked_at, m.link_origin, m.link_state, m.hidden_from_export, m.content_hash, m.version, m.origin,
         m.source_updated_at, m.last_change_request_id, m.created_at, m.updated_at, m.removed_at
    FROM public.cloud_deal_messages m JOIN public.cloud_deals d ON d.id = m.cloud_deal_id
    JOIN public.cloud_messages c ON c.owner_user_id = m.owner_user_id AND c.source_install_id = d.source_install_id
                                AND c.channel_kind = m.channel_kind AND c.local_message_id = m.local_message_id;   /*CONV:links*/
  GET DIAGNOSTICS n_link = ROW_COUNT;

  -- the read log names messages: a read of a non-representative row now names its message (the old id is kept, for the rollback)
  INSERT INTO public.cloud_message_conversion_4271 (read_id, old_message_id)
  SELECT r.id, r.cloud_message_id FROM public.mcp_message_reads r
    JOIN public.cloud_message_links l ON l.id = r.cloud_message_id AND l.owner_user_id = r.user_id
   WHERE l.cloud_message_id <> l.id;
  GET DIAGNOSTICS n_map = ROW_COUNT;
  UPDATE public.mcp_message_reads r SET cloud_message_id = l.cloud_message_id
    FROM public.cloud_message_links l
   WHERE l.id = r.cloud_message_id AND l.owner_user_id = r.user_id AND l.cloud_message_id <> l.id;   /*CONV:read_log*/

  DELETE FROM public.cloud_deal_messages;                                                       /*CONV:empty_old*/

  -- every old row comes back, column for column, from its link and its message
  SELECT count(*) INTO n_groups FROM (SELECT DISTINCT owner_user_id, source_install_id, channel_kind, local_message_id FROM public.cloud_messages) x;
  SELECT md5(string_agg({REBUILT}::text, '|' ORDER BY l.id)) INTO v_after
    FROM public.cloud_message_links l JOIN public.cloud_messages c ON c.id = l.cloud_message_id;
  IF n_link <> n_rows OR n_msg <> n_groups OR v_after IS DISTINCT FROM v_before
     OR (SELECT count(*) FROM public.cloud_message_links) <> n_rows THEN                       /*CONV:assert*/
    RAISE EXCEPTION 'BACKLOG-4272 M1 conversion check failed: rows % links % messages % groups % fingerprint %/%',
      n_rows, n_link, n_msg, n_groups, v_before, v_after;
  END IF;
  RAISE NOTICE 'BACKLOG-4272 M1 conversion: % rows, % messages, % read-log rows mapped, fingerprint %', n_rows, n_msg, n_map, v_before;
END
$conv4271m1$;
"""

FKS = [('cloud_messages', 'cloud_messages_owner_fk', 'FOREIGN KEY (owner_user_id) REFERENCES auth.users(id) ON DELETE CASCADE'),
       ('cloud_message_links', 'cloud_message_links_owner_fk', 'FOREIGN KEY (owner_user_id) REFERENCES auth.users(id) ON DELETE CASCADE'),
       ('cloud_message_files', 'cloud_message_files_owner_fk', 'FOREIGN KEY (owner_user_id) REFERENCES auth.users(id) ON DELETE CASCADE'),
       ('cloud_message_links', 'cloud_message_links_deal_fk', 'FOREIGN KEY (cloud_deal_id, owner_user_id) REFERENCES public.cloud_deals(id, owner_user_id) ON DELETE CASCADE'),
       ('cloud_message_files', 'cloud_message_files_blob_fk', 'FOREIGN KEY (blob_id, owner_user_id) REFERENCES public.cloud_blobs(id, owner_user_id) ON DELETE SET NULL (blob_id)')]
FK_SECTION = ("-- ============================================================================ cross-table keys: the last DDL\n"
              "-- Adding a key takes SHARE ROW EXCLUSIVE on the table it references (auth.users, cloud_deals, cloud_blobs) until commit.\n"
              + ''.join(f'ALTER TABLE public.{t} DROP CONSTRAINT IF EXISTS {c};\n' for t, c, _d in FKS)
              + "DO $fkt4271m1$ BEGIN PERFORM pg_catalog.set_config('keepr.m4271_fk_start', clock_timestamp()::text, true); END $fkt4271m1$;\n"
              + ''.join(f'ALTER TABLE public.{t} ADD CONSTRAINT {c} {d};\n' for t, c, d in FKS))


def _facts(fn):
    sd, vol = secdef_vol(fn)
    grantees = sorted(set(ROLES[fn]) | {'postgres'})
    arr = 'ARRAY[' + ', '.join(f"'{g}'" for g in grantees) + ']'
    return (f"(SELECT md5(p.prosrc) = '{NEW_FN_MD5[fn]}' AND p.prosecdef = {sd} AND p.provolatile = '{vol}'\n"
            f"          AND array_to_string(p.proconfig, ',') = 'search_path=\"\"' AND p.proowner = 'postgres'::regrole::oid\n"
            f"          AND (SELECT array_agg(DISTINCT a.grantee::regrole::text ORDER BY a.grantee::regrole::text) FROM pg_catalog.aclexplode(p.proacl) a\n"
            f"                WHERE a.privilege_type = 'EXECUTE') = {arr}\n"
            f"          AND NOT EXISTS (SELECT 1 FROM pg_catalog.aclexplode(p.proacl) a WHERE a.grantee = 0)\n"
            f"        FROM pg_catalog.pg_proc p WHERE p.oid = '{SIGS[fn]}'::regprocedure)")


_readers = ', '.join(f"'{x}'" for x in READERS_SPELLED)
_fn_facts = ',\n    '.join(f"'{fn}', {_facts(fn)}" for fn in SIGS)
_ALLP = 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER'
_COLP = 'SELECT, INSERT, UPDATE, REFERENCES'
_tab_facts = ',\n    '.join(
    f"'{t}', (SELECT c.relrowsecurity FROM pg_catalog.pg_class c WHERE c.oid = 'public.{t}'::regclass)"
    f" AND NOT has_table_privilege('anon', 'public.{t}', '{_ALLP}') AND NOT has_table_privilege('authenticated', 'public.{t}', '{_ALLP}')"
    f" AND NOT has_table_privilege('service_role', 'public.{t}', '{_ALLP}')"
    # column-level grants are not seen by has_table_privilege: none of any kind for the three API roles
    + ''.join(f" AND NOT has_any_column_privilege('{r}', 'public.{t}', '{_COLP}')" for r in ('anon', 'authenticated', 'service_role'))
    + (f" AND has_table_privilege('mcp_reader', 'public.{t}', 'SELECT')"
       f" AND NOT has_table_privilege('mcp_reader', 'public.{t}', 'INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER')"
       f" AND EXISTS (SELECT 1 FROM pg_catalog.pg_policies p WHERE p.schemaname = 'public' AND p.tablename = '{t}' AND p.policyname = '{t}_select_own'"
       f" AND p.roles = '{{mcp_reader}}' AND p.cmd = 'SELECT')" if t != 'cloud_message_conversion_4271' else
       f" AND NOT has_table_privilege('mcp_reader', 'public.{t}', '{_ALLP}')")
    for t in NEW_TABLES)
_fk_facts = ' AND '.join(f"EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conname = '{c}' AND k.conrelid = 'public.{t}'::regclass"
                         f" AND k.contype = 'f' AND k.convalidated)" for t, c, _d in FKS)
POSTCHECK = f"""-- ============================================================================ post-check
DO $post4271m1$
DECLARE v jsonb; bad text[];
BEGIN
  SELECT jsonb_build_object(
    {_fn_facts},
    'columns', (SELECT bool_and((SELECT string_agg(a.attname || ' ' || pg_catalog.format_type(a.atttypid, a.atttypmod), ',' ORDER BY a.attnum)
                                   FROM pg_catalog.pg_attribute a WHERE a.attrelid = x.rel AND a.attnum > 0 AND NOT a.attisdropped) = x.cols)
                  FROM (VALUES {', '.join(f"('public.{t}'::regclass, '{COLUMNS[t]}')" for t in NEW_TABLES)}) x(rel, cols)),
    {_tab_facts},
    'cross_table_keys', {_fk_facts},
    'message_scope', EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.cloud_autosave_settings'::regclass
                              AND a.attname = 'message_scope' AND NOT a.attisdropped)
                     AND EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgname = 'cloud_autosave_settings_scope_gate'
                                  AND t.tgrelid = 'public.cloud_autosave_settings'::regclass AND t.tgenabled = 'O'),
    'retired_refused', (SELECT count(*) FROM pg_catalog.pg_trigger t WHERE t.tgenabled = 'O'
                         AND ((t.tgname = 'cloud_deal_messages_retired' AND t.tgrelid = 'public.cloud_deal_messages'::regclass)
                           OR (t.tgname = 'cloud_deal_files_retired' AND t.tgrelid = 'public.cloud_deal_files'::regclass))) = 2,
    'retired_select_kept', has_table_privilege('authenticated', 'public.cloud_deal_messages', 'SELECT')
                           AND has_table_privilege('authenticated', 'public.cloud_deal_files', 'SELECT'),
    'retired_empty', NOT EXISTS (SELECT 1 FROM public.cloud_deal_messages),
    'retired_named_by_readers_only', (SELECT coalesce(array_agg(x.sig || ' ' || x.m ORDER BY x.sig COLLATE "C"), '{{}}')
                                        FROM (SELECT p.proname || '(' || pg_catalog.oidvectortypes(p.proargtypes) || ')' AS sig, md5(p.prosrc) AS m
                                                FROM pg_catalog.pg_proc p
                                               WHERE p.pronamespace = 'public'::regnamespace
                                                 AND (strpos(p.prosrc, 'cloud_deal_messages') > 0 OR strpos(p.prosrc, 'cloud_deal_files') > 0)) x)
                                     = ARRAY[{_readers}]) INTO v;
  SELECT array_agg(e.key ORDER BY e.key) INTO bad FROM jsonb_each(v) e WHERE e.value IS DISTINCT FROM 'true'::jsonb;
  PERFORM pg_catalog.set_config('keepr.m4271_fk_ms',
            (round(extract(epoch FROM clock_timestamp() - nullif(current_setting('keepr.m4271_fk_start', true), '')::timestamptz) * 1000))::text, true);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK {VERSION} FAILED: %', bad;
  END IF;
END
$post4271m1$;
"""

HEADER = f"""-- ============================================================================
-- Migration {VERSION}: message layout (BACKLOG-4272, step 1, M1)
-- Generated by {REL}/gen.py; do not hand-edit.
--
-- New tables: cloud_messages (one row per message per owner, computer, kind and local id), cloud_message_links (one row
-- per message and deal; every link fact), cloud_message_files (file rows of a message), cloud_message_conversion_4271
-- (ids only). cloud_deal_messages and cloud_deal_files are kept, emptied by the conversion; a trigger on each refuses
-- INSERT and UPDATE; authenticated keeps SELECT on them (20261203110000 revokes it).
-- cloud_autosave_settings.message_scope (only 'deal' is accepted in step 1).
-- Conversion of existing rows (when the old table has rows and the new ones none): refused when any file or blob row
-- exists, or when the live copies of one message differ in content; one message per (owner, computer, kind, local id)
-- with the id of its representative row; one link per old row with the old row's id; the read log names messages;
-- the old table emptied; every old row is rebuilt from its link and message and compared before anything commits.
-- Replaced functions (pre-check: each at its old body or at this file's): cloud_upsert_messages, cloud_upsert_files,
-- cloud_tombstone, cloud_list_install_rows, set_my_cloud_autosave, cloud_delete_deal, _cloud_todo_purge_deal,
-- _cloud_fence_unreferenced, cloud_blob_erase_claim, cloud_blob_erase_finish, cloud_blob_erase_scrub.
-- New functions: _cloud_message_orphans, _cloud_message_scope_gate, _cloud_retired_table_refuse.
--
-- Versions: link.version advances whenever the record hash on the link changes (and on remove and restore); a
--   desktop's base_version is the link's version and every answer's version is the link's. message.version is
--   internal and never returned.
-- Id kinds are never mixed: after the conversion a message id can equal one of its link ids; every function states
--   which kind of id it takes (cloud_tombstone 'message': link ids; readers: message ids) and none resolves one id
--   against both tables.
-- Lock order: the settings row (FOR SHARE in writers, FOR UPDATE in turn-off), then deals (id order), then messages
--   (key order: owner, computer, kind, local id), then links (message, deal), then blobs (id order), then file rows.
--   The erase scrub keeps its own order (settings SKIP LOCKED, switches, files, messages, blobs); the erase claim
--   skips locked message, link and file rows.
-- The five cross-table keys (to auth.users, cloud_deals, cloud_blobs) are the last DDL, right before the post-check.
-- lock_timeout 3s is the first statement: if a lock is not obtained within 3 seconds nothing is applied.
-- Rollback: {REL}/rollback-{VERSION}.sql (after 20261203110000's rollback).
-- ============================================================================

SET LOCAL lock_timeout = '3s';

"""

FN_SECTION = ("-- ============================================================================ replaced functions\n"
              + '\n'.join(statement(fn) for fn in SOURCES))
MIG = HEADER + PRECHECK + '\n' + TABLES + '\n' + CONVERSION + '\n' + SCOPE + '\n' + FN_SECTION + '\n' + FK_SECTION + POSTCHECK

APPLY = (f"-- apply-{VERSION}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
         f"-- The migration text unchanged, then its ledger row. Sent as one call: if any statement fails, nothing is applied.\n"
         + MIG + f"\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\nVALUES ('{VERSION}', '{NAME}', ARRAY[]::text[]);\n")

# ------------------------------------------------------------------------------------------------ the rollback
_rb_pre_rows = ',\n      '.join(f"('{SIGS[fn]}', '{NEW_FN_MD5[fn]}')" for fn in SOURCES)
_rb_readers = ',\n      '.join(f"('{s}', '{m}')" for s, m in sorted(READERS_180000.items()))
_rb_post_rows = ',\n      '.join(f"('{SIGS[fn]}', '{SOURCES[fn][2]}')" for fn in SOURCES)
ROLLBACK = f"""-- rollback-{VERSION}.sql (generated by {REL}/gen.py; do not hand-edit)
-- Rolls migration {VERSION} back, after 20261203110000's rollback. lock_timeout first; a pre-check (the eleven functions at
-- this migration's bodies, the three readers at their 20261123180000 bodies); the refusing triggers dropped; every
-- link written back to cloud_deal_messages as a row with the link's id (content from its message; none on a removed
-- link) and the read log restored from cloud_message_conversion_4271; the eleven statements of their frozen migrations,
-- byte for byte; the new triggers, column, tables and functions dropped; the ledger row deleted; a post-check.
SET LOCAL lock_timeout = '3s';
DO $prerb4271m1$
DECLARE r record; bad text[] := '{{}}'; v text;
BEGIN
  FOR r IN SELECT * FROM (VALUES
      {_rb_pre_rows},
      {_rb_readers}
    ) x(sig, want) LOOP
    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.sig));
    IF v IS DISTINCT FROM r.want THEN bad := bad || (r.sig || ' ' || coalesce(v, 'missing')); END IF;
  END LOOP;
  -- the existence test and the row test are separate expressions: a condition is planned whole, so a query on a missing
  -- table in the same expression fails on planning (42P01) instead of being reported here; ELSIF is planned only if reached
  IF pg_catalog.to_regclass('public.cloud_message_files') IS NULL THEN
    bad := bad || 'cloud_message_files absent ({VERSION} is not applied)'::text;
  ELSIF EXISTS (SELECT 1 FROM public.cloud_message_files) THEN
    bad := bad || 'cloud_message_files has rows (they cannot be restored)'::text;                /*RB:no_files*/
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {VERSION}: not at the expected state: %', bad;
  END IF;
END
$prerb4271m1$;
DROP TRIGGER IF EXISTS cloud_deal_messages_retired ON public.cloud_deal_messages;
DROP TRIGGER IF EXISTS cloud_deal_files_retired ON public.cloud_deal_files;
DO $revconv4271m1$
BEGIN
  INSERT INTO public.cloud_deal_messages (id, owner_user_id, cloud_deal_id, channel_kind, local_message_id, local_link_id, channel,
                                          direction, subject, body_text, body_truncated, participants, thread_key, sent_at,
                                          received_at, link_source, link_confidence, match_reason, linked_at, link_origin, link_state,
                                          hidden_from_export, content_hash, version, origin, source_updated_at,
                                          last_change_request_id, created_at, updated_at, removed_at)
  SELECT (x.r).* FROM (SELECT {REBUILT}::public.cloud_deal_messages AS r
                         FROM public.cloud_message_links l JOIN public.cloud_messages c ON c.id = l.cloud_message_id) x;
  UPDATE public.mcp_message_reads r SET cloud_message_id = k.old_message_id
    FROM public.cloud_message_conversion_4271 k WHERE k.read_id = r.id;
END
$revconv4271m1$;
""" + '\n'.join(OLD[fn][0] for fn in SOURCES) + f"""DROP TRIGGER IF EXISTS cloud_autosave_settings_scope_gate ON public.cloud_autosave_settings;
ALTER TABLE public.cloud_autosave_settings DROP COLUMN IF EXISTS message_scope;
DROP TABLE IF EXISTS public.cloud_message_files;
DROP TABLE IF EXISTS public.cloud_message_links;
DROP TABLE IF EXISTS public.cloud_messages;
DROP TABLE IF EXISTS public.cloud_message_conversion_4271;
DROP FUNCTION IF EXISTS public._cloud_message_orphans(uuid, uuid[]);
DROP FUNCTION IF EXISTS public._cloud_message_scope_gate();
DROP FUNCTION IF EXISTS public._cloud_retired_table_refuse();
DELETE FROM supabase_migrations.schema_migrations WHERE version = '{VERSION}';
DO $postrb4271m1$
DECLARE r record; bad text[] := '{{}}'; v text;
BEGIN
  FOR r IN SELECT * FROM (VALUES
      {_rb_post_rows}
    ) x(sig, want) LOOP
    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.sig));
    IF v IS DISTINCT FROM r.want THEN bad := bad || (r.sig || ' ' || coalesce(v, 'missing')); END IF;
  END LOOP;
  IF pg_catalog.to_regclass('public.cloud_messages') IS NOT NULL OR pg_catalog.to_regclass('public.cloud_message_links') IS NOT NULL
     OR pg_catalog.to_regclass('public.cloud_message_files') IS NOT NULL OR pg_catalog.to_regclass('public.cloud_message_conversion_4271') IS NOT NULL
     OR pg_catalog.to_regprocedure('public._cloud_message_orphans(uuid,uuid[])') IS NOT NULL
     OR EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.cloud_autosave_settings'::regclass
                 AND a.attname = 'message_scope' AND NOT a.attisdropped)
     OR EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgname IN ('cloud_deal_messages_retired', 'cloud_deal_files_retired'))
     OR EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{VERSION}') THEN
    bad := bad || 'objects of {VERSION} left'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK POST-CHECK {VERSION} FAILED: %', bad;
  END IF;
END
$postrb4271m1$;
"""

OUTS = {MIG_PATH: MIG, f'{REL}/apply-{VERSION}.sql': APPLY, f'{REL}/rollback-{VERSION}.sql': ROLLBACK}

# the erase claim body M1 deploys (D3: the controls-3 precondition count is pinned to it)
CLAIM_BODY = NEW['cloud_blob_erase_claim']

# static mutations that need the full text (gen.py static_selftest)
_fk0 = FKS[0]
_fk0_line = f'ALTER TABLE public.{_fk0[0]} ADD CONSTRAINT {_fk0[1]} {_fk0[2]};\n'
_conv_anchor = '-- ============================================================================ conversion'
STATIC_MUTATIONS = [
    ('a cross-table key moved before the conversion (no longer the last DDL)', _fk0_line,
     lambda t: t.replace(_fk0_line, '', 1).replace(_conv_anchor, _fk0_line + _conv_anchor, 1), 'FKL_cross_table_keys_last'),
    ('a DDL statement added between the last key and the post-check',
     '-- ============================================================================ post-check\n',
     'CREATE INDEX IF NOT EXISTS cloud_messages_x_idx ON public.cloud_messages (id);\n-- ============================================================================ post-check\n',
     'FKL_cross_table_keys_last'),
]
