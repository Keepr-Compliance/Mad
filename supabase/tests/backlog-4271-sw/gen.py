"""BACKLOG-4271 PR-B and X3: generates migration 20261220110000 (the message upload writes each message and link once; the
links' sort key column and its upkeep trigger), migration 20261220120000 (the sort key backfill), their rollback, and
the rolled-back hosted-test calls of this folder (written, not sent by this script); and (X3) migration 20261220130000
(sort_at NOT NULL, the per-deal index, the list reader paging from it), its rollback, apply file and hosted-test calls
(harness_x3.py; README-x3.md). The reader's base is the statement 20261203110000 wrote, read from that migration file,
md5-asserted (affe14f625104362c901139075341e9c), patched exact-once; backlog-4271-m2 and 20261203110000 are not changed.

The deal writer's body is read from the migration file that last wrote it and must have the md5 named below, else this
script stops. Each patch is an exact-text edit that stops this script when its old text matches anything other than
exactly once. Never hand-edit a generated file; change this script and run `write`.

  cloud_upsert_messages   20261203100000  59c5fa90b6ddf25d566e210503b4faac   (the deal writer; replaced)
  cloud_upsert_scope_messages 20261209110000  eeb22d43966200e9f1ede4d5cf909f91   (the scope writer; NOT replaced, pinned:
                                                                             its UPDATE of the message times is the
                                                                             other row the trigger serves)

Usage (from the repo root):
  python3 -I supabase/tests/backlog-4271-sw/gen.py write     writes every generated file
  python3 -I supabase/tests/backlog-4271-sw/gen.py check     exits 1 when a written file differs from what write makes
  python3 -I supabase/tests/backlog-4271-sw/gen.py md5       prints the body md5s (old, new, trigger function, mutants)
  python3 -I supabase/tests/backlog-4271-sw/gen.py selftest [--control-green-ok]
          planted bases and patches must stop it; every mutant must differ from the build and from each other; the
          timing call's static check (row locks only, SET LOCAL only, the outer RAISE last) and the sql-helper rule
          (no LANGUAGE sql body names what 20261220100000..20261220130000 add) and the untyped-literal rule (no polymorphic call
          or JSON comparison on an uncast literal) must stop planted faults (with --control-green-ok one case expects the wrong verdict: exit 1)
"""
import hashlib
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4271-sw'
V1 = '20261220110000'
V2 = '20261220120000'
OUT_MIG = f'supabase/migrations/{V1}_backlog_4271_upload_single_write.sql'
OUT_BF = f'supabase/migrations/{V2}_backlog_4271_link_sort_key_backfill.sql'
OUT_RB = f'{REL}/rollback-{V1}.sql'
OUT_RB2 = f'{REL}/rollback-{V2}.sql'
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8', newline='').read()
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()

WRITER_FILE = 'supabase/migrations/20261203100000_backlog_4271_message_layout.sql'
WRITER_MD5 = '59c5fa90b6ddf25d566e210503b4faac'
WRITER_SIG = 'public.cloud_upsert_messages(uuid,uuid,uuid,jsonb)'
SCOPE_FILE = 'supabase/migrations/20261209110000_backlog_4271_message_scope_storage.sql'
SCOPE_MD5 = 'eeb22d43966200e9f1ede4d5cf909f91'
SCOPE_SIG = 'public.cloud_upsert_scope_messages(uuid,uuid,jsonb)'
TRG_FN = '_cloud_message_sort_at_upd'
TRG_SIG = f'public.{TRG_FN}()'
TRG = 'cloud_messages_sort_at_upd'
# guard of the hosted test database (the same marker every 4271 harness requires)
TEST_MARKER = '53a385187695375e2e8695625a20a77a'


def fn_statement(path, name, want, src=None):
    """(the whole CREATE statement through 'END $f$;\\n', the REVOKE and GRANT lines after it, the body); src: text to read
    instead of the file (selftest)"""
    s = rd(path) if src is None else src
    starts = [m.start() for m in re.finditer(r'CREATE OR REPLACE FUNCTION public\.' + re.escape(name) + r'\(', s)]
    assert len(starts) == 1, ('CREATE of', name, 'not exactly once in', path, len(starts))
    a = s.index('AS $f$', starts[0]) + len('AS $f$')
    b = s.index('$f$', a)
    body = s[a:b]
    assert md5(body) == want, ('BASE MD5 MISMATCH: STOP', name, md5(body), want)
    end = s.index(';\n', b) + 2
    tail_end = end
    for _ in range(2):
        nl = s.index('\n', tail_end) + 1
        tail_end = nl
    tail = s[end:tail_end]
    assert tail.startswith('REVOKE ALL ON FUNCTION public.' + name + '('), ('no REVOKE after', name, tail[:80])
    assert 'GRANT EXECUTE ON FUNCTION public.' + name + '(' in tail and tail.rstrip().endswith('TO authenticated;'), ('no GRANT after', name)
    return s[starts[0]:end], tail, body


def patch(text, old, new, what):
    n = text.count(old)
    assert n == 1, ('PATCH MATCHED', n, 'times, not once:', what)
    return text.replace(old, new)


# ============================================================================================ the deal writer's patches
P_VARS = ("        v_msg uuid; v_mtrunc boolean;\n",
          "        v_msg uuid; v_mtrunc boolean; v_rej text[] := '{}'; v_field text[] := '{}'; v_created timestamptz;\n"
          "        v_key timestamptz; v_new boolean;                                                         /*SW:vars*/\n",
          'variables')

P_KEYORDER = ("""  -- the call's messages in key order (owner, install, kind, local_message_id): the missing rows are inserted in that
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
""", """  -- per row, before any write: a refusal reason, or '' (accepted). Same reasons and order as before: an invalid value,
  -- then a review-queue row, then a text without a thread key. A refused row writes nothing.
  FOR r IN SELECT value FROM jsonb_array_elements(p_rows) LOOP
    v_kind := r ->> 'channel_kind';
    v_bad := public._cloud_bad_field(r, ARRAY['sent_at', 'received_at', 'linked_at', 'source_updated_at'],
                                     ARRAY['link_confidence'], ARRAY[]::text[], ARRAY[]::text[]);
    IF v_bad IS NULL AND r ->> 'channel' IS NOT NULL AND (r ->> 'channel') NOT IN ('email', 'sms', 'imessage') THEN v_bad := 'channel'; END IF;
    IF v_bad IS NULL AND coalesce(r ->> 'link_origin', 'link') NOT IN ('link', 'review_queue') THEN v_bad := 'link_origin'; END IF;
    v_rej := v_rej || CASE WHEN v_bad IS NOT NULL THEN 'invalid_value'                                  /*MSG:values*/
                           WHEN coalesce(r ->> 'link_origin', 'link') = 'review_queue' THEN 'review_queue_not_accepted'   /*MSG:noqueue*/
                           WHEN v_kind = 'text' AND r ->> 'thread_key' IS NULL THEN 'thread_key_required'
                           ELSE '' END;
    v_field := v_field || coalesce(v_bad, '');
  END LOOP;
  -- the accepted messages in key order (owner, install, kind, local_message_id): the missing ones are inserted in that
  -- order with their full content at version 1, from the first accepted row of each key in the call; then every
  -- accepted message of the call is locked in that order. The deal is locked first, above.
  INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, channel, direction, subject,
                                     body_text, body_truncated, participants, thread_key, sent_at, received_at, scope_reason, version)
  SELECT v_uid, p_source_install_id, k.kind, k.local_id, k.channel, k.direction, k.subject,
         left(k.body, 1000000), coalesce(char_length(k.body) > 1000000, false), k.participants, k.thread_key,
         k.sent_at, k.received_at, 'none', 1                                                     /*SCOPE:none*/
    FROM (SELECT DISTINCT ON (e.value ->> 'channel_kind', e.value ->> 'local_id')
                 e.value ->> 'channel_kind' AS kind, e.value ->> 'local_id' AS local_id, e.value ->> 'channel' AS channel,
                 e.value ->> 'direction' AS direction, e.value ->> 'subject' AS subject, e.value ->> 'body_text' AS body,
                 CASE WHEN jsonb_typeof(e.value -> 'participants') = 'null' THEN NULL ELSE e.value -> 'participants' END AS participants,
                 e.value ->> 'thread_key' AS thread_key,
                 (e.value ->> 'sent_at')::timestamptz AS sent_at, (e.value ->> 'received_at')::timestamptz AS received_at
            FROM jsonb_array_elements(p_rows) WITH ORDINALITY e(value, n)
           WHERE v_rej[e.n] = ''                                                                  /*MSG:accepted_only*/
           ORDER BY e.value ->> 'channel_kind', e.value ->> 'local_id', e.n) k
   ORDER BY k.kind, k.local_id
  ON CONFLICT (owner_user_id, source_install_id, channel_kind, local_message_id) DO NOTHING;     /*MSG:keyorder_insert*/
  PERFORM 1 FROM public.cloud_messages m
   WHERE m.owner_user_id = v_uid AND m.source_install_id = p_source_install_id
     AND (m.channel_kind, m.local_message_id) IN (SELECT e.value ->> 'channel_kind', e.value ->> 'local_id'
                                                    FROM jsonb_array_elements(p_rows) WITH ORDINALITY e(value, n) WHERE v_rej[e.n] = '')
   ORDER BY m.channel_kind, m.local_message_id
   FOR UPDATE;                                                                                    /*MSG:keyorder_lock*/
""", 'refusals first, then the key-order insert with full content')

P_REFUSE = ("""  FOR r IN SELECT value FROM jsonb_array_elements(p_rows) LOOP
    v_kind := r ->> 'channel_kind';
    v_bad := public._cloud_bad_field(r, ARRAY['sent_at', 'received_at', 'linked_at', 'source_updated_at'],
                                     ARRAY['link_confidence'], ARRAY[]::text[], ARRAY[]::text[]);
    IF v_bad IS NULL AND r ->> 'channel' IS NOT NULL AND (r ->> 'channel') NOT IN ('email', 'sms', 'imessage') THEN v_bad := 'channel'; END IF;
    IF v_bad IS NULL AND coalesce(r ->> 'link_origin', 'link') NOT IN ('link', 'review_queue') THEN v_bad := 'link_origin'; END IF;
    IF v_bad IS NOT NULL THEN                                                                /*MSG:values*/
      out := out || jsonb_build_object('local_id', r ->> 'local_id', 'status', 'rejected', 'reason', 'invalid_value', 'field', v_bad);
      CONTINUE;
    END IF;
    IF coalesce(r ->> 'link_origin', 'link') = 'review_queue' THEN                            /*MSG:noqueue*/
      out := out || jsonb_build_object('local_id', r ->> 'local_id', 'status', 'rejected', 'reason', 'review_queue_not_accepted');
      CONTINUE;
    END IF;
    IF v_kind = 'text' AND r ->> 'thread_key' IS NULL THEN
      out := out || jsonb_build_object('local_id', r ->> 'local_id', 'status', 'rejected', 'reason', 'thread_key_required');
      CONTINUE;
    END IF;
""", """  i := 0;
  FOR r IN SELECT value FROM jsonb_array_elements(p_rows) LOOP
    i := i + 1;
    v_kind := r ->> 'channel_kind';
    IF v_rej[i] = 'invalid_value' THEN                                                       /*MSG:values_answer*/
      out := out || jsonb_build_object('local_id', r ->> 'local_id', 'status', 'rejected', 'reason', 'invalid_value', 'field', v_field[i]);
      CONTINUE;
    END IF;
    IF v_rej[i] <> '' THEN                                                                   /*MSG:refused_answer*/
      out := out || jsonb_build_object('local_id', r ->> 'local_id', 'status', 'rejected', 'reason', v_rej[i]);
      CONTINUE;
    END IF;
""", 'answers of refused rows from the first pass')

P_MSGROW = ("""    INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, thread_key, version)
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
    v_status := public._cloud_row_status(cur.version, cur.removed_at, cur.content_hash, r ->> 'content_hash', (r ->> 'base_version')::bigint);
    IF v_status = 'applied' THEN
""", """    -- a message deleted and committed by another transaction after the key-order insert found it is inserted again here,
    -- with its full content (so the content update below does not write it a second time)
    INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, channel, direction, subject,
                                       body_text, body_truncated, participants, thread_key, sent_at, received_at, scope_reason, version)
    VALUES (v_uid, p_source_install_id, v_kind, r ->> 'local_id', r ->> 'channel', r ->> 'direction', r ->> 'subject', v_body, v_trunc,
            CASE WHEN jsonb_typeof(r -> 'participants') = 'null' THEN NULL ELSE r -> 'participants' END, r ->> 'thread_key',
            (r ->> 'sent_at')::timestamptz, (r ->> 'received_at')::timestamptz, 'none', 1)       /*MSG:vanished*/
    ON CONFLICT (owner_user_id, source_install_id, channel_kind, local_message_id) DO NOTHING;
    SELECT m.id, m.created_at INTO v_msg, v_created FROM public.cloud_messages m
     WHERE m.owner_user_id = v_uid AND m.source_install_id = p_source_install_id
       AND m.channel_kind = v_kind AND m.local_message_id = r ->> 'local_id' FOR UPDATE;      /*MSG:message*/
    -- the link's sort key: the message's time as it stands after this row (the row's times on every applied path; an
    -- unchanged or conflicting row writes no link)
    v_key := coalesce((r ->> 'sent_at')::timestamptz, (r ->> 'received_at')::timestamptz, v_created);   /*SORT:key*/
    v_new := false;
    SELECT * INTO cur FROM public.cloud_message_links
     WHERE cloud_message_id = v_msg AND cloud_deal_id = v_deal FOR UPDATE;                      /*MSG:link*/
    IF cur.id IS NULL THEN                                                                     /*MSG:newlink*/
      -- a new link: one INSERT with every field at version 1. The message lock above serialises the link inserts of a
      -- message, so the conflict arm is a guard only: it falls back to the existing link and the decision below.
      INSERT INTO public.cloud_message_links (owner_user_id, cloud_message_id, cloud_deal_id, local_link_id, link_source,
             link_confidence, match_reason, linked_at, link_origin, link_state, hidden_from_export, source_updated_at,
             content_hash, version, sort_at)
      VALUES (v_uid, v_msg, v_deal, r ->> 'local_link_id', r ->> 'link_source', (r ->> 'link_confidence')::double precision,
              r ->> 'match_reason', (r ->> 'linked_at')::timestamptz, coalesce(r ->> 'link_origin', 'link'), v_state,
              (r ->> 'hidden_from_export')::boolean, (r ->> 'source_updated_at')::timestamptz, r ->> 'content_hash', 1, v_key)
      ON CONFLICT (cloud_message_id, cloud_deal_id) DO NOTHING
      RETURNING * INTO cur;                                                                    /*MSG:newlink_insert*/
      v_new := cur.id IS NOT NULL;
      IF NOT v_new THEN
        SELECT * INTO cur FROM public.cloud_message_links
         WHERE cloud_message_id = v_msg AND cloud_deal_id = v_deal FOR UPDATE;                  /*MSG:link_again*/
      END IF;
    END IF;
    v_status := CASE WHEN v_new THEN 'applied'
                     ELSE public._cloud_row_status(cur.version, cur.removed_at, cur.content_hash, r ->> 'content_hash', (r ->> 'base_version')::bigint) END;
    IF v_status = 'applied' AND NOT v_new THEN
""", 'per-row message insert with content; link inserted once at version 1')

P_LINKUPD = ("""        content_hash = r ->> 'content_hash', version = cur.version + 1, updated_at = now(), removed_at = NULL
       WHERE id = cur.id RETURNING * INTO cur;
""", """        content_hash = r ->> 'content_hash', version = cur.version + 1, updated_at = now(), removed_at = NULL,
        sort_at = v_key                                                                          /*SORT:link_update*/
       WHERE id = cur.id RETURNING * INTO cur;
    END IF;
    IF v_status = 'applied' THEN
""", 'link update carries the sort key; the message content update runs for every applied row')

P_CONTENT = ("""         AND (m.removed_at IS NOT NULL OR m.version = 0
""", """         AND (m.removed_at IS NOT NULL
""", 'the content update no longer forced by version 0')

P_UNUSED = ("""  DELETE FROM public.cloud_messages m
   WHERE m.owner_user_id = v_uid AND m.source_install_id = p_source_install_id AND m.version = 0
     AND (m.channel_kind, m.local_message_id) IN (SELECT e ->> 'channel_kind', e ->> 'local_id' FROM jsonb_array_elements(p_rows) e)
     AND NOT EXISTS (SELECT 1 FROM public.cloud_message_links l WHERE l.cloud_message_id = m.id);       /*MSG:unused*/
""", '', 'no version-0 message is written, so the unused-row delete goes')

WRITER_PATCHES = [P_VARS, P_KEYORDER, P_REFUSE, P_MSGROW, P_LINKUPD, P_CONTENT, P_UNUSED]


def writer(src=None, patches=None):
    """(base statement, REVOKE+GRANT tail, base body, new statement, new body)"""
    stmt, tail, body = fn_statement(WRITER_FILE, 'cloud_upsert_messages', WRITER_MD5, src)
    new_body = body
    for old, new, what in (WRITER_PATCHES if patches is None else patches):
        new_body = patch(new_body, old, new, what)
    new_body = patch(new_body, '/*BODY:4263*/\n', '/*BODY:4271-sw*/\n', 'body tag')
    a = stmt.index('AS $f$') + len('AS $f$')
    b = stmt.index('$f$', a)
    return stmt, tail, body, stmt[:a] + new_body + stmt[b:], new_body


def scope_body():
    return fn_statement(SCOPE_FILE, 'cloud_upsert_scope_messages', SCOPE_MD5)[2]


# ============================================================================================ the trigger
TRG_BODY = """
BEGIN
  -- the message's time changed: each of its links, in every deal, takes the new key. A link already at the new key (the
  -- one the deal writer has just written) is left as it is. The key is derived from the message, not a change of the
  -- link: version, updated_at and every other column stay as they are.
  UPDATE public.cloud_message_links l
     SET sort_at = coalesce(NEW.sent_at, NEW.received_at, NEW.created_at)                       /*SORT:propagate*/
   WHERE l.cloud_message_id = NEW.id
     AND l.sort_at IS DISTINCT FROM coalesce(NEW.sent_at, NEW.received_at, NEW.created_at);     /*SORT:only_changed*/
  RETURN NULL;
END """
TRG_FN_STMT = (f"CREATE OR REPLACE FUNCTION public.{TRG_FN}() RETURNS trigger\n"
               f"LANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path = '' AS $f${TRG_BODY}$f$;\n"
               f"REVOKE ALL ON FUNCTION public.{TRG_FN}() FROM PUBLIC, anon, authenticated, service_role;\n")
TRG_WHEN = 'coalesce(OLD.sent_at, OLD.received_at, OLD.created_at) IS DISTINCT FROM coalesce(NEW.sent_at, NEW.received_at, NEW.created_at)'
TRG_STMT = (f"CREATE TRIGGER {TRG} AFTER UPDATE OF sent_at, received_at ON public.cloud_messages FOR EACH ROW\n"
            f"  WHEN ({TRG_WHEN})\n"
            f"  EXECUTE FUNCTION public.{TRG_FN}();\n")
COLUMN_STMT = "ALTER TABLE public.cloud_message_links ADD COLUMN sort_at timestamptz NULL;\n"


def q(s):
    return "'" + s.replace("'", "''") + "'"


def migration():
    stmt, tail, body, new_stmt, new_body = writer()
    return f"""-- ============================================================================
-- Migration {V1}: message upload writes each message and link once; link sort key (BACKLOG-4271 PR-B)
-- Generated by {REL}/gen.py; do not hand-edit.
--
-- Replaced: cloud_upsert_messages(uuid, uuid, uuid, jsonb) (same signature, language, volatility, security,
--   search_path, owner and grants; body patched from 20261203100000):
--   - refusals (invalid value, review-queue row, text without a thread key) are decided for every row before any write;
--     a refused row writes nothing; the answers are unchanged;
--   - a new message is inserted once, with its full content, at version 1 (before: a version-0 row, then an UPDATE);
--   - a new link is inserted once, with every field, at version 1 (before: a version-0 row, then an UPDATE);
--   - an existing link is decided as before (_cloud_row_status), and updated only when applied;
--   - the message content UPDATE runs only when the content differs or the message was removed (before: also forced
--     for every version-0 message);
--   - every link the writer inserts or updates carries sort_at, the message's time after this row:
--     coalesce(sent_at, received_at, created_at);
--   - the delete of unused version-0 messages is gone (no version-0 message is written).
-- New column: cloud_message_links.sort_at timestamptz NULL (no default: metadata only). Rows written before this
--   migration keep NULL until {V2} fills them.
-- New function {TRG_FN}() (SECURITY INVOKER, search_path ''; EXECUTE revoked from PUBLIC, anon, authenticated and
--   service_role, granted to nobody) and trigger {TRG}: AFTER UPDATE OF sent_at, received_at ON
--   cloud_messages, per row, only when the message's coalesce(sent_at, received_at, created_at) changed. It sets that
--   message's links' sort_at in every deal, skipping links already at the new value, and changes nothing else on them
--   (no version, no updated_at). It serves the two writers that change a message's times: the deal writer (above) and
--   the scope writer of 20261209110000 (not changed here; its body is pinned by the pre-check).
-- Not changed: the scope writer (no shipped caller; it keeps its skeleton insert and update).
-- Lock order: cloud_messages (CREATE TRIGGER: SHARE ROW EXCLUSIVE), then cloud_message_links (ADD COLUMN: ACCESS
--   EXCLUSIVE, metadata only), then the writer's pg_proc row; the same order the writers lock rows in (messages, then
--   links). Held until commit. lock_timeout 3s first: a running upload makes this migration fail whole, not wait.
-- Pre-check: {V1} not in the ledger; the deal writer and the scope writer at the bodies named below, SECURITY DEFINER;
--   _cloud_row_status and _cloud_bad_field present; sort_at, the trigger and its function absent.
-- Post-check: the writer's new body, with proconfig, owner and grants as before (EXECUTE: authenticated only); the
--   trigger function's body, owner postgres, SECURITY INVOKER, search_path '', no EXECUTE for PUBLIC, anon,
--   authenticated or service_role; the trigger enabled, on cloud_messages, AFTER UPDATE OF sent_at, received_at, per
--   row, with its WHEN, calling that function; sort_at timestamptz, nullable, no default.
-- Rollback: {REL}/rollback-{V1}.sql (undoes {V2} and this file).
-- ============================================================================

SET LOCAL lock_timeout = '3s';

DO $pre4271sw$
DECLARE bad text[] := '{{}}'; v text; meta jsonb;
BEGIN
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V1}') THEN
    bad := bad || 'ledger {V1} already present'::text;
  END IF;
  FOR v IN SELECT x.fn FROM (VALUES
      ({q(WRITER_SIG)}, {q(WRITER_MD5)}),
      ({q(SCOPE_SIG)}, {q(SCOPE_MD5)})) x(fn, want)
    WHERE (SELECT md5(p.prosrc) || ':' || p.prosecdef::text FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(x.fn))
          IS DISTINCT FROM x.want || ':true' LOOP
    bad := bad || (v || ' is not at the expected body, or is not SECURITY DEFINER');
  END LOOP;
  FOR v IN SELECT x.k FROM (VALUES ('public._cloud_row_status(bigint,timestamp with time zone,text,text,bigint)'),
                                   ('public._cloud_bad_field(jsonb,text[],text[],text[],text[])')) x(k)
    WHERE pg_catalog.to_regprocedure(x.k) IS NULL LOOP
    bad := bad || (v || ' missing');
  END LOOP;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass('public.cloud_message_links')
              AND a.attname = 'sort_at' AND NOT a.attisdropped) THEN
    bad := bad || 'cloud_message_links.sort_at already present'::text;
  END IF;
  IF pg_catalog.to_regprocedure({q(TRG_SIG)}) IS NOT NULL
     OR EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgname = {q(TRG)}) THEN
    bad := bad || 'the sort key trigger or its function already present'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'MIGRATION {V1} REFUSED, nothing changed: %', bad;
  END IF;
  SELECT jsonb_build_object('proconfig', to_jsonb(p.proconfig), 'proowner', p.proowner::regrole::text,
           'proacl', to_jsonb(p.proacl::text[]), 'provolatile', p.provolatile)
    INTO meta FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({q(WRITER_SIG)});
  PERFORM set_config('keepr.m{V1}_pre', meta::text, true);
END
$pre4271sw$;

-- ============================================================================ the sort key's upkeep after a message's time changes
{TRG_FN_STMT}{TRG_STMT}
-- ============================================================================ the sort key column
{COLUMN_STMT}
-- ============================================================================ cloud_upsert_messages (replaced)
{new_stmt}{tail}
-- ============================================================================ post-check
DO $post4271sw$
DECLARE pre jsonb := nullif(current_setting('keepr.m{V1}_pre', true), '')::jsonb; bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
    ('pre_read', pre IS NOT NULL),
    ('writer body, settings, owner, grants', (SELECT count(*) FROM pg_catalog.pg_proc p
      WHERE p.oid = pg_catalog.to_regprocedure({q(WRITER_SIG)}) AND md5(p.prosrc) = {q(md5(new_body))} AND p.prosecdef
        AND jsonb_build_object('proconfig', to_jsonb(p.proconfig), 'proowner', p.proowner::regrole::text,
              'proacl', to_jsonb(p.proacl::text[]), 'provolatile', p.provolatile) = pre
        AND has_function_privilege('authenticated', p.oid, 'EXECUTE') AND NOT has_function_privilege('anon', p.oid, 'EXECUTE')
        AND NOT has_function_privilege('service_role', p.oid, 'EXECUTE') AND NOT has_function_privilege('public', p.oid, 'EXECUTE')) = 1),
    ('trigger function body, owner, mode, grants', (SELECT count(*) FROM pg_catalog.pg_proc p
      WHERE p.oid = pg_catalog.to_regprocedure({q(TRG_SIG)}) AND md5(p.prosrc) = {q(md5(TRG_BODY))} AND NOT p.prosecdef
        AND pg_catalog.pg_get_userbyid(p.proowner) = 'postgres' AND p.proconfig = ARRAY['search_path=""']
        AND NOT has_function_privilege('anon', p.oid, 'EXECUTE') AND NOT has_function_privilege('authenticated', p.oid, 'EXECUTE')
        AND NOT has_function_privilege('service_role', p.oid, 'EXECUTE') AND NOT has_function_privilege('public', p.oid, 'EXECUTE')) = 1),
    ('trigger: table, timing, events, columns, WHEN, function, enabled', (SELECT count(*) FROM pg_catalog.pg_trigger t
      WHERE t.tgname = {q(TRG)} AND t.tgrelid = pg_catalog.to_regclass('public.cloud_messages') AND NOT t.tgisinternal
        AND t.tgenabled = 'O' AND t.tgtype = 17 AND t.tgqual IS NOT NULL
        AND t.tgfoid = pg_catalog.to_regprocedure({q(TRG_SIG)})
        AND (SELECT array_agg(a.attname::text ORDER BY a.attname) FROM pg_catalog.pg_attribute a
              WHERE a.attrelid = t.tgrelid AND a.attnum = ANY (t.tgattr)) = ARRAY['received_at', 'sent_at']) = 1),
    ('sort_at column', (SELECT count(*) FROM pg_catalog.pg_attribute a
      WHERE a.attrelid = pg_catalog.to_regclass('public.cloud_message_links') AND a.attname = 'sort_at' AND NOT a.attisdropped
        AND pg_catalog.format_type(a.atttypid, a.atttypmod) = 'timestamp with time zone' AND NOT a.attnotnull AND NOT a.atthasdef) = 1)
  ) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK {V1} FAILED: % (pre %)', bad, pre;
  END IF;
END
$post4271sw$;
"""


def backfill():
    return f"""-- ============================================================================
-- Migration {V2}: fill cloud_message_links.sort_at on rows written before {V1} (BACKLOG-4271 PR-B)
-- Generated by {REL}/gen.py; do not hand-edit.
--
-- One UPDATE of the links whose sort_at is NULL, to their message's coalesce(sent_at, received_at, created_at). Rows that
--   already have a key are not touched, so a second run changes nothing. No other column changes (no version, no
--   updated_at).
-- Pre-check: {V1} is applied (the column, the trigger and the writer that sets the key on every new or updated link);
--   {V2} not in the ledger. Counts the NULL rows first.
-- Post-check: no link with sort_at NULL; no link whose sort_at differs from its message's key. The counts are in the
--   NOTICE (dropped by some senders on success: read them back with the card's SELECT afterwards).
-- Locks: row locks on the links it updates, until commit; reads are not blocked. Uploads started meanwhile wait on those
--   rows (lock_timeout 3s first, so this file fails whole rather than queue behind a running upload). Run it when no
--   upload is active.
-- Concurrency: the writer of {V1} sets the key on every link it inserts or updates, and the trigger keeps every link of
--   a message whose time changes; a concurrent upload makes it fail closed: an upload that fills a NULL key between the
--   count and the UPDATE makes the counts disagree and it raises; one touching two or more old links can deadlock with
--   it. Either way it rolls back whole. Run it only while no upload runs.
-- Rollback: {REL}/rollback-{V1}.sql (nothing in this file needs undoing but its ledger row).
-- ============================================================================

SET LOCAL lock_timeout = '3s';

DO $backfill4271sk$
DECLARE n_null_before bigint; n_rows bigint; n_updated bigint; n_null_after bigint; n_mismatch bigint; bad text[] := '{{}}';
BEGIN
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V2}') THEN
    bad := bad || 'ledger {V2} already present'::text;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass('public.cloud_message_links')
                  AND a.attname = 'sort_at' AND NOT a.attisdropped)
     OR NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgname = {q(TRG)} AND t.tgenabled = 'O'
                     AND t.tgrelid = pg_catalog.to_regclass('public.cloud_messages'))
     OR (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({q(WRITER_SIG)}))
        IS DISTINCT FROM {q(md5(writer()[4]))} THEN
    bad := bad || '{V1} is not applied (column, trigger or writer body)'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'MIGRATION {V2} REFUSED, nothing changed: %', bad;
  END IF;
  SELECT count(*), count(*) FILTER (WHERE l.sort_at IS NULL) INTO n_rows, n_null_before FROM public.cloud_message_links l;
  UPDATE public.cloud_message_links l SET sort_at = coalesce(m.sent_at, m.received_at, m.created_at)
    FROM public.cloud_messages m
   WHERE m.id = l.cloud_message_id AND l.sort_at IS NULL;                                       /*BACKFILL:null_only*/
  GET DIAGNOSTICS n_updated = ROW_COUNT;
  SELECT count(*) FILTER (WHERE l.sort_at IS NULL),
         count(*) FILTER (WHERE l.sort_at IS DISTINCT FROM coalesce(m.sent_at, m.received_at, m.created_at))
    INTO n_null_after, n_mismatch
    FROM public.cloud_message_links l JOIN public.cloud_messages m ON m.id = l.cloud_message_id;
  RAISE NOTICE 'BACKFILL {V2}: links %, NULL before %, updated %, NULL after %, mismatched %',
    n_rows, n_null_before, n_updated, n_null_after, n_mismatch;
  IF n_null_after <> 0 OR n_mismatch <> 0 OR n_updated <> n_null_before THEN
    RAISE EXCEPTION 'POST-CHECK {V2} FAILED: links %, NULL before %, updated %, NULL after %, mismatched %',
      n_rows, n_null_before, n_updated, n_null_after, n_mismatch;
  END IF;
END
$backfill4271sk$;
"""


def rollback():
    stmt, tail, body, new_stmt, new_body = writer()
    return f"""-- rollback-{V1}.sql (BACKLOG-4271 PR-B). Generated by {REL}/gen.py; do not hand-edit.
-- Undoes {OUT_BF.split('/')[-1]} and {OUT_MIG.split('/')[-1]}: puts back the body of
-- cloud_upsert_messages that 20261203100000 wrote (with its REVOKE and GRANT), drops the trigger {TRG}, its
-- function and the column cloud_message_links.sort_at (a value derived from the messages: no source data is lost), and
-- removes the ledger rows {V2} and {V1}.
-- Messages and links written by the new writer stay as they are: they are the same rows the old writer would have left
-- (no version-0 row exists, so the restored writer's unused-row delete finds nothing).
-- Pre-check (else nothing changes): the writer and the trigger function have the bodies {V1} wrote; no version above
--   {V2} is in the ledger (a later migration may use the column; run its rollback first).
-- Post-check: the writer back at {WRITER_MD5}, SECURITY DEFINER, EXECUTE for authenticated only; the trigger,
--   its function and the column absent; no ledger row {V1} or {V2}.
-- Locks: cloud_messages (DROP TRIGGER), then cloud_message_links (DROP COLUMN: ACCESS EXCLUSIVE), then the writer's
--   pg_proc row, until commit. One transaction. lock_timeout 3s first.
SET LOCAL lock_timeout = '3s';

DO $pre4271swrb$
DECLARE bad text[] := '{{}}'; v text;
BEGIN
  FOR v IN SELECT x.fn FROM (VALUES
      ({q(WRITER_SIG)}, {q(md5(new_body))}),
      ({q(TRG_SIG)}, {q(md5(TRG_BODY))})) x(fn, want)
    WHERE (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(x.fn)) IS DISTINCT FROM x.want LOOP
    bad := bad || (v || ' not at the {V1} body');
  END LOOP;
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '{V2}') THEN
    bad := bad || ('later version in the ledger: ' || (SELECT min(m.version) FROM supabase_migrations.schema_migrations m WHERE m.version > '{V2}'));
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V1} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4271swrb$;

DROP TRIGGER {TRG} ON public.cloud_messages;
DROP FUNCTION public.{TRG_FN}();
ALTER TABLE public.cloud_message_links DROP COLUMN sort_at;

-- cloud_upsert_messages: the body 20261203100000 wrote
{stmt}{tail}
DELETE FROM supabase_migrations.schema_migrations WHERE version IN ('{V1}', '{V2}');

DO $post4271swrb$
DECLARE bad text[] := '{{}}';
BEGIN
  IF (SELECT md5(p.prosrc) || ':' || p.prosecdef::text || ':' || has_function_privilege('authenticated', p.oid, 'EXECUTE')::text
             || ':' || has_function_privilege('anon', p.oid, 'EXECUTE')::text || ':' || has_function_privilege('service_role', p.oid, 'EXECUTE')::text
             || ':' || has_function_privilege('public', p.oid, 'EXECUTE')::text
        FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({q(WRITER_SIG)}))
     IS DISTINCT FROM '{WRITER_MD5}:true:true:false:false:false' THEN
    bad := bad || 'writer not back at its 20261203100000 body and grants'::text;
  END IF;
  IF pg_catalog.to_regprocedure({q(TRG_SIG)}) IS NOT NULL OR EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgname = {q(TRG)}) THEN
    bad := bad || 'trigger or its function still present'::text;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass('public.cloud_message_links')
              AND a.attname = 'sort_at' AND NOT a.attisdropped) THEN
    bad := bad || 'sort_at still present'::text;
  END IF;
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version IN ('{V1}', '{V2}')) THEN
    bad := bad || 'ledger row still present'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V1} POST-CHECK FAILED: %', bad;
  END IF;
END
$post4271swrb$;
"""


def rollback_backfill():
    return f"""-- rollback-{V2}.sql (BACKLOG-4271 PR-B). Generated by {REL}/gen.py; do not hand-edit.
-- Undoes {OUT_BF.split('/')[-1]}: removes its ledger row. The keys it filled stay: they are derived from the messages
-- and the writer of {V1} keeps them; rollback-{V1}.sql drops the column with them. Run this before rollback-{V1}.sql
-- (which also removes this ledger row, so running only that one is enough).
-- Pre-check (else nothing changes): no version above {V2} in the ledger. One transaction. lock_timeout 3s first.
SET LOCAL lock_timeout = '3s';

DO $pre4271skrb$
BEGIN
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '{V2}') THEN
    RAISE EXCEPTION 'ROLLBACK {V2} REFUSED, nothing changed: later version in the ledger: %',
      (SELECT min(m.version) FROM supabase_migrations.schema_migrations m WHERE m.version > '{V2}');
  END IF;
END
$pre4271skrb$;

DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V2}';
"""


# ============================================================================================ X3 (20261220130000)
# The sort key made NOT NULL, the per-deal index on live links, and the list reader paging from it. The reader's base is
# the statement 20261203110000 wrote (generated by backlog-4271-m2/gen.py from its lib/reader-list.sql), read from that
# migration file and md5-asserted; the new body is that body with exact-once patches. 20261203110000 and m2 are not
# changed.
V3 = '20261220130000'
OUT_X3 = f'supabase/migrations/{V3}_backlog_4271_link_sort_key_index_reader.sql'
OUT_RB3 = f'{REL}/rollback-{V3}.sql'
READER_FILE = 'supabase/migrations/20261203110000_backlog_4271_message_readers.sql'
READER = '_mcp_r_list_deal_messages'
READER_MD5 = 'affe14f625104362c901139075341e9c'
READER_SIG = 'public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamp with time zone,uuid)'
WRITER_NEW_MD5 = '9112f6b4865360cc19fd6c2f988839fc'   # the deal writer 20261220110000 wrote (asserted against writer() below)
IDX = 'cloud_message_links_deal_sort_idx'
IDX_STMT = (f'CREATE INDEX {IDX} ON public.cloud_message_links (cloud_deal_id, sort_at DESC, cloud_message_id DESC) '
            'WHERE removed_at IS NULL;\n')
# pg_get_indexdef with search_path '' (PREDICTED; measured at the sitting's structure stage)
IDX_DEF = (f'CREATE INDEX {IDX} ON public.cloud_message_links USING btree (cloud_deal_id, sort_at DESC, cloud_message_id DESC) '
           'WHERE (removed_at IS NULL)')
# indoption per key column: 0 = ASC NULLS LAST; 3 = DESC (1) NULLS FIRST (2)
IDX_SHAPE = 'cloud_deal_id:0,sort_at:3,cloud_message_id:3'
NOTNULL_STMT = 'ALTER TABLE public.cloud_message_links ALTER COLUMN sort_at SET NOT NULL;\n'
KEY_SQL = 'coalesce(m.sent_at, m.received_at, m.created_at)'

P_RK = ('             l.link_state, l.hidden_from_export, coalesce(x.sent_at, x.received_at, x.created_at) AS k\n',
        '             l.link_state, l.hidden_from_export, l.sort_at AS k\n', 'the page key is the link sort key')
P_RCUR = ('         AND (p_after_id IS NULL OR (coalesce(x.sent_at, x.received_at, x.created_at), x.id) < (p_after_key, p_after_id)) /*KEY:after*/\n',
          '         AND (p_after_id IS NULL OR (l.sort_at, l.cloud_message_id) < (p_after_key, p_after_id)) /*KEY:after*/\n',
          'the cursor on the index columns')
P_RORD = ('       ORDER BY coalesce(x.sent_at, x.received_at, x.created_at) DESC, x.id DESC /*ORDER:lm*/\n',
          '       ORDER BY l.sort_at DESC, l.cloud_message_id DESC /*ORDER:lm*/\n', 'the order of the index')
P_RTAG = ('/*BODY:4271-M2*/\n', '/*BODY:4271-x3*/\n', 'body tag')
READER_PATCHES = [P_RK, P_RCUR, P_RORD, P_RTAG]


def reader_statement(src=None):
    """(the CREATE statement through '$fn$;\\n', its REVOKE + GRANT lines, the body) of the list reader in 20261203110000"""
    s = rd(READER_FILE) if src is None else src
    starts = [m.start() for m in re.finditer(r'CREATE OR REPLACE FUNCTION public\.' + READER + r'\(', s)]
    assert len(starts) == 1, ('CREATE of', READER, 'not exactly once in', READER_FILE, len(starts))
    a = s.index('AS $fn$', starts[0]) + len('AS $fn$')
    b = s.index('$fn$', a)
    body = s[a:b]
    assert md5(body) == READER_MD5, ('BASE MD5 MISMATCH: STOP', READER, md5(body), READER_MD5)
    end = s.index(';\n', b) + 2
    sig = 'public._mcp_r_list_deal_messages(uuid, text, boolean, integer, timestamptz, uuid)'
    tail = (f'REVOKE ALL ON FUNCTION {sig} FROM PUBLIC, anon, authenticated, service_role;\n'
            f'GRANT EXECUTE ON FUNCTION {sig} TO postgres;\n')
    assert s[end:end + len(tail)] == tail, ('the REVOKE and GRANT after the reader are not the expected two lines', s[end:end + 200])
    return s[starts[0]:end], tail, body


def reader(src=None, patches=None):
    """(base statement, REVOKE+GRANT tail, base body, new statement, new body)"""
    stmt, tail, body = reader_statement(src)
    new_body = body
    for old, new, what in (READER_PATCHES if patches is None else patches):
        new_body = patch(new_body, old, new, what)
    return stmt, tail, body, _swap_body(stmt, body, new_body), new_body


def as_reader_owner(text):
    """a reader statement run as its owner mcp_reader (the 20261203110000 pattern; roles.py checks the role)"""
    return f'GRANT CREATE ON SCHEMA public TO mcp_reader;\nSET ROLE mcp_reader;\n\n{text}\nRESET ROLE;\nREVOKE CREATE ON SCHEMA public FROM mcp_reader;\n'


READER_META = """jsonb_build_object('proconfig', to_jsonb(p.proconfig), 'proowner', p.proowner::regrole::text,
           'proacl', to_jsonb(p.proacl::text[]), 'provolatile', p.provolatile::text, 'prosecdef', p.prosecdef)"""


def x3_precheck(null_clause=True, mismatch_clause=True):
    """the pre-check DO block of V3 (the arguments drop one refusal: mutants of the pre-check control only)"""
    nul = f"""  SELECT count(*) INTO n FROM public.cloud_message_links l WHERE l.sort_at IS NULL;
  IF n <> 0 THEN
    bad := bad || (n || ' links with sort_at NULL');
  END IF;
""" if null_clause else ''
    mis = f"""  SELECT count(*) INTO n FROM public.cloud_message_links l JOIN public.cloud_messages m ON m.id = l.cloud_message_id
   WHERE l.sort_at <> {KEY_SQL};
  IF n <> 0 THEN
    bad := bad || (n || ' links whose sort_at differs from their message''s key');
  END IF;
""" if mismatch_clause else ''
    return f"""DO $pre4271x3$
DECLARE bad text[] := '{{}}'; n bigint; meta jsonb;
BEGIN
  IF (SELECT count(*) FROM supabase_migrations.schema_migrations m WHERE m.version IN ('{V1}', '{V2}')) <> 2 THEN
    bad := bad || '{V1} or {V2} not in the ledger'::text;
  END IF;
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V3}') THEN
    bad := bad || 'ledger {V3} already present'::text;
  END IF;
  IF (SELECT md5(p.prosrc) || ':' || p.prosecdef::text FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({q(WRITER_SIG)}))
     IS DISTINCT FROM '{WRITER_NEW_MD5}:true' THEN
    bad := bad || 'the deal writer is not at the {V1} body'::text;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgname = {q(TRG)} AND t.tgenabled = 'O'
                  AND t.tgrelid = pg_catalog.to_regclass('public.cloud_messages')) THEN
    bad := bad || 'the sort key trigger is absent or not enabled'::text;
  END IF;
  IF (SELECT count(*) FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass('public.cloud_message_links')
       AND a.attname = 'sort_at' AND NOT a.attisdropped AND NOT a.attnotnull) <> 1 THEN
    bad := bad || 'cloud_message_links.sort_at absent or already NOT NULL'::text;
  END IF;
{nul}{mis}  IF (SELECT md5(p.prosrc) || ':' || p.prosecdef::text || ':' || p.provolatile::text || ':' || pg_catalog.pg_get_userbyid(p.proowner)::text
        FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({q(READER_SIG)}))
     IS DISTINCT FROM '{READER_MD5}:true:s:mcp_reader' THEN
    bad := bad || 'the list reader is not at the 20261203110000 body, owner mcp_reader, STABLE, SECURITY DEFINER'::text;
  END IF;
  IF pg_catalog.to_regclass('public.{IDX}') IS NOT NULL THEN
    bad := bad || 'index {IDX} already present'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'MIGRATION {V3} REFUSED, nothing changed: %', bad;
  END IF;
  SELECT {READER_META}
    INTO meta FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({q(READER_SIG)});
  PERFORM set_config('keepr.m{V3}_pre', meta::text, true);
END
$pre4271x3$;
"""


# post-check row labels (the harness keys mutant verdicts on the failure texts these produce)
POST_NOTNULL = 'sort_at NOT NULL'
POST_RECOUNT = 'every link at its message key, counted under the lock'


def x3_recount_row():
    return (f"""    ({q(POST_RECOUNT)}, (SELECT count(*) FROM public.cloud_message_links l
      JOIN public.cloud_messages m ON m.id = l.cloud_message_id
      WHERE l.sort_at IS NULL OR l.sort_at <> {KEY_SQL}) = 0),
""")


def x3_postcheck(new_body, recount=True):
    return f"""DO $post4271x3$
DECLARE pre jsonb := nullif(current_setting('keepr.m{V3}_pre', true), '')::jsonb; bad text[];
        sp text := current_setting('search_path'); idxdef text;
BEGIN
  PERFORM set_config('search_path', '', true);   -- pg_get_indexdef qualifies every name
  idxdef := pg_catalog.pg_get_indexdef(pg_catalog.to_regclass('public.{IDX}'));
  PERFORM set_config('search_path', sp, true);
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
    ('pre_read', pre IS NOT NULL),
    ('reader body, settings, owner, grants', (SELECT count(*) FROM pg_catalog.pg_proc p
      WHERE p.oid = pg_catalog.to_regprocedure({q(READER_SIG)}) AND md5(p.prosrc) = {q(md5(new_body))}
        AND {READER_META} = pre
        AND NOT has_function_privilege('anon', p.oid, 'EXECUTE') AND NOT has_function_privilege('authenticated', p.oid, 'EXECUTE')
        AND NOT has_function_privilege('service_role', p.oid, 'EXECUTE') AND NOT has_function_privilege('public', p.oid, 'EXECUTE')) = 1),
    ('reader passes _mcp_reader_ok', public._mcp_reader_ok({q(READER_SIG)}::regprocedure)),
    ({q(POST_NOTNULL)}, (SELECT count(*) FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass('public.cloud_message_links')
      AND a.attname = 'sort_at' AND NOT a.attisdropped AND a.attnotnull) = 1),
{x3_recount_row() if recount else ''}    ('index definition', idxdef = {q(IDX_DEF)}),
    ('index columns, directions, predicate, valid, ready', (SELECT count(*) FROM pg_catalog.pg_index x
      WHERE x.indexrelid = pg_catalog.to_regclass('public.{IDX}') AND x.indrelid = pg_catalog.to_regclass('public.cloud_message_links')
        AND x.indisvalid AND x.indisready AND NOT x.indisunique
        AND pg_catalog.pg_get_expr(x.indpred, x.indrelid) = '(removed_at IS NULL)'
        AND (SELECT string_agg(a.attname::text || ':' || o.opt::text, ',' ORDER BY u.ord)
               FROM unnest(x.indkey::int2[]) WITH ORDINALITY u(n, ord)
               JOIN unnest(x.indoption::int2[]) WITH ORDINALITY o(opt, ord2) ON o.ord2 = u.ord
               JOIN pg_catalog.pg_attribute a ON a.attrelid = x.indrelid AND a.attnum = u.n) = {q(IDX_SHAPE)}) = 1)
  ) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK {V3} FAILED: % (index %)', bad, idxdef;
  END IF;
END
$post4271x3$;
"""


def x3_migration(pre=None, notnull=NOTNULL_STMT, idx=IDX_STMT, reader_stmt=None, recount=True):
    """the V3 migration (the arguments replace one part: mutants of the harness only)"""
    stmt, tail, body, new_stmt, new_body = reader()
    assert md5(writer()[4]) == WRITER_NEW_MD5, ('the deal writer 20261220110000 wrote is not', WRITER_NEW_MD5)
    return f"""-- ============================================================================
-- Migration {V3}: link sort key NOT NULL, per-deal index, list reader paging from it (BACKLOG-4271 X3)
-- Generated by {REL}/gen.py; do not hand-edit.
--
-- cloud_message_links.sort_at: SET NOT NULL (every link has a key after {V2}; the writer of {V1} sets it on every link
--   it writes, the trigger keeps it on a message time change).
-- New index {IDX}: (cloud_deal_id, sort_at DESC, cloud_message_id DESC) on live links (removed_at IS NULL).
-- Replaced: {READER}(uuid, text, boolean, integer, timestamptz, uuid), as its owner mcp_reader (same signature,
--   language, volatility, security, search_path, owner and grants). Body: the 20261203110000 body ({READER_MD5}) with
--   three changes in its row query: the page key is l.sort_at (was the message's coalesce(sent_at, received_at,
--   created_at)), the order is l.sort_at DESC, l.cloud_message_id DESC (was the message key, x.id), and the cursor
--   compares (l.sort_at, l.cloud_message_id) (was (message key, x.id)). x.id = l.cloud_message_id by the join and
--   sort_at equals the message key on every link (pre-check), so rows, order and cursor text are unchanged.
-- Lock order: cloud_message_links (SET NOT NULL: ACCESS EXCLUSIVE and a scan; CREATE INDEX), then the reader's pg_proc
--   row, until commit. Reads and uploads of message links wait for this transaction. lock_timeout 3s first: a running
--   upload or read makes this migration fail whole, not wait.
-- Pre-check: {V1} and {V2} in the ledger, {V3} not; the deal writer at the {V1} body; the trigger
--   enabled; sort_at present and nullable; no link with sort_at NULL; no link whose sort_at differs from its message's
--   key; the reader at {READER_MD5}, owner mcp_reader, STABLE, SECURITY DEFINER; the index absent.
-- Post-check: the reader's new body with the same settings, owner and grants (no EXECUTE for PUBLIC, anon,
--   authenticated, service_role) and _mcp_reader_ok true; sort_at NOT NULL; the index definition exactly, its column
--   directions, predicate, valid and ready; every link at its message key, counted again under the lock.
-- After commit, as its own statement (not in this transaction: it would lengthen the ACCESS EXCLUSIVE window):
--   ANALYZE public.cloud_message_links;
-- Rollback: {REL}/rollback-{V3}.sql (the reader back at {READER_MD5}, the index dropped, NOT NULL dropped; the column
--   and the trigger stay: rollback-{V1}.sql removes them).
-- ============================================================================

SET LOCAL lock_timeout = '3s';

{x3_precheck() if pre is None else pre}
-- ============================================================================ the sort key NOT NULL and its index
{notnull}{idx}
-- ============================================================================ {READER} (replaced, as its owner)
{as_reader_owner((new_stmt if reader_stmt is None else reader_stmt) + tail)}
-- ============================================================================ post-check
{x3_postcheck(new_body, recount)}"""


def x3_rollback():
    stmt, tail, body, new_stmt, new_body = reader()
    return f"""-- rollback-{V3}.sql (BACKLOG-4271 X3). Generated by {REL}/gen.py; do not hand-edit.
-- Undoes {OUT_X3.split('/')[-1]}: puts back the list reader 20261203110000 wrote ({READER_MD5}, as its owner
-- mcp_reader, with its REVOKE and GRANT), drops the index {IDX} and the NOT NULL of cloud_message_links.sort_at, and
-- removes the ledger row {V3}. The column and the trigger stay ({V1}); rollback-{V1}.sql removes them, and refuses while
-- any version above {V2} is in the ledger, so this file runs first.
-- Pre-check (else nothing changes): no version above {V3} in the ledger; the reader at the {V3} body; the index present.
-- Post-check: the reader back at {READER_MD5}, owner mcp_reader, _mcp_reader_ok true, no EXECUTE for PUBLIC, anon,
--   authenticated or service_role; the index absent; sort_at nullable; no ledger row {V3}.
-- Locks: cloud_message_links (DROP INDEX, DROP NOT NULL: ACCESS EXCLUSIVE), then the reader's pg_proc row, until
--   commit. One transaction. lock_timeout 3s first.
SET LOCAL lock_timeout = '3s';

DO $pre4271x3rb$
DECLARE bad text[] := '{{}}';
BEGIN
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '{V3}') THEN
    bad := bad || ('later version in the ledger: ' || (SELECT min(m.version) FROM supabase_migrations.schema_migrations m WHERE m.version > '{V3}'));
  END IF;
  IF (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({q(READER_SIG)})) IS DISTINCT FROM {q(md5(new_body))} THEN
    bad := bad || 'the list reader is not at the {V3} body'::text;
  END IF;
  IF pg_catalog.to_regclass('public.{IDX}') IS NULL THEN
    bad := bad || 'index {IDX} absent'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V3} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4271x3rb$;

DROP INDEX public.{IDX};
ALTER TABLE public.cloud_message_links ALTER COLUMN sort_at DROP NOT NULL;

-- {READER}: the body 20261203110000 wrote
{as_reader_owner(stmt + tail)}
DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V3}';

DO $post4271x3rb$
DECLARE bad text[] := '{{}}';
BEGIN
  IF (SELECT md5(p.prosrc) || ':' || pg_catalog.pg_get_userbyid(p.proowner)::text || ':' || has_function_privilege('anon', p.oid, 'EXECUTE')::text
             || ':' || has_function_privilege('authenticated', p.oid, 'EXECUTE')::text || ':' || has_function_privilege('service_role', p.oid, 'EXECUTE')::text
             || ':' || has_function_privilege('public', p.oid, 'EXECUTE')::text
        FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({q(READER_SIG)}))
     IS DISTINCT FROM '{READER_MD5}:mcp_reader:false:false:false:false'
     OR public._mcp_reader_ok({q(READER_SIG)}::regprocedure) IS NOT TRUE THEN
    bad := bad || 'reader not back at its 20261203110000 body, owner and grants'::text;
  END IF;
  IF pg_catalog.to_regclass('public.{IDX}') IS NOT NULL THEN
    bad := bad || 'index still present'::text;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass('public.cloud_message_links')
              AND a.attname = 'sort_at' AND NOT a.attisdropped AND a.attnotnull) THEN
    bad := bad || 'sort_at still NOT NULL'::text;
  END IF;
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V3}') THEN
    bad := bad || 'ledger row still present'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V3} POST-CHECK FAILED: %', bad;
  END IF;
END
$post4271x3rb$;
"""


def x3_mutants():
    """name -> (kind, text, read-back expectation). reader: a whole reader statement (run as mcp_reader); index: the index
    statement in place of the build's; migration: a whole migration text with one part changed"""
    stmt, tail, body, new_stmt, new_body = reader()
    out = {}
    b = patch(new_body, P_RORD[1], '       ORDER BY l.sort_at DESC, l.cloud_message_id ASC /*MUT:id_asc*/\n', 'mut order id asc')
    out['reader_id_asc'] = ('reader', _swap_body(new_stmt, new_body, b), md5(b))
    b = patch(new_body, P_RCUR[1], P_RCUR[1].replace(') < (p_after_key', ') <= (p_after_key').replace('/*KEY:after*/', '/*MUT:le*/'), 'mut cursor le')
    out['reader_cursor_le'] = ('reader', _swap_body(new_stmt, new_body, b), md5(b))
    b = patch(new_body, P_RCUR[1], P_RCUR[1].replace('(l.sort_at, l.cloud_message_id) <', '(l.sort_at, l.id) <').replace('/*KEY:after*/', '/*MUT:link_id*/'), 'mut link id a')
    b = patch(b, P_RORD[1], '       ORDER BY l.sort_at DESC, l.id DESC /*MUT:link_id*/\n', 'mut link id b')
    out['reader_link_id'] = ('reader', _swap_body(new_stmt, new_body, b), md5(b))
    b = patch(new_body, P_RORD[1], P_RORD[0].replace('/*ORDER:lm*/', '/*MUT:msg_order*/'), 'mut order message key')
    out['reader_message_order'] = ('reader', _swap_body(new_stmt, new_body, b), md5(b))
    b = patch(new_body, P_RCUR[1], P_RCUR[0].replace('/*KEY:after*/', '/*MUT:msg_cursor*/'), 'mut cursor message columns')
    out['reader_message_cursor'] = ('reader', _swap_body(new_stmt, new_body, b), md5(b))
    out['index_id_asc'] = ('index', IDX_STMT.replace('cloud_message_id DESC)', 'cloud_message_id ASC)'), 'cloud_deal_id:0,sort_at:3,cloud_message_id:0')
    # migration mutants: the third field is the text the mutant removes (present once in the build, absent in the mutant)
    pre = x3_precheck()
    null_frag = pre[pre.index('  SELECT count(*) INTO n FROM public.cloud_message_links l WHERE l.sort_at IS NULL;'):pre.index("links with sort_at NULL');\n  END IF;\n") + len("links with sort_at NULL');\n  END IF;\n")]
    mis_frag = pre[pre.index('  SELECT count(*) INTO n FROM public.cloud_message_links l JOIN'):pre.index("from their message''s key');\n  END IF;\n") + len("from their message''s key');\n  END IF;\n")]
    rc_frag = x3_recount_row()
    out['migration_no_not_null'] = ('migration', x3_migration(notnull=''), (NOTNULL_STMT,))
    out['migration_no_null_clause'] = ('migration', x3_migration(pre=x3_precheck(null_clause=False)), (null_frag,))
    out['migration_no_mismatch_clause'] = ('migration', x3_migration(pre=x3_precheck(mismatch_clause=False)), (mis_frag,))
    # both key guards gone (the pre-check clause and the post-check recount): the pair is load-bearing if this applies
    out['migration_no_key_guards'] = ('migration', x3_migration(pre=x3_precheck(mismatch_clause=False), recount=False), (mis_frag, rc_frag))
    build = x3_migration()
    for k in ('migration_no_not_null', 'migration_no_null_clause', 'migration_no_mismatch_clause', 'migration_no_key_guards'):
        want = build
        for frag in out[k][2]:
            assert build.count(frag) == 1 and out[k][1].count(frag) == 0, ('migration mutant fragment not once in the build or still in the mutant', k)
            want = want.replace(frag, '', 1)
        assert out[k][1] == want, ('migration mutant is not the build less its fragments', k)
    for k, (kind, st, _) in out.items():
        if kind == 'index':
            assert st != IDX_STMT and st.count('ASC') == 1, k
        else:
            assert st not in (new_stmt, x3_migration()), ('mutant equals the build', k)
    return out


# ============================================================================================ mutants (hosted test only)
# Each is the statement a mutation call installs inside its own rolled-back unit; the call prints MUTATION APPLIED with
# the md5 it reads back from pg_proc (or the trigger's absence) before the control runs.
def _new():
    return writer()


def mutant_statements():
    stmt, tail, body, new_stmt, new_body = _new()
    out = {}
    # DW-1: the skeleton back (the 20261203100000 body)
    out['skeleton_back'] = ('writer', stmt, body)
    # DW-2: the likely wrong fix: the link written by ON CONFLICT DO UPDATE, bypassing _cloud_row_status
    b = patch(new_body, "     WHERE cloud_message_id = v_msg AND cloud_deal_id = v_deal FOR UPDATE;                      /*MSG:link*/\n",
              "     WHERE cloud_message_id = v_msg AND cloud_deal_id = v_deal AND false FOR UPDATE;            /*MUT:never_found*/\n", 'mut dw2 a')
    b = patch(b, "      ON CONFLICT (cloud_message_id, cloud_deal_id) DO NOTHING\n      RETURNING * INTO cur;",
              "      ON CONFLICT (cloud_message_id, cloud_deal_id) DO UPDATE SET content_hash = EXCLUDED.content_hash,\n"
              "        local_link_id = EXCLUDED.local_link_id, link_state = EXCLUDED.link_state, removed_at = NULL, updated_at = now(),\n"
              "        version = cloud_message_links.version + 1, sort_at = EXCLUDED.sort_at   /*MUT:upsert*/\n"
              "      RETURNING * INTO cur;", 'mut dw2 b')
    out['upsert_bypass'] = ('writer', _swap_body(new_stmt, new_body, b), b)
    # DW-3: the key-order insert reads every row of the call, refused ones included
    b = patch(new_body, "           WHERE v_rej[e.n] = ''                                                                  /*MSG:accepted_only*/\n",
              "                                                                                                  /*MUT:raw_rows*/\n", 'mut dw3')
    out['raw_rows'] = ('writer', _swap_body(new_stmt, new_body, b), b)
    # DW-4 (two sessions): the key-order insert without its conflict arm
    b = patch(new_body, "  ON CONFLICT (owner_user_id, source_install_id, channel_kind, local_message_id) DO NOTHING;     /*MSG:keyorder_insert*/\n",
              "  ;                                                                                               /*MUT:plain_insert*/\n", 'mut dw4')
    out['plain_insert'] = ('writer', _swap_body(new_stmt, new_body, b), b)
    # DW-4 (two sessions, the race control): check-then-insert in place of the conflict arm. One session alone never
    # inserts a key that exists (its NOT EXISTS sees it); only a second session's uncommitted insert of the same key is
    # invisible to the check, and the unique index then raises 23505 once that session commits.
    b = patch(new_body, "   ORDER BY k.kind, k.local_id\n"
                        "  ON CONFLICT (owner_user_id, source_install_id, channel_kind, local_message_id) DO NOTHING;     /*MSG:keyorder_insert*/\n",
              "   WHERE NOT EXISTS (SELECT 1 FROM public.cloud_messages x WHERE x.owner_user_id = v_uid AND x.source_install_id = p_source_install_id\n"
              "                       AND x.channel_kind = k.kind AND x.local_message_id = k.local_id)            /*MUT:check_then_insert*/\n"
              "   ORDER BY k.kind, k.local_id;\n", 'mut dw4 race')
    out['check_then_insert'] = ('writer', _swap_body(new_stmt, new_body, b), b)
    # L-C3: no trigger
    out['no_trigger'] = ('drop', f'DROP TRIGGER {TRG} ON public.cloud_messages;\n', None)
    # L-C6: the trigger rewrites every link of the message, the one the writer has just written included
    tb = patch(TRG_BODY, "   WHERE l.cloud_message_id = NEW.id\n     AND l.sort_at IS DISTINCT FROM coalesce(NEW.sent_at, NEW.received_at, NEW.created_at);     /*SORT:only_changed*/\n",
               "   WHERE l.cloud_message_id = NEW.id;                                                         /*MUT:every_link*/\n", 'mut lc6')
    out['every_link'] = ('trigger', TRG_FN_STMT.replace(TRG_BODY, tb), tb)
    # L-VER: the trigger bumps the link's version and updated_at as a writer would
    tb = patch(TRG_BODY, "     SET sort_at = coalesce(NEW.sent_at, NEW.received_at, NEW.created_at)                       /*SORT:propagate*/\n",
               "     SET sort_at = coalesce(NEW.sent_at, NEW.received_at, NEW.created_at), version = l.version + 1, updated_at = now()   /*MUT:bump*/\n",
               'mut lver')
    out['bump_version'] = ('trigger', TRG_FN_STMT.replace(TRG_BODY, tb), tb)
    for k, (kind, st, bd) in out.items():
        if bd is not None:
            assert st.count(bd) == 1, ('mutant body not in its statement', k)
    return out


def _swap_body(new_stmt, new_body, b):
    assert new_stmt.count(new_body) == 1
    return new_stmt.replace(new_body, b)


_MODS = {}


def _mod(fname):
    """a module of this folder, loaded by path (python3 -I keeps this folder off sys.path)"""
    if fname not in _MODS:
        import importlib.util
        spec = importlib.util.spec_from_file_location('backlog_4271_sw_' + fname[:-3], os.path.join(HERE, fname))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        _MODS[fname] = m
    return _MODS[fname]


def harness_mod():
    return _mod('harness.py')


def harness_files():
    """the hosted-test calls and README of this folder (harness.py), then the X3 calls (harness_x3.py)"""
    import types
    out = harness_mod().harness_files(types.SimpleNamespace(**globals()))
    out.update(_mod('harness_x3.py').harness_files(types.SimpleNamespace(**globals())))
    return out


# NAME-RESOLUTION RULE for LANGUAGE sql helpers. A LANGUAGE sql body is parsed and its names resolved against the catalog
# when the function is CREATEd (check_function_bodies is on); a plpgsql body is only syntax-checked then and resolved when it
# runs. The rolled-back calls create their helpers before the migration copy runs, and the hosted test database does not
# have these migrations, so a sql helper that names anything these migrations add stops the whole call at CREATE (S5,
# 2026-12-20: 42703 column l.sort_at does not exist). The rule: no LANGUAGE sql body in a generated call names a column,
# table, view, type or function that a migration from ADDED_FROM to ADDED_TO adds; such a helper is written in plpgsql.
# The names are read from the migration files themselves. A function counts as added only when no earlier migration
# creates it (CREATE OR REPLACE of an existing function resolves). Names are matched as bare identifiers on the body with
# its comments and string literals removed: a column name shared with another table is refused too (fail-safe). An
# offline parse check does not show that names resolve; this rule is a text check, not a database.
ADDED_FROM, ADDED_TO = '20261220100000', '20261220130000'
_IDENT = r'(?:"[^"]+"|[A-Za-z_][\w$]*)'
_QNAME = _IDENT + r'(?:\s*\.\s*' + _IDENT + r')?'


def _last_ident(q):
    return re.split(r'\s*\.\s*', q.strip())[-1].strip('"').lower()


_LEX = re.compile(r"(?s)(--[^\n]*)|(/\*.*?\*/)|((?:[EeBbXxUu]&?)?'(?:[^']|'')*')|(\"(?:[^\"]|\"\")*\")")


def _strip_sql(t):
    """comments to a space, string literals to '' (one left-to-right pass, so a quote inside a comment or a -- inside a
    string is read correctly); quoted identifiers and dollar-quote delimiters are kept, dollar-quoted bodies are scanned"""
    return _LEX.sub(lambda m: m.group(4) if m.group(4) else (" '' " if m.group(3) else ' '), t)


def _created(text):
    """(kind, name) of every object a migration text creates; comments and string literals removed first"""
    t = _strip_sql(text)
    out = set()
    for m in re.finditer(r'(?is)\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?' + _QNAME + r'\s+(.*?);', t):
        for c in re.finditer(r'(?is)\bADD\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?(' + _IDENT + r')', m.group(1)):
            if c.group(1).lower() not in ('constraint', 'primary', 'unique', 'check', 'foreign', 'exclude'):
                out.add(('column', c.group(1).strip('"').lower()))
    for m in re.finditer(r'(?is)\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:(?:GLOBAL|LOCAL)\s+)?(?:TEMP(?:ORARY)?\s+|UNLOGGED\s+)?'
                         r'(TABLE|VIEW|MATERIALIZED\s+VIEW|TYPE|SEQUENCE|FUNCTION|PROCEDURE)\s+(?:IF\s+NOT\s+EXISTS\s+)?(' + _QNAME + ')', t):
        out.add((re.sub(r'\s+', ' ', m.group(1).lower()), _last_ident(m.group(2))))
    return out


def added_names(mig_dir=None):
    """the names the migrations ADDED_FROM..ADDED_TO add, read from the files (functions an earlier migration creates excluded)"""
    d = mig_dir or os.path.join(REPO, 'supabase', 'migrations')
    later, earlier = set(), set()
    for f in sorted(os.listdir(d)):
        v = f.split('_', 1)[0]
        if not f.endswith('.sql') or not v.isdigit():
            continue
        if ADDED_FROM <= v <= ADDED_TO:
            later |= _created(open(os.path.join(d, f), encoding='utf-8').read())
        elif v < ADDED_FROM:
            earlier |= {k for k in _created(open(os.path.join(d, f), encoding='utf-8').read()) if k[0] in ('function', 'procedure')}
    return {n for k, n in later if (k, n) not in earlier}


def sql_helpers(text):
    """(name, language, body) of every CREATE FUNCTION in a generated call (dollar-quoted bodies; LANGUAGE before or after)"""
    out = []
    for m in re.finditer(r'(?is)\bCREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+(' + _QNAME + r')\s*\(', text):
        head_end = re.compile(r'(?is)\bAS\s+(\$\w*\$)').search(text, m.end())
        assert head_end, f'SQL HELPERS: no dollar-quoted body after CREATE FUNCTION {m.group(1)}'
        tag = head_end.group(1)
        close = text.find(tag, head_end.end())
        assert close >= 0, f'SQL HELPERS: unclosed body of {m.group(1)}'
        tail_end = text.find(';', close + len(tag))
        around = text[m.end():head_end.start()] + ' ' + text[close + len(tag):tail_end]
        lang = re.search(r"(?is)\bLANGUAGE\s+'?(\w+)'?", around)
        assert lang, f'SQL HELPERS: no LANGUAGE for {m.group(1)}'
        out.append((m.group(1), lang.group(1).lower(), text[head_end.end():close]))
    return out


def sql_helper_static(text, names=None, label='a generated call'):
    """the rule above, on one generated text: stops when a LANGUAGE sql body names an added name"""
    names = added_names() if names is None else names
    assert 'sort_at' in names and TRG_FN.lower() in names, f'SQL HELPERS: the added-name list misses sort_at or {TRG_FN} (parse failed?)'
    bad = []
    for fn, lang, body in sql_helpers(text):
        if lang != 'sql':
            continue
        idents = {i.strip('"').lower() for i in re.findall(_IDENT, _strip_sql(body))}
        hit = sorted(idents & names)
        if hit:
            bad.append(f'{fn} names {", ".join(hit)}')
    assert not bad, f'SQL HELPERS: {label}: a LANGUAGE sql body names what {ADDED_FROM}..{ADDED_TO} add (write it in plpgsql): ' + '; '.join(bad)


# UNTYPED LITERALS: a string literal with no cast has type unknown. Passed to an anyelement-family function it stops the
# whole statement at plan time (42804 "could not determine polymorphic type because input has type unknown"; array_agg:
# 42725), measured on keepr-test 2026-12-20 for each name below; a sitting lost L-C6 and L-VER to jsonb_agg('applied').
# Rule A: such a call with a bare literal argument. Rule B: a JSON-shaped literal ('[..' or '{..') compared with = <> !=
# or IS [NOT] DISTINCT FROM and no cast (Postgres resolves that one, but the cast is written so a reader sees the type).
# A text check on the generated text, comments removed; it does not parse SQL. A literal in a variable is not seen.
_POLY = r'(?:jsonb_agg|json_agg|array_agg|to_jsonb|to_json|jsonb_object_agg|json_object_agg)'
_LIT = r"'(?:[^']|'')*'"
_NOCAST = r"(?!\s*::)"
_UNTYPED = [('a polymorphic call with an untyped literal', re.compile(r'(?is)\b' + _POLY + r'\s*\(\s*(?:DISTINCT\s+)?' + _LIT + _NOCAST)),
            ('a JSON-shaped untyped literal compared', re.compile(r"(?is)(?:(?<![:<>!=])=|<>|!=|\bIS\s+(?:NOT\s+)?DISTINCT\s+FROM)\s*'[\[{](?:[^']|'')*'" + _NOCAST)),
            ('a JSON-shaped untyped literal compared', re.compile(r"(?is)'[\[{](?:[^']|'')*'\s*(?:=(?![>])|<>|!=|\bIS\s+(?:NOT\s+)?DISTINCT\s+FROM)"))]


def untyped_static(text, label='a generated call'):
    """the rule above, on one generated text: stops on a polymorphic call or a JSON comparison with an untyped literal"""
    t = re.sub(r'/\*.*?\*/', ' ', text, flags=re.S)
    t = re.sub(r'(?m)--[^\n]*', '', t)
    bad = []
    for what, rx in _UNTYPED:
        for m in rx.finditer(t):
            line = t.count('\n', 0, m.start()) + 1
            bad.append(f'{what} at line {line}: {m.group(0)[:60]!r}')
    assert not bad, f'UNTYPED LITERALS: {label}: cast the literal (e.g. ::text, ::jsonb): ' + '; '.join(bad)


# "CHAR" CATALOG COLUMNS: the one-byte type "char" is not in the string category, so `text || "char"` has two candidate
# operators (textcat via the implicit cast, and text || anynonarray) and Postgres raises 42725 "operator is not unique".
# Measured on keepr-test 2026-12-20: X3's pre-check `... || p.provolatile || ...` stopped the whole apply. The rule: a
# `||` with a catalog "char" column as an operand, without ::text, fails. A text check on the generated text (comments
# removed); it does not parse SQL, and a "char" value reaching || through a variable or a subquery is not seen.
CHAR_COLS = ('provolatile', 'prokind', 'proparallel', 'relkind', 'relpersistence', 'relreplident', 'contype', 'confupdtype',
             'confdeltype', 'confmatchtype', 'typtype', 'typcategory', 'typalign', 'typstorage', 'typdelim', 'attidentity',
             'attgenerated', 'attstorage', 'attalign', 'attcompression', 'tgenabled', 'polcmd', 'deptype', 'amtype',
             'castcontext', 'castmethod', 'aggkind', 'oprkind', 'defaclobjtype', 'evtenabled', 'ev_type', 'ev_enabled',
             'collprovider', 'datlocprovider', 'stxkind', 'partstrat', 'relam_kind', 'srsubstate', 'subtwophasestate',
             'protransform_kind', 'opcmethod_kind', 'subtype_kind')
_CHARCOL = r'(?:\b\w+\.)?\b(?:' + '|'.join(CHAR_COLS) + r')\b'
_CHAR_CONCAT = [re.compile(r'\|\|\s*' + _CHARCOL + r'(?!\s*::)'), re.compile(_CHARCOL + r'(?!\s*::)\s*\|\|')]


def char_concat_static(text, label='a generated text'):
    """the rule above: stops on `||` next to a catalog "char" column without ::text"""
    t = re.sub(r'/\*.*?\*/', ' ', text, flags=re.S)
    t = re.sub(r'(?m)--[^\n]*', '', t)
    bad = []
    for rx in _CHAR_CONCAT:
        for m in rx.finditer(t):
            bad.append(f"line {t.count(chr(10), 0, m.start()) + 1}: {m.group(0)[:50]!r}")
    assert not bad, f'CHAR CONCAT: {label}: cast the "char" column (::text) before ||: ' + '; '.join(bad)


TIMING_FILE = f'{REL}/harness-sw-backfill-timing.sql'
TIMING_END = "  RAISE EXCEPTION 'M4271SW_RESULT %', r::text;\nEND\n$timing4271sw$;\n"
# ALLOW-LIST of the statement kinds the timing call needs, checked statement by statement on the text. A statement whose first
# words are not on the list (CREATE POLICY, CLUSTER, REINDEX, REFRESH, ALTER .., COMMENT ON, LOCK, TRUNCATE, an unqualified
# CREATE FUNCTION, ...) is refused. Allowed: SET LOCAL; SELECT / WITH (refused when it holds a data-modifying CTE, or, outside the
# DO block, an INTO); DO blocks; CREATE TEMP TABLE .. ON COMMIT DROP; CREATE FUNCTION pg_temp.*; INSERT / UPDATE / DELETE on the
# named tables only; the plpgsql statements inside DO / function bodies (PERFORM, EXECUTE, RAISE, RETURN, GET DIAGNOSTICS,
# IF / FOR / LOOP, END, :=); RESET ROLE. Also refused: a CURSOR, a DECLARE outside the DO block, a pg_temp.call_as call whose
# query is not a literal starting with SELECT. NOT checked: the SQL a variable carries into EXECUTE <variable>; what a function
# called from a SELECT does inside; any statement the text hides from a regex. Statement text is read as written, not parsed.
TIMING_INSERT = {'auth.users', 'public.users', 'public.organizations', 'public.organization_members', 'public.organization_plans',
                 'public.cloud_messages', 'public.cloud_message_links', 'pg_temp.sw_fx'}
TIMING_UPDATE = {'public.cloud_autosave_settings', 'public.cloud_release_switches', 'public.cloud_message_links', 'pg_temp.sw_fx'}
TIMING_DELETE = set()
_WS = r'\s+'


def _timing_stmt_ok(st, decl=False, in_do=False):
    """None if the statement is allowed, else why not. st: one ;-separated segment, comments and literals masked"""
    st = st.strip()
    for _ in range(40):  # strip plpgsql lead-ins; the statement follows
        m = re.match(r'(?is)(DO|DECLARE|BEGIN|ELSE|EXCEPTION|LOOP|THEN)\b\s*(.*)$', st)
        if m:
            decl = m.group(1).upper() == 'DECLARE' or (decl and m.group(1).upper() != 'BEGIN')
            st = m.group(2).strip()
            continue
        m = re.match(r'(?is)WHEN\s+\w+(\s+OR\s+\w+)*\s+THEN\b\s*(.*)$', st)
        if m:
            st = m.group(2).strip()
            continue
        m = re.match(r'(?is)(IF|ELSIF)\b(.*)$', st)
        if m:
            rest, pos = m.group(2), 0
            for t in re.finditer(r'\bTHEN\b', rest):
                pre = rest[:t.start()]
                if len(re.findall(r'(?i)\bCASE\b', pre)) <= len(re.findall(r'(?i)\bEND\b', pre)):
                    pos = t.end()
                    break
            if not pos:
                return 'IF without THEN'
            st = rest[pos:].strip()
            continue
        m = re.match(r'(?is)(FOR|FOREACH)\b.*?\bLOOP\b\s*(.*)$', st)
        if m:
            st = m.group(2).strip()
            continue
        break
    if decl:  # a declaration: name type [:= expr]
        return None if re.match(r'(?is)[a-z_]\w*\s+\S', st) else 'not a declaration: ' + st[:60]
    if st == '' or st.upper() == 'ENDDO' or re.match(r'(?is)END(\s+(IF|LOOP|CASE))?$', st) or re.match(r'(?is)NULL$', st):
        return None
    if re.match(r'(?is)RESET\s+ROLE$', st):
        return None
    if re.match(r'(?is)SET\s+LOCAL\s+\w+', st):
        return None
    if re.match(r'(?is)(SELECT|WITH|PERFORM|RAISE|RETURN|GET\s+(STACKED\s+)?DIAGNOSTICS)\b', st):
        if re.search(r'(?is)\(\s*(INSERT|UPDATE|DELETE|MERGE)\b', st):
            return 'a data-modifying CTE: ' + st[:60]
        if not in_do and re.match(r'(?is)(SELECT|WITH)\b', st) and re.search(r'(?is)\bINTO\b', st):
            return 'a top-level SELECT ... INTO (creates a table): ' + st[:60]
        return None
    if re.match(r'(?is)[a-z_]\w*(\.\w+|\[[^\]]*\])*\s*:=', st):
        return None
    m = re.match(r'(?is)INSERT\s+INTO\s+([\w.]+)', st)
    if m:
        return None if m.group(1).lower() in TIMING_INSERT else 'INSERT into ' + m.group(1)
    m = re.match(r'(?is)UPDATE\s+([\w.]+)', st)
    if m:
        return None if m.group(1).lower() in TIMING_UPDATE else 'UPDATE of ' + m.group(1)
    m = re.match(r'(?is)DELETE\s+FROM\s+([\w.]+)', st)
    if m:
        return None if m.group(1).lower() in TIMING_DELETE else 'DELETE from ' + m.group(1)
    if re.match(r'(?is)CREATE\s+(GLOBAL\s+|LOCAL\s+)?TEMP(ORARY)?\s+TABLE\b.*\bON\s+COMMIT\s+DROP\b', st):
        return None
    m = re.match(r'(?is)CREATE\s+(OR\s+REPLACE\s+)?FUNCTION\s+pg_temp\.\w+\s*\(.*?\)\s.*?\bAS\b\s*(.*)$', st)
    if m:  # the body of a language sql function is a statement too; a plpgsql body starts with DECLARE / BEGIN
        return _timing_stmt_ok(m.group(2), False, in_do)
    m = re.match(r'(?is)EXECUTE\s+(.*)$', st)
    if m:
        arg = m.group(1).strip()
        if re.match(r"(?is)[a-z_]\w*\s+INTO\b", arg):
            return None  # EXECUTE <variable> INTO: the text it runs is a literal checked where it is passed
        lit = re.match(r"(?is)(?:format\(\s*)?'S(\d+)'", arg)
        return _timing_stmt_ok(_TIMING_LITS[int(lit.group(1))][1:-1].replace("''", "'")) if lit else _timing_stmt_ok(arg, False, in_do)
    return 'statement kind not on the allow-list: ' + st[:60]


_TIMING_LITS = []


def timing_static(text):
    """the timing call (send-list step 6a) runs only statement kinds on the allow-list (a text check: it refuses the kinds that take
    a stronger table lock or change a schema; it does not parse SQL or follow called functions), sets nothing beyond its transaction, and ends with the unconditional outer RAISE that carries its answer
    and rolls everything back"""
    assert '$mig4271sw$' not in text, 'TIMING STATIC: a migration copy in the timing call'
    t = re.sub(r'/\*.*?\*/', ' ', text, flags=re.S)
    t = re.sub(r'--[^\n]*', '', t)
    del _TIMING_LITS[:]

    def mask(m):
        _TIMING_LITS.append(m.group(0))
        return "'S%d'" % (len(_TIMING_LITS) - 1)
    t = re.sub(r"'(?:[^']|'')*'", mask, t)
    pos, parts = 0, []  # the closing tag of each outermost DO block becomes ENDDO: a DO block's inside is the only place a SELECT .. INTO is a variable
    while True:
        m = re.compile(r'(?is)\bDO\s+(\$[A-Za-z0-9_]*\$)').search(t, pos)
        if not m:
            break
        e = t.find(m.group(1), m.end())
        assert e > 0, 'TIMING STATIC: a DO block that does not close'
        parts.append(t[pos:m.start()] + 'DO ' + t[m.end():e] + ' ; ENDDO ')
        pos = e + len(m.group(1))
    t = ''.join(parts) + t[pos:]
    t = re.sub(r'\$[A-Za-z0-9_]*\$', ' ', t)  # dollar-quote tags: bodies are read as statements
    for m in re.finditer(r'(?is)(?<!FUNCTION\s)pg_temp\.call_as\s*\(', t):
        a = re.compile(r"(?is)pg_temp\.call_as\s*\((?:[^,()]|\([^()]*\))+,\s*(?:format\(\s*)?'S(\d+)'").match(t, m.start())
        why = None if a else 'a call_as whose query is not a literal'
        if a:
            lit = _TIMING_LITS[int(a.group(1))][1:-1].replace("''", "'")
            why = None if re.match(r'(?is)\s*SELECT\b', lit) else 'a call_as query that does not start with SELECT'
            why = why or _timing_stmt_ok(lit)
        assert why is None, ('TIMING STATIC: call_as argument not allowed', why, t[m.start():m.start() + 80])
    decl, in_do = False, False
    for seg in t.split(';'):
        s0 = seg.strip()
        in_do = in_do or bool(re.match(r'(?is)DO\b', s0))
        why = _timing_stmt_ok(seg, decl, in_do)
        if s0.upper() == 'ENDDO':
            in_do = False
        if why is None and re.search(r'(?i)\bCURSOR\b', seg):
            why = 'a CURSOR: ' + s0[:60]
        if why is None and not in_do and re.match(r'(?is)DECLARE\b', s0):
            why = 'a DECLARE outside the DO block: ' + s0[:60]
        assert why is None, ('TIMING STATIC: statement not allowed in the timing call', why, ' '.join(seg.split())[:100])
        s0 = seg.strip()
        decl = bool(re.match(r'(?is)(DO\s+|CREATE\s+(OR\s+REPLACE\s+)?FUNCTION\s+pg_temp\..*?\bAS\s+)?DECLARE\b', s0)) or (decl and not re.match(r'(?is)BEGIN\b', s0))
    for m in re.finditer(r'^[ \t]*SET\s+(?!LOCAL\b)\S+', text, re.I | re.M):
        assert False, ('TIMING STATIC: a SET that outlives the transaction (SET LOCAL only)', m.group(0))
    m = re.search(r"set_config\([^;]*?,\s*false\s*\)", text, re.I)
    assert m is None, ('TIMING STATIC: a session-level set_config', m and m.group(0))
    assert text.count('$timing4271sw$') == 2 and text.count('DO $timing4271sw$\n') == 1, 'TIMING STATIC: not exactly one timing DO block'
    assert text.endswith(TIMING_END), ('TIMING STATIC: the call does not end with the outer RAISE', text[-200:])
    # between the end of the measured inner block ('  END;' at the block's top level) and the outer RAISE: top-level
    # statements only, none opening a branch, a loop or a block
    lines = text[:-len(TIMING_END)].rstrip('\n').split('\n')
    assert '  END;' in lines, 'TIMING STATIC: no top-level end of the measured block before the outer RAISE'
    tail = lines[len(lines) - lines[::-1].index('  END;'):]
    bad = [ln for ln in tail if re.match(r'\s*(IF|ELSIF|ELSE|CASE|WHEN|LOOP|FOR|WHILE|BEGIN|EXCEPTION|RETURN)\b', ln, re.I)]
    assert not bad and tail and tail[0].startswith('  ') and not tail[0].startswith('   ') and tail[-1].rstrip().endswith(';'), \
        ('TIMING STATIC: the outer RAISE is not unconditional at the top level of the block', bad or tail[:1])
    return True


# --- the committed apply files: each = its migration file byte for byte, then exactly one ledger INSERT (the BACKLOG-4284
# apply-file shape). A version in MARKERS has one line before the migration bytes, "-- marker: <token>\n", where <token>
# is a block tag of the migration itself, so the token sits on line 1. Whole-file md5s pinned.
APPLY = {V1: (OUT_MIG, '207e11c68717be55574e27ee261c4ebd'), V2: (OUT_BF, 'c53a7405ab3ceafc65ff9ce088752d85'),
         V3: (OUT_X3, '6c220124b71f1553786062049802d501')}
MARKERS = {V1: 'pre4271sw', V3: 'pre4271x3'}
rdb = lambda p: open(p, 'rb').read()


def marker_line(version):
    return f'-- marker: {MARKERS[version]}\n'.encode('utf-8') if version in MARKERS else b''


def apply_name(version):
    base = os.path.basename(APPLY[version][0])
    return base[len(version) + 1:-len('.sql')]


def ledger_insert(version, name):
    return (f"\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
            f"VALUES ('{version}', '{name}', ARRAY[]::text[]);\n").encode('utf-8')


def apply_bytes(version, mig_dir=None):
    path = os.path.join(mig_dir, os.path.basename(APPLY[version][0])) if mig_dir else os.path.join(REPO, APPLY[version][0])
    return marker_line(version) + rdb(path) + ledger_insert(version, apply_name(version))


def apply_problems(version, mig, whole):
    """problems of one apply file against its migration bytes (empty list = fine)"""
    bad = []
    head = marker_line(version)
    if whole[:len(head)] != head:
        bad.append(f'apply-{version}.sql: line 1 is not {head!r}')
    if version in MARKERS and f'${MARKERS[version]}$'.encode('utf-8') not in mig:
        bad.append(f'apply-{version}.sql: the marker {MARKERS[version]} is not a block tag of the migration')
    apply_ = whole[len(head):]
    n = len(mig)
    bmd5 = lambda b: hashlib.md5(b).hexdigest()
    if bmd5(apply_[:n]) != bmd5(mig):
        bad.append(f'apply-{version}.sql: the first {n} bytes after the marker line have md5 {bmd5(apply_[:n])}, the migration file {bmd5(mig)}')
    m = re.fullmatch(rb"\nINSERT INTO supabase_migrations\.schema_migrations \(version, name, statements\)\n"
                     rb"VALUES \('(\d{14})', '([a-z0-9_]+)', ARRAY\[\]::text\[\]\);\n", apply_[n:])
    if not m:
        bad.append(f'apply-{version}.sql: the bytes after the migration are not one ledger INSERT: {apply_[n:][:120]!r}')
    else:
        if m.group(1).decode() != version:
            bad.append(f'apply-{version}.sql: the ledger INSERT writes version {m.group(1).decode()}, not {version}')
        if m.group(2).decode() != apply_name(version):
            bad.append(f'apply-{version}.sql: the ledger INSERT writes name {m.group(2).decode()}, not {apply_name(version)}')
    if bmd5(whole) != APPLY[version][1]:
        bad.append(f'apply-{version}.sql: md5 {bmd5(whole)} is not the pinned {APPLY[version][1]}')
    return bad


def apply_check(mig_dir=None, apply_dir=None):
    bad = []
    for v in APPLY:
        mig = rdb(os.path.join(mig_dir, os.path.basename(APPLY[v][0])) if mig_dir else os.path.join(REPO, APPLY[v][0]))
        p = os.path.join(apply_dir or HERE, f'apply-{v}.sql')
        if not os.path.exists(p):
            bad.append(f'apply-{v}.sql: missing')
            continue
        a = rdb(p)
        bad += apply_problems(v, mig, a)
        if a != marker_line(v) + mig + ledger_insert(v, apply_name(v)):
            bad.append(f'apply-{v}.sql: differs from what write makes')
    return bad


# --- sitting B on production (BACKLOG-4271, rulings 8f61800e item 4, b6e87d25, e9d87891): the fill of V2 as chunk requests,
# then one final request with the migration's pre-check, its post-check and its ledger row. Every piece of migration text
# here is sliced from backfill(), so it cannot drift from the migration file.
CHUNK_RULED = """UPDATE public.cloud_message_links l SET sort_at = coalesce(m.sent_at, m.received_at, m.created_at)
  FROM public.cloud_messages m
 WHERE m.id = l.cloud_message_id
   AND l.id IN (SELECT id FROM public.cloud_message_links WHERE sort_at IS NULL LIMIT 2500)
   AND l.sort_at IS NULL;
"""   # probe kit chore/BACKLOG-4271-index-timing-probe 7b972ffed, probe-idx-c5-chunks-b2500-90k.sql:171-175, table names swapped
CHUNK_SIZES = (2500, 1250)
CHUNK_MS_LIMIT = 3000
OUT_CHUNK = {n: f'{REL}/chunk-{n}.sql' for n in CHUNK_SIZES}
OUT_FINAL = f'{REL}/final-{V2}.sql'
OUT_READER_PLAN = f'{REL}/reader-plan-read-4271.sql'
OUT_REH_STOP = f'{REL}/rehearsal/chunk-2500-stop0.sql'
OUT_REH_FINAL = f'{REL}/rehearsal/final-{V2}-envelope.sql'
CHUNK_MARKER = {n: f'chunk4271b{n}' for n in CHUNK_SIZES}
FINAL_MARKER = 'final4271sk'
READER_PLAN_IDX = 'cloud_message_links_deal_sort_idx'


def _slice(text, start, end, incl_end=True):
    assert text.count(start) == 1, ('slice start', start[:60], text.count(start))
    i = text.index(start)
    j = text.index(end, i)
    return text[i:j + (len(end) if incl_end else 0)]


def bf_parts():
    bf = backfill()
    p = {}
    p['ledger_check'] = _slice(bf, f"  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V2}') THEN\n", "  END IF;\n")
    p['v1_check'] = _slice(bf, "  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass('public.cloud_message_links')\n", "  END IF;\n")
    p['refuse'] = _slice(bf, "  IF cardinality(bad) > 0 THEN\n    RAISE EXCEPTION 'MIGRATION ", "  END IF;\n")
    p['count'] = _slice(bf, "  SELECT count(*), count(*) FILTER (WHERE l.sort_at IS NULL) INTO n_rows, n_null_before", ";\n")
    p['post_select'] = _slice(bf, "  SELECT count(*) FILTER (WHERE l.sort_at IS NULL),\n", ";\n")
    p['ledger_insert'] = ledger_insert(V2, apply_name(V2)).decode('utf-8')
    for k in ('ledger_check', 'v1_check', 'refuse', 'count', 'post_select'):
        assert bf.count(p[k]) == 1, k
    return p


def chunk_ruled(n):
    t = CHUNK_RULED.replace('LIMIT 2500)', f'LIMIT {n})')
    assert t.count(f'LIMIT {n})') == 1
    return t


def chunk_file(n, ms_limit=CHUNK_MS_LIMIT, marker=None):
    p = bf_parts()
    mk = marker or CHUNK_MARKER[n]
    return f"""-- chunk-{n}.sql (generated by {REL}/gen.py; do not hand-edit) marker: {mk}
-- One request of the {V2} fill, listed many times: sets sort_at on up to {n} links whose sort_at is NULL, to their
--   message's coalesce(sent_at, received_at, created_at). NULL-only: a re-send, or a send after the last NULL is gone,
--   changes nothing.
-- Refuses, nothing changed, unless {V1} is applied (the column, the trigger and the writer body).
-- Raises after the UPDATE, and the whole request rolls back, when more than {ms_limit} ms have passed inside the database
--   since just before the UPDATE (update_ms: from the statement before it through the checks after it, the time its
--   row locks are held), or when it updated fewer than {n} links while NULL keys remain.
-- Answer: one row, chunk = {{"updated", "null_after", "update_ms", "in_db_ms" (since the request started), "limit"}}.
-- Locks: row locks on the links it updates, until commit.
SET LOCAL lock_timeout = '3s';

DO ${mk}$
DECLARE bad text[] := '{{}}';
BEGIN
{p['v1_check']}  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'CHUNK {V2} REFUSED, nothing changed: %', bad;
  END IF;
END
${mk}$;

DO ${mk}t0$
BEGIN
  PERFORM pg_catalog.set_config('keepr4271.chunk_t0', pg_catalog.clock_timestamp()::text, true);
END
${mk}t0$;

{chunk_ruled(n)}
DO ${mk}chk$
DECLARE n_upd bigint := pg_catalog.pg_stat_get_xact_tuples_updated('public.cloud_message_links'::regclass);
        n_null bigint; ms_req numeric; ms_upd numeric;
BEGIN
  SELECT count(*) INTO n_null FROM public.cloud_message_links l WHERE l.sort_at IS NULL;
  ms_req := round((extract(epoch FROM (pg_catalog.clock_timestamp() - pg_catalog.now())) * 1000)::numeric, 1);
  ms_upd := round((extract(epoch FROM (pg_catalog.clock_timestamp() - pg_catalog.current_setting('keepr4271.chunk_t0')::timestamptz)) * 1000)::numeric, 1);
  IF ms_upd > {ms_limit} OR (n_upd < {n} AND n_null > 0) THEN
    RAISE EXCEPTION 'CHUNK {V2} STOPPED, rolled back: % ms since the UPDATE started, % ms in the request, updated %, NULL after %',
      ms_upd, ms_req, n_upd, n_null;
  END IF;
  PERFORM pg_catalog.set_config('keepr4271.chunk',
    jsonb_build_object('updated', n_upd, 'null_after', n_null, 'update_ms', ms_upd, 'in_db_ms', ms_req, 'limit', {n})::text, true);
END
${mk}chk$;

SELECT pg_catalog.current_setting('keepr4271.chunk')::jsonb AS chunk;
"""


# ruling cd235973 (2) / a5cd8ac1 (BACKLOG-4271): the chunk request with the NULL count BEFORE t0 and before the UPDATE (no
# row locks yet); null_after = null_before - updated; the short-chunk term on that. The UPDATE (only its LIMIT differs),
# the refusal, the bound and its timing (from just before the UPDATE to the end of the request) are chunk_file()'s.
CHUNK_PRE_SIZES = (500,)
OUT_CHUNK_PRE = {n: f'{REL}/chunk-{n}-pre.sql' for n in CHUNK_PRE_SIZES}
CHUNK_PRE_MARKER = {n: f'chunk4271bpre{n}' for n in CHUNK_PRE_SIZES}


def chunk_pre_file(n, ms_limit=CHUNK_MS_LIMIT):
    """chunk_file(n) with the count moved before t0: every changed piece is replaced exactly once"""
    old, mk = CHUNK_MARKER.get(n, f'chunk4271b{n}'), CHUNK_PRE_MARKER[n]
    t = chunk_file(n, ms_limit=ms_limit, marker=old)
    count = "  SELECT count(*) INTO n_null FROM public.cloud_message_links l WHERE l.sort_at IS NULL;\n"
    reps = [
        (f'-- chunk-{n}.sql (generated by {REL}/gen.py; do not hand-edit) marker: {old}\n',
         f'-- chunk-{n}-pre.sql (generated by {REL}/gen.py; do not hand-edit) marker: {mk}\n'),
        ('-- Answer: one row, chunk = {"updated", "null_after", "update_ms", "in_db_ms" (since the request started), "limit"}.\n',
         '-- The NULL count runs before t0 and before the UPDATE (no row locks yet); null_after = null_before - updated (BACKLOG-4271\n'
         '--   ruling cd235973 (2)). The zero-NULL check stays in the final request.\n'
         '-- Answer: one row, chunk = {"updated", "null_before", "null_after", "update_ms", "in_db_ms" (since the request started), "limit"}.\n'),
        (f'DO ${old}$\n', f'DO ${mk}$\n'), (f'\n${old}$;\n', f'\n${mk}$;\n'),
        (f"DO ${old}t0$\nBEGIN\n  PERFORM pg_catalog.set_config('keepr4271.chunk_t0', pg_catalog.clock_timestamp()::text, true);\nEND\n${old}t0$;\n",
         f"DO ${mk}t0$\nDECLARE n_before bigint;\nBEGIN\n  SELECT count(*) INTO n_before FROM public.cloud_message_links l WHERE l.sort_at IS NULL;\n"
         f"  PERFORM pg_catalog.set_config('keepr4271.chunk_null_before', n_before::text, true);\n"
         f"  PERFORM pg_catalog.set_config('keepr4271.chunk_t0', pg_catalog.clock_timestamp()::text, true);\nEND\n${mk}t0$;\n"),
        (f'DO ${old}chk$\n', f'DO ${mk}chk$\n'), (f'${old}chk$;\n', f'${mk}chk$;\n'),
        ("        n_null bigint; ms_req numeric; ms_upd numeric;\nBEGIN\n" + count,
         "        n_before bigint := pg_catalog.current_setting('keepr4271.chunk_null_before')::bigint;\n"
         "        n_null bigint; ms_req numeric; ms_upd numeric;\nBEGIN\n  n_null := n_before - n_upd;\n"),
        ("jsonb_build_object('updated', n_upd, 'null_after', n_null,", "jsonb_build_object('updated', n_upd, 'null_before', n_before, 'null_after', n_null,"),
    ]
    for a, b in reps:
        assert t.count(a) == 1, ('chunk_pre_file: piece not once', a[:70], t.count(a))
        t = t.replace(a, b)
    assert old not in t and t.count('count(*)') == 1
    assert t.index('count(*)') < t.index("'keepr4271.chunk_t0', pg_catalog.clock_timestamp()") < t.index(chunk_ruled(n))
    return t


def final_file():
    p = bf_parts()
    mk = FINAL_MARKER
    return f"""-- final-{V2}.sql (generated by {REL}/gen.py; do not hand-edit) marker: {mk}
-- The last request of the {V2} fill, after every chunk request: the migration's pre-check and post-check unchanged
--   (without its UPDATE), then its ledger row. Also refuses while any link has sort_at NULL, counted without the join to
--   the messages (a link without a message would pass the joined count).
-- Answer: one row, final = {{"links", "null", "null_joined", "mismatched"}}. Writes only the ledger row.
SET LOCAL lock_timeout = '3s';

DO ${mk}$
DECLARE n_null_before bigint; n_rows bigint; n_null_after bigint; n_mismatch bigint; bad text[] := '{{}}';
BEGIN
{p['ledger_check']}{p['v1_check']}{p['refuse']}{p['count']}{p['post_select']}  IF n_null_after <> 0 OR n_mismatch <> 0 OR n_null_before <> 0 THEN
    RAISE EXCEPTION 'POST-CHECK {V2} FAILED: links %, NULL %, NULL joined %, mismatched %',
      n_rows, n_null_before, n_null_after, n_mismatch;
  END IF;
  PERFORM pg_catalog.set_config('keepr4271.final',
    jsonb_build_object('links', n_rows, 'null', n_null_before, 'null_joined', n_null_after, 'mismatched', n_mismatch)::text, true);
END
${mk}$;
{p['ledger_insert']}
SELECT pg_catalog.current_setting('keepr4271.final')::jsonb AS final;
"""


def reader_page1_query():
    """the reader's row query (page 1, limit 50) from x3_migration(), plpgsql names bound (as the 4271-idx probe does)"""
    mig = x3_migration()
    rb = mig[mig.index('AS $fn$\n'):mig.index('\n$fn$;')]
    rq = rb[rb.index('      SELECT x.id, x.channel_kind'):rb.index('       LIMIT p_limit + 1') + len('       LIMIT p_limit + 1')]
    for a, b in [(r'\bp_deal_id\b', '{{DEAL}}'), (r'\bv_uid\b', '{{UID}}'), (r'\bv_hidden\b', 'false'), (r'\bv_hide\b', 'false'),
                 (r'\bv_active\b', 'NULL::uuid'), (r'\bp_channel\b', 'NULL::text'), (r'\bp_linked_only\b', 'false'),
                 (r'\bp_after_id\b', 'NULL::uuid'), (r'\bp_after_key\b', 'NULL::timestamptz'), (r'\bp_limit\b', '50')]:
        rq = re.sub(a, b, rq)
    assert not re.findall(r'\b(?:p|v)_[a-z_]+\b', re.sub(r"'(?:[^']|'')*'", "''", rq)), 'reader query: a name left'
    assert '$rq4271$' not in rq
    return rq


def reader_plan_read():
    return f"""-- reader-plan-read-4271.sql (generated by {REL}/gen.py; do not hand-edit)
-- Read-only, in its own request after {V3} has committed (and after the ANALYZE). The list reader's page-1 row query
--   (the body {V3} installs, page 1, limit 50) on the deal with the most live links, under EXPLAIN (ANALYZE, BUFFERS,
--   FORMAT JSON). Fails (an error carrying the plan's node types and index names, no values) unless the plan uses
--   {READER_PLAN_IDX} and that index is valid.
-- Answer: one row, reader_plan = {{"uses_sort_index", "index_valid", "indcheckxmin", "execution_ms", "planning_ms",
--   "deal_live_links", "index_names", "node_types"}}.
DO $readerplan4271$
DECLARE x_deal uuid; x_uid uuid; x_n bigint; x_q text; x_pt text; x_plan jsonb; x_out jsonb;
BEGIN
  SELECT l.cloud_deal_id, l.owner_user_id, count(*) INTO x_deal, x_uid, x_n FROM public.cloud_message_links l WHERE l.removed_at IS NULL
   GROUP BY 1, 2 ORDER BY count(*) DESC, 1 LIMIT 1;
  IF x_deal IS NULL THEN
    RAISE EXCEPTION 'READER PLAN 4271 FAILED: no live link';
  END IF;
  x_q := replace(replace($rq4271${reader_page1_query()}$rq4271$, '{{{{DEAL}}}}', quote_literal(x_deal) || '::uuid'), '{{{{UID}}}}', quote_literal(x_uid) || '::uuid');
  EXECUTE 'EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' || x_q INTO x_pt;
  x_plan := x_pt::jsonb;
  x_out := jsonb_build_object(
    'uses_sort_index', jsonb_path_exists(x_plan, '$.**."Index Name" ? (@ == "{READER_PLAN_IDX}")'),
    'index_valid', (SELECT i.indisvalid FROM pg_catalog.pg_index i WHERE i.indexrelid = pg_catalog.to_regclass('public.{READER_PLAN_IDX}')),
    'indcheckxmin', (SELECT i.indcheckxmin FROM pg_catalog.pg_index i WHERE i.indexrelid = pg_catalog.to_regclass('public.{READER_PLAN_IDX}')),
    'execution_ms', x_plan -> 0 -> 'Execution Time', 'planning_ms', x_plan -> 0 -> 'Planning Time', 'deal_live_links', x_n,
    'index_names', jsonb_path_query_array(x_plan, '$.**."Index Name"'), 'node_types', jsonb_path_query_array(x_plan, '$.**."Node Type"'));
  IF (x_out ->> 'uses_sort_index')::boolean IS NOT TRUE OR (x_out ->> 'index_valid')::boolean IS NOT TRUE THEN
    RAISE EXCEPTION 'READER PLAN 4271 FAILED: %', x_out::text;
  END IF;
  PERFORM pg_catalog.set_config('keepr4271.reader_plan', x_out::text, true);
END
$readerplan4271$;

SELECT pg_catalog.current_setting('keepr4271.reader_plan')::jsonb AS reader_plan;
"""


# --- keepr-test rehearsal files (written, never listed; each needs the coordinator's go before a send)
REH_GUARD = """DO $guard4271reh$
DECLARE n bigint := 0;
BEGIN
  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
  END IF;
  IF n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100 THEN
    RAISE EXCEPTION 'the 4271 rehearsal refuses to run: TEST DATABASE ONLY (production tracker rows present)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = '53a385187695375e2e8695625a20a77a') THEN
    RAISE EXCEPTION 'the 4271 rehearsal refuses to run: TEST DATABASE ONLY (test database marker absent)';
  END IF;
END
$guard4271reh$;
"""   # the test-database guard of the 4271-idx probe kit (probe-idx-c5-chunks-b2500-90k.sql:10-23), tag renamed


def rehearsal_stop0():
    body = chunk_file(2500, ms_limit=0, marker='rehchunk4271stop0')
    head, rest = body.split('\n', 1)
    return (f"-- chunk-2500-stop0.sql (generated by {REL}/gen.py; do not hand-edit) marker: rehchunk4271stop0\n"
            "-- keepr-test rehearsal (ii): chunk-2500.sql with its in-database limit at 0 ms. Expected answer: the STOPPED\n"
            "--   error (P0001), nothing written. Never listed.\n"
            + REH_GUARD + '\n' + rest)


def rehearsal_final_envelope():
    fb = final_file()
    rest = fb.split('\n', 1)[1]
    return (f"-- final-{V2}-envelope.sql (generated by {REL}/gen.py; do not hand-edit) marker: rehfinal4271env\n"
            f"-- keepr-test rehearsal (iii): final-{V2}.sql inside one rolled-back call. The ledger row {V2} is deleted\n"
            "--   first (the test database has it), then the final file's bytes run, then an unconditional RAISE carries\n"
            "--   its answer and rolls everything back. Expected answer: P0001 REHEARSAL-ANSWER {...}. Never listed.\n"
            + REH_GUARD + '\n'
            + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V2}';\n\n"
            + rest + '\n'
            + "DO $reh4271end$\nBEGIN\n"
            + "  RAISE EXCEPTION 'REHEARSAL-ANSWER %', jsonb_build_object('final', pg_catalog.current_setting('keepr4271.final')::jsonb,\n"
            + f"    'ledger_row', EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V2}'))::text;\n"
            + "END\n$reh4271end$;\n")


# Ready-to-send rehearsal bodies: the sender's prefix (keepr-prod-apply.js APPLY_PREFIX / READ_PREFIX; the jest test
# checks they are equal) already applied, so the bytes sent to the test database equal what the sender would send.
SEND_APPLY_PREFIX = "SET LOCAL lock_timeout = '3s';\n"
SEND_READ_PREFIX = 'SET TRANSACTION READ ONLY;\n'
REH_DIR = f'{REL}/rehearsal'
REH_SENDS = {
    f'{REH_DIR}/send-0-pre-read.sql': ('read', None),
    f'{REH_DIR}/send-1-chunk-2500-noop.sql': ('apply', 'chunk-2500'),
    f'{REH_DIR}/send-2a-marked-sleep.sql': ('apply', None),
    f'{REH_DIR}/send-2b-marker-read.sql': ('read', None),
    f'{REH_DIR}/send-3-one-transaction.sql': ('apply', None),
    f'{REH_DIR}/send-4-stop0.sql': ('apply', 'stop0'),
    f'{REH_DIR}/send-3b-one-transaction.sql': ('apply', None),
    f'{REH_DIR}/send-5-final-envelope.sql': ('apply', 'envelope'),
}


def rehearsal_sends():
    pre_read = f"""-- send-0-pre-read.sql (generated by {REL}/gen.py; do not hand-edit). Test database, read-only, before send-1 and send-5.
SELECT (SELECT a.attnotnull FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass('public.cloud_message_links')
          AND a.attname = 'sort_at' AND NOT a.attisdropped) AS sort_at_not_null,
       (SELECT count(*) FROM public.cloud_message_links l WHERE l.sort_at IS NULL) AS sort_key_null,
       (SELECT count(*) FROM public.cloud_message_links) AS links,
       (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({q(WRITER_SIG)})) = {q(md5(writer()[4]))} AS writer_at_{V1},
       EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V2}') AS ledger_{V2},
       pg_catalog.current_setting('track_activity_query_size') AS track_activity_query_size;
"""
    marked = ("-- marker: rehmark4271vis\n"
              "-- send-2a-marked-sleep.sql: holds a request open for 20 s so send-2b can find its line-1 marker. Writes nothing.\n"
              "SELECT pg_catalog.pg_sleep(20);\n")
    mread = f"""-- send-2b-marker-read.sql (generated by {REL}/gen.py; do not hand-edit). Read-only, while send-2a runs.
SELECT s.track_activity_query_size, a.marker_pos, a.query_len, a.query_bytes, a.state
  FROM (SELECT pg_catalog.current_setting('track_activity_query_size') AS track_activity_query_size) s
  LEFT JOIN (SELECT strpos(x.query, 'rehmark' || '4271vis') AS marker_pos, length(x.query) AS query_len,
                    octet_length(x.query) AS query_bytes, x.state
               FROM pg_stat_activity x
              WHERE x.pid <> pg_backend_pid() AND strpos(x.query, 'rehmark' || '4271vis') > 0) a ON true;
"""
    one_tx = ("SELECT pg_catalog.pg_sleep(0.2);\n"
              "SELECT pg_catalog.current_setting('lock_timeout') AS lt,\n"
              "       round(extract(epoch FROM (pg_catalog.statement_timestamp() - pg_catalog.now())) * 1000) AS gap_ms;\n")
    # send-3 (sent already, kept as is) has a gap term, statement_timestamp() - now(), that is 0 inside one query message
    # whether or not the sleep ran, so it could not fail. send-3b uses clock_timestamp(): ~200 ms if one transaction.
    one_tx_b = ("SELECT pg_catalog.pg_sleep(0.2);\n"
                "SELECT pg_catalog.current_setting('lock_timeout') AS lt,\n"
                "       round(extract(epoch FROM (pg_catalog.clock_timestamp() - pg_catalog.now())) * 1000) AS gap_ms;\n")
    src = {'chunk-2500': chunk_file(2500), 'stop0': rehearsal_stop0(), 'envelope': rehearsal_final_envelope()}
    bodies = {f'{REH_DIR}/send-0-pre-read.sql': pre_read, f'{REH_DIR}/send-2a-marked-sleep.sql': marked,
              f'{REH_DIR}/send-2b-marker-read.sql': mread, f'{REH_DIR}/send-3-one-transaction.sql': one_tx,
              f'{REH_DIR}/send-3b-one-transaction.sql': one_tx_b}
    out = {}
    for p, (kind, from_src) in REH_SENDS.items():
        body = src[from_src] if from_src else bodies[p]
        out[p] = (SEND_APPLY_PREFIX if kind == 'apply' else SEND_READ_PREFIX) + body
    return out


def sitting_b_files():
    out = {OUT_CHUNK[n]: chunk_file(n) for n in CHUNK_SIZES}
    out.update({OUT_CHUNK_PRE[n]: chunk_pre_file(n) for n in CHUNK_PRE_SIZES})
    out[OUT_FINAL] = final_file()
    out[OUT_READER_PLAN] = reader_plan_read()
    out[OUT_REH_STOP] = rehearsal_stop0()
    out[OUT_REH_FINAL] = rehearsal_final_envelope()
    out.update(rehearsal_sends())
    for n in CHUNK_SIZES:
        assert out[OUT_CHUNK[n]].count('\n\n' + chunk_ruled(n) + '\n') == 1, ('chunk statement not a top-level paragraph', n)
    for n in CHUNK_PRE_SIZES:
        assert out[OUT_CHUNK_PRE[n]].count('\n\n' + chunk_ruled(n) + '\n') == 1, ('chunk statement not a top-level paragraph', n)
    return out


def files():
    out = {OUT_MIG: migration(), OUT_BF: backfill(), OUT_RB: rollback(), OUT_RB2: rollback_backfill(),
           OUT_X3: x3_migration(), OUT_RB3: x3_rollback()}
    out.update(harness_files())
    out.update(sitting_b_files())
    timing_static(out[TIMING_FILE])
    names = added_names()
    for p, t in out.items():
        if p.startswith(REL + '/') and p.endswith('.sql') and p not in (OUT_RB, OUT_RB3):
            sql_helper_static(t, names, p)
        if p.startswith(REL + '/') and p.endswith('.sql'):
            untyped_static(t, p)
        if p.endswith('.sql'):
            char_concat_static(t, p)
        if p.startswith(f'{REL}/harness-x3-'):
            _mod('harness_x3.py').role_static(t, p)
    return out


def _ns():
    import types
    return types.SimpleNamespace(**globals())


def _verdicts_ok(hx, specs=None):
    """every text verdict's sample answers give the expected outcome; and the SQL of each is rendered from the same data"""
    G = _ns()
    bad = [f'{u} / {what}: {got}, want {want}' for u, what, got, want in hx.verdict_selftest(G, specs) if got != want]
    assert not bad, ('VERDICT: ' + '; '.join(bad[:4]),)
    mut3 = rd(f'{REL}/harness-x3-mut-3.sql')
    for u, spec in hx.text_verdicts(G).items():
        assert mut3.count(hx.verdict_sql(G, *spec)) == 1, ('VERDICT: the SQL of', u, 'is not once in mut-3')


def selftest(green_ok=False):
    """planted inputs: the generator must stop on a base body that is not the named one, and on a patch that matches
    zero times or twice; the build and every mutant must differ; it must not stop on the files as they are"""
    src = rd(WRITER_FILE)
    TWICE = "RETURN jsonb_build_object('ok', false, 'error', 'invalid_input'"

    def distinct():
        m = mutant_statements()
        assert m['skeleton_back'][2] == writer()[2], 'skeleton_back is not the base body'
        bodies = [writer()[4]] + [bd for kind, _, bd in m.values() if kind == 'writer']
        tb = [TRG_BODY] + [bd for kind, _, bd in mutant_statements().values() if kind == 'trigger']
        assert len(set(bodies)) == len(bodies) and len(set(tb)) == len(tb), 'a mutant equals the build or another mutant'

    cases = [('the files as they are', lambda: (writer(), mutant_statements(), files()), False),
             ('the build and every mutant are distinct', distinct, False),
             ('a base body with one character changed', lambda: writer(src.replace("'batch_too_large'); END IF;   /*CAP:rows:messages*/",
                                                                                   "'batch_too_largE'); END IF;   /*CAP:rows:messages*/", 1)), True),
             ('a patch whose text is absent', lambda: writer(None, [(P_VARS[0] + 'x', 'y', 'absent')]), True),
             ('a patch whose text matches twice', lambda: writer(None, [(TWICE, 'y', 'twice')]), True)]
    mg = rdb(os.path.join(REPO, OUT_MIG))
    ap = apply_bytes(V1)

    def stop_on(probs):
        assert not probs, probs
    flip = mg[:1000] + (b'X' if mg[1000:1001] != b'X' else b'Y') + mg[1001:]
    cases += [('the apply file as written', lambda: stop_on(apply_problems(V1, mg, ap)), False),
              ('an apply file whose migration byte changed', lambda: stop_on(apply_problems(
                  V1, mg, marker_line(V1) + flip + ap[len(marker_line(V1)) + len(mg):])), True),
              ('an apply file without its line-1 marker', lambda: stop_on(apply_problems(V1, mg, ap[len(marker_line(V1)):])), True),
              ('an apply file with the wrong ledger version', lambda: stop_on(apply_problems(
                  V1, mg, ap.replace(f"VALUES ('{V1}'".encode(), f"VALUES ('{V2}'".encode()))), True),
              ('an apply file with the wrong ledger name', lambda: stop_on(apply_problems(
                  V1, mg, ap.replace(apply_name(V1).encode() + b"', ARRAY", b"other', ARRAY"))), True),
              ('an apply file with a second statement after the ledger INSERT', lambda: stop_on(apply_problems(V1, mg, ap + b'SELECT 1;\n')), True)]
    tt = harness_files()[TIMING_FILE]
    blk = 'DO $timing4271sw$\n'
    cases += [('the timing call as generated', lambda: timing_static(tt), False),
              ('the timing call with a column added', lambda: timing_static(tt.replace(blk, 'ALTER TABLE public.cloud_message_links ADD COLUMN x int;\n' + blk, 1)), True),
              ('the timing call with a table lock', lambda: timing_static(tt.replace(blk, 'LOCK TABLE public.cloud_message_links IN SHARE MODE;\n' + blk, 1)), True),
              ('the timing call with a trigger created', lambda: timing_static(tt.replace(blk, 'CREATE TRIGGER t AFTER UPDATE ON public.cloud_messages FOR EACH ROW EXECUTE FUNCTION f();\n' + blk, 1)), True),
              ('the timing call with a session SET', lambda: timing_static(tt.replace(blk, "SET statement_timeout = '0';\n" + blk, 1)), True),
              ('the timing call with a CREATE POLICY', lambda: timing_static(tt.replace(blk, 'CREATE POLICY p ON public.cloud_messages USING (true);\n' + blk, 1)), True),
              ('the timing call with a REFRESH MATERIALIZED VIEW', lambda: timing_static(tt.replace(blk, 'REFRESH MATERIALIZED VIEW public.mv;\n' + blk, 1)), True),
              ('the timing call with a CLUSTER', lambda: timing_static(tt.replace(blk, 'CLUSTER cloud_message_links;\n' + blk, 1)), True),
              ('the timing call with a REINDEX', lambda: timing_static(tt.replace(blk, 'REINDEX TABLE public.cloud_message_links;\n' + blk, 1)), True),
              ('the timing call with an ALTER INDEX', lambda: timing_static(tt.replace(blk, 'ALTER INDEX public.i RENAME TO j;\n' + blk, 1)), True),
              ('the timing call with an unqualified CREATE FUNCTION', lambda: timing_static(tt.replace(blk, 'CREATE FUNCTION f() RETURNS int LANGUAGE sql AS $f$ SELECT 1 $f$;\n' + blk, 1)), True),
              ('the timing call with a COMMENT ON', lambda: timing_static(tt.replace(blk, "COMMENT ON TABLE public.cloud_messages IS 'x';\n" + blk, 1)), True),
              ('the timing call with an INSERT into a table not on the list', lambda: timing_static(tt.replace(blk, "INSERT INTO public.pm_backlog_items (id) VALUES (1);\n" + blk, 1)), True),
              ('the timing call with an UPDATE of a table not on the list', lambda: timing_static(tt.replace(blk, "UPDATE public.pm_backlog_items SET id = id;\n" + blk, 1)), True),
              ('the timing call with a DELETE from a table', lambda: timing_static(tt.replace(blk, "DELETE FROM public.cloud_messages;\n" + blk, 1)), True),
              ('the timing call with a DELETE inside a WITH', lambda: timing_static(tt.replace(blk, "WITH d AS (DELETE FROM public.cloud_messages RETURNING 1) SELECT 1;\n" + blk, 1)), True),
              ('the timing call with an INSERT inside a WITH', lambda: timing_static(tt.replace(blk, "WITH d AS (INSERT INTO public.cloud_messages (id) VALUES (1) RETURNING 1) SELECT 1;\n" + blk, 1)), True),
              ('the timing call with an UPDATE inside a WITH', lambda: timing_static(tt.replace(blk, "WITH d AS (UPDATE public.cloud_messages SET id = id RETURNING 1) SELECT 1;\n" + blk, 1)), True),
              ('the timing call with a top-level SELECT ... INTO', lambda: timing_static(tt.replace(blk, "SELECT 1 AS x INTO public.t4271;\n" + blk, 1)), True),
              ('the timing call with a top-level DECLARE cursor', lambda: timing_static(tt.replace(blk, "DECLARE c CURSOR FOR SELECT 1;\nCLUSTER cloud_message_links;\n" + blk, 1)), True),
              ('the timing call with a statement passed to call_as', lambda: timing_static(tt.replace(
                  "pg_temp.call_as(NULL, format('SELECT to_jsonb(public.assign_member_addon", "pg_temp.call_as(NULL, format('CLUSTER public.cloud_message_links; SELECT to_jsonb(public.assign_member_addon", 1)), True),
              ('the timing call with an UPDATE of a listed table passed to call_as', lambda: timing_static(tt.replace(
                  "pg_temp.call_as(NULL, format('SELECT to_jsonb(public.assign_member_addon", "pg_temp.call_as(NULL, format('UPDATE public.cloud_release_switches SET enabled = true; SELECT to_jsonb(public.assign_member_addon", 1)), True),
              ('the timing call with a cursor declared inside the DO block', lambda: timing_static(tt.replace(
                  'DO $timing4271sw$\nDECLARE\n', 'DO $timing4271sw$\nDECLARE\n  c CURSOR FOR SELECT 1;\n', 1)), True),
              ('the timing call with a non-literal passed to call_as', lambda: timing_static(tt.replace(
                  "pg_temp.call_as(NULL, format('SELECT to_jsonb(public.assign_member_addon", "pg_temp.call_as(NULL, v_q || format('SELECT to_jsonb(public.assign_member_addon", 1)), True),
              ('the timing call without its outer RAISE', lambda: timing_static(tt.replace(TIMING_END, "END\n$timing4271sw$;\n")), True),
              ('the timing call with its outer RAISE made conditional', lambda: timing_static(
                  tt.replace(TIMING_END, "  IF r ? 'never' THEN\n" + TIMING_END.replace('\nEND\n', '\n  END IF;\nEND\n'))), True),
              ('the timing call with an early return before its outer RAISE', lambda: timing_static(
                  tt.replace(TIMING_END, "  IF r ? 'skip' THEN RETURN; END IF;\n" + TIMING_END)), True)]
    fx = harness_files()[f'{REL}/harness-sw-fixtures.sql']
    SORTAT_PL = ("CREATE FUNCTION pg_temp.sw_sortat(p_lbl text) RETURNS timestamptz LANGUAGE plpgsql VOLATILE AS $h$\nBEGIN\n"
                 "  RETURN (SELECT l.sort_at FROM public.cloud_message_links l WHERE l.id = pg_temp.f('L:' || p_lbl));\nEND $h$;\n")
    SORTAT_SQL = ("CREATE FUNCTION pg_temp.sw_sortat(p_lbl text) RETURNS timestamptz LANGUAGE sql VOLATILE AS $h$\n"
                  "  SELECT l.sort_at FROM public.cloud_message_links l WHERE l.id = pg_temp.f('L:' || p_lbl)\n$h$;\n")
    assert fx.count(SORTAT_PL) == 1, 'the planted sw_sortat text is not once in the fixtures call'

    def plant(extra):
        return fx.replace(SORTAT_PL, SORTAT_PL + extra, 1)
    cases += [('the fixtures call as generated (sql-helper rule)', lambda: sql_helper_static(fx), False),
              ('the fixtures call with sw_sortat back in LANGUAGE sql', lambda: sql_helper_static(fx.replace(SORTAT_PL, SORTAT_SQL, 1)), True),
              ('a sql helper naming a column 20261220100000 adds', lambda: sql_helper_static(plant(
                  'CREATE FUNCTION pg_temp.x() RETURNS int LANGUAGE sql AS $x$ SELECT count(*)::int FROM public.mcp_connections c WHERE c.message_text_days_max IS NULL $x$;\n')), True),
              ('a sql helper calling a function 20261220100000 adds', lambda: sql_helper_static(plant(
                  "CREATE FUNCTION pg_temp.x() RETURNS int LANGUAGE sql AS $x$ SELECT public._mcp_scope_rank('deal') $x$;\n")), True),
              ('a sql helper with LANGUAGE after its body naming sort_at', lambda: sql_helper_static(plant(
                  'CREATE OR REPLACE FUNCTION pg_temp.x() RETURNS timestamptz AS $$ SELECT max(sort_at) FROM public.cloud_message_links $$ LANGUAGE sql;\n')), True),
              ('a sql helper naming sort_at only in a string and a comment', lambda: sql_helper_static(plant(
                  "CREATE FUNCTION pg_temp.x() RETURNS text LANGUAGE sql AS $x$ SELECT 'sort_at' -- sort_at\n $x$;\n")), False),
              ('the rule with sort_at missing from the added-name list', lambda: sql_helper_static(fx, added_names() - {'sort_at'}), True),
              ('a sql helper naming a table a migration in the range creates', lambda: sql_helper_static(plant(
                  'CREATE FUNCTION pg_temp.x() RETURNS bigint LANGUAGE sql AS $x$ SELECT count(*) FROM public.zz_added_4271 z $x$;\n'),
                  added_names() | {n for k, n in _created("-- it's planted\nCREATE TABLE IF NOT EXISTS public.zz_added_4271 (id int);\n") if k == 'table'}), True)]
    ct = harness_files()[f'{REL}/harness-sw-controls.sql']
    assert ct.count("jsonb_agg('applied'::text)") == 2, 'the cast jsonb_agg text is not twice in the controls call'
    u = lambda extra: (lambda: untyped_static(ct + extra))
    cases += [('the controls call as generated (untyped-literal rule)', u(''), False),
              ('the controls call with the jsonb_agg cast dropped', lambda: untyped_static(ct.replace("jsonb_agg('applied'::text)", "jsonb_agg('applied')", 1)), True),
              ('a planted to_jsonb of an untyped literal', u("SELECT to_jsonb('x');\n"), True),
              ('a planted array_agg of an untyped literal', u("SELECT array_agg('x') FROM generate_series(1, 2);\n"), True),
              ('a planted jsonb compared with an untyped JSON array', u('SELECT v = \'["a"]\' FROM t;\n'), True),
              ('a planted untyped JSON object compared on the left', u('SELECT \'{"a": 1}\' = v FROM t;\n'), True),
              ('a planted IS DISTINCT FROM an untyped JSON array', u("SELECT v IS DISTINCT FROM '[]' FROM t;\n"), True),
              ('a text comparison with a plain literal', u("SELECT x ->> 'ok' = 'true' FROM t;\n"), False),
              ('an assignment of an untyped JSON literal', u("DO $d$ DECLARE v jsonb; BEGIN v := '[]'; END $d$;\n"), False),
              ('an untyped polymorphic call only in a comment', u("-- jsonb_agg('x')\nSELECT 1;\n"), False)]
    assert fn_statement(WRITER_FILE, 'cloud_upsert_messages', WRITER_MD5)[2].count(TWICE) == 2, 'the planted twice-text is not twice in the base'
    # X3: the reader's base and patches stop the generator as the writer's do; the row query binds every plpgsql name
    rsrc = rd(READER_FILE)
    hx = _mod('harness_x3.py')
    nb = reader()[4]

    def x3_distinct():
        bodies = [nb] + [m[1] for m in x3_mutants().values()]
        assert len(set(bodies)) == len(bodies), 'an X3 mutant equals the build or another mutant'
    cases += [('X3: the reader, migration, rollback and mutants as they are', lambda: (reader(), x3_migration(), x3_rollback(), x3_distinct()), False),
              ('X3: a reader base with one character changed', lambda: reader(rsrc.replace("'kind', 'keepr.list_deal_messages'", "'kind', 'keepr.list_deal_messageS'", 1)), True),
              ('X3: a reader patch whose text is absent', lambda: reader(None, [(P_RK[0] + 'x', 'y', 'absent')]), True),
              ('X3: a reader patch whose text matches twice', lambda: reader(None, [("jsonb_build_object(", 'y', 'twice')]), True),
              ('X3: the row query of the build binds every plpgsql name', lambda: hx.row_query(nb), False),
              ('X3: every text verdict reads CAUGHT, MISSED and NO RESULT on its sample answers', lambda: _verdicts_ok(hx), False),
              ('X3: a text verdict that matches any answer', lambda: _verdicts_ok(hx, {k: (f, 'prefix', '') for k, (f, _, _) in hx.text_verdicts(_ns()).items()}), True),
              ('X3: a text verdict keyed on a LIKE-style partial text', lambda: _verdicts_ok(hx, {**hx.text_verdicts(_ns()), 'DBPOST_vs_migration_no_not_null': ('v_res', 'prefix', 'P0001 POST-CHECK')}), True),
              ('X3: every generated text passes the "char" concat rule', lambda: [char_concat_static(x, k) for k, x in files().items() if k.endswith('.sql')], False),
              ('X3: the line that stopped the 2026-12-20 sitting (provolatile concatenated)', lambda: char_concat_static(
                  "  IF (SELECT md5(p.prosrc) || ':' || p.prosecdef::text || ':' || p.provolatile || ':' || pg_catalog.pg_get_userbyid(p.proowner)\n"), True),
              ('X3: a "char" column first, then ||', lambda: char_concat_static("SELECT t.tgenabled || 'x' FROM pg_catalog.pg_trigger t;\n"), True),
              ('X3: a "char" column cast before ||', lambda: char_concat_static("SELECT p.provolatile::text || ':' || c.relkind :: text FROM t;\n"), False),
              ('X3: a "char" column compared with a literal, not concatenated', lambda: char_concat_static("SELECT 1 WHERE t.tgenabled = 'O';\n"), False),
              ('X3: a "char" column concatenated only in a comment', lambda: char_concat_static("-- x || p.provolatile\nSELECT 1;\n"), False),
              ('X3: no harness temp object under a switched role, in every X3 call', lambda: [hx.role_static(x, k) for k, x in files().items() if '/harness-x3-' in k], False),
              ('X3: the explain line that stopped the second sitting (pg_temp.f under mcp_reader)', lambda: hx.role_static(
                  "    EXECUTE 'SET LOCAL ROLE mcp_reader';\n    EXECUTE format('EXPLAIN %L', pg_temp.f('A')) INTO j;\n    EXECUTE 'RESET ROLE';\n"), True),
              ('X3: a temp table read under a switched role', lambda: hx.role_static("SET LOCAL ROLE mcp_reader;\nSELECT v FROM sw_fx;\nRESET ROLE;\n"), True),
              ('X3: a call_as query that names a pg_temp helper', lambda: hx.role_static(
                  "x := pg_temp.call_as(v_a, format('SELECT pg_temp.f(%L)', 'A'), 'authenticated');\n"), True),
              ('X3: a temp helper read before the switch, its value used after', lambda: hx.role_static(
                  "v := pg_temp.f('A');\n    EXECUTE 'SET LOCAL ROLE mcp_reader';\n    EXECUTE format('EXPLAIN %L', v) INTO j;\n    EXECUTE 'RESET ROLE';\n"), False),
              ('X3: a row query naming an unbound plpgsql variable', lambda: hx.row_query(nb.replace(
                  'AND v_hidden IS NOT TRUE /*HIDE:lm_rows*/', 'AND v_st IS NOT NULL AND v_hidden IS NOT TRUE /*HIDE:lm_rows*/', 1)), True)]
    # DW-4 teardown scope rule: every DELETE names the fixture's own id variable in its WHERE
    hm = harness_mod()
    td = files()[f'{REL}/two-session/dw4-teardown.sql']
    LOGDEL = 'DELETE FROM public.billing_change_log c WHERE c.organization_id = v_o;'
    assert td.count(LOGDEL) == 1, 'the planted billing_change_log DELETE is not once in the teardown'
    tdr = lambda x: (lambda: (lambda p: (_ for _ in ()).throw(AssertionError(p)) if p else None)(hm.teardown_delete_problems(x)))
    cases += [('DW-4: the teardown as generated (every DELETE scoped)', tdr(td), False),
              ('DW-4: the teardown with an unscoped DELETE (WHERE true, the SR mutation)', tdr(td.replace(LOGDEL, 'DELETE FROM public.billing_change_log c WHERE true;')), True),
              ('DW-4: the teardown with a DELETE widened by OR', tdr(td.replace(LOGDEL, 'DELETE FROM public.billing_change_log c WHERE c.organization_id = v_o OR true;')), True),
              ('DW-4: the teardown with a DELETE and no WHERE', tdr(td.replace(LOGDEL, 'DELETE FROM public.billing_change_log c;')), True),
              ('DW-4: the teardown with v_o only in a trailing comment', tdr(td.replace(LOGDEL, 'DELETE FROM public.billing_change_log c WHERE true; -- c.organization_id = v_o')), True)]
    if green_ok:  # the negative control: one case expects the wrong verdict, so the selftest must fail
        cases[2] = cases[2][:2] + (False,)
    wrong = 0
    for name, fn, want_stop in cases:
        try:
            fn()
            stopped, why = False, 'ran'
        except AssertionError as e:
            stopped, why = True, str(e.args[0][:2] if e.args and isinstance(e.args[0], tuple) else e)[:100]
        ok = stopped == want_stop
        wrong += not ok
        print(f"{'ok ' if ok else 'BAD'} {name}: {'stopped ' + why if stopped else 'ran'}")
    print('selftest: ' + ('OK' if not wrong else f'{wrong} misjudged'))
    return 1 if wrong else 0


if __name__ == '__main__':
    mode = sys.argv[1:2]
    if mode == ['write']:
        for p, t in files().items():
            os.makedirs(os.path.dirname(os.path.join(REPO, p)), exist_ok=True)
            open(os.path.join(REPO, p), 'w', encoding='utf-8', newline='').write(t)
            print('written', p, len(t))
        for v in APPLY:  # after the migration files above are written
            open(os.path.join(HERE, f'apply-{v}.sql'), 'wb').write(apply_bytes(v))
            print('written', f'{REL}/apply-{v}.sql')
    elif mode == ['check']:
        argv = sys.argv[2:]
        arg = lambda k: argv[argv.index(k) + 1] if k in argv else None
        bad = [p for p, t in files().items() if not os.path.exists(os.path.join(REPO, p)) or rd(p) != t]
        probs = apply_check(arg('--mig-dir'), arg('--apply-dir'))
        print('check: ' + ('OK' if not bad and not probs else 'differs: ' + ', '.join(bad) + '\n' + '\n'.join(probs)))
        sys.exit(1 if bad or probs else 0)
    elif mode == ['selftest']:
        sys.exit(selftest('--control-green-ok' in sys.argv))
    elif mode == ['md5']:
        _, _, body, _, new_body = writer()
        print('cloud_upsert_messages old', body and md5(body), 'new', md5(new_body))
        print(TRG_FN, md5(TRG_BODY))
        print(READER, 'old', md5(reader()[2]), 'new', md5(reader()[4]))
        for k, (kind, st, w) in x3_mutants().items():
            print('x3 mutant', k, kind, md5(st) if kind == 'migration' else w)
        for k, (kind, st, bd) in mutant_statements().items():
            print('mutant', k, kind, md5(bd) if bd is not None else '-')
    else:
        print(__doc__)
        sys.exit(2)
