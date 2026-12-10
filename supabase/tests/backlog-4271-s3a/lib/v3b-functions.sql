-- ============================================================================ new: how far past now() a message time may lie (no API role)
CREATE OR REPLACE FUNCTION public._cloud_scope_future_skew() RETURNS interval
LANGUAGE sql IMMUTABLE SECURITY INVOKER SET search_path = '' AS $f$
  -- a sender's clock or time zone that is wrong by up to a day; a later message time is refused by the writer and aged
  -- out by the erase job, so no stored time escapes the window
  SELECT interval '1 day'
$f$;
REVOKE ALL ON FUNCTION public._cloud_scope_future_skew() FROM PUBLIC, anon, authenticated, service_role;

-- ============================================================================ new: which erase arm a level-all message falls under (no API role)
CREATE OR REPLACE FUNCTION public._cloud_scope_arm(p_scope text, p_text_days integer, p_email_days integer, p_lowered_at timestamptz,
                                                   p_kind text, p_when timestamptz, p_written_at timestamptz) RETURNS text
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $f$
  -- 'aged': at level 'all', the message time is unknown, later than now() plus the skew, or older than its channel's window; 'lowered': the level is no
  -- longer 'all' and the message was written before the lower; else NULL (kept)
  SELECT CASE
    WHEN p_scope = 'all'
         AND (p_when IS NULL OR p_when > now() + public._cloud_scope_future_skew()                                   /*ARM:future*/
              OR p_when < now() - make_interval(days => CASE p_kind WHEN 'text' THEN p_text_days ELSE p_email_days END)) THEN 'aged'   /*ARM:aged*/
    WHEN p_scope IS DISTINCT FROM 'all' AND p_written_at < p_lowered_at THEN 'lowered'                                             /*ARM:lowered*/
  END
$f$;
REVOKE ALL ON FUNCTION public._cloud_scope_arm(text, integer, integer, timestamptz, text, timestamptz, timestamptz) FROM PUBLIC, anon, authenticated, service_role;

-- ============================================================================ new: the deal-less writer (the signed-in owner, level 'all')
CREATE OR REPLACE FUNCTION public.cloud_upsert_scope_messages(p_expected_user_id uuid, p_source_install_id uuid, p_rows jsonb)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $f$
DECLARE v_uid uuid := auth.uid(); s record; r jsonb; i integer := 0; out jsonb := '[]'::jsonb;
        v_kind text; v_bad text; v_reason text; v_when timestamptz; v_rej text[] := '{}'; v_field text[] := '{}';
        v_body text; v_trunc boolean; cur record; v_ver bigint; v_status text; v_new record;
BEGIN
  IF v_uid IS NULL THEN RETURN jsonb_build_object('ok', false, 'error', 'not_entitled'); END IF;
  IF p_expected_user_id IS DISTINCT FROM v_uid THEN RETURN jsonb_build_object('ok', false, 'error', 'wrong_account'); END IF;   /*WHO:scope_messages*/
  SELECT x.message_scope, x.scope_text_days, x.scope_email_days, x.scope_raised_at INTO s
    FROM public.cloud_autosave_settings x WHERE x.user_id = v_uid FOR SHARE;                  /*SCOPEW:settings*/
  IF public.cloud_autosave_entitled() IS NOT TRUE THEN                                       /*ENTITLED:scope_messages*/
    RETURN jsonb_build_object('ok', false, 'error', 'not_entitled');
  END IF;
  IF public._cloud_install_removed(v_uid, p_source_install_id) THEN                       /*GATE:install:scope_messages*/
    RETURN jsonb_build_object('ok', false, 'error', 'install_removed');
  END IF;
  IF public._cloud_install_inactive(v_uid, p_source_install_id) THEN                         /*GATE:active:scope_messages*/
    RETURN jsonb_build_object('ok', false, 'error', 'computer_not_active');
  END IF;
  IF coalesce((SELECT w.messages_upload AND w.messages_all FROM public.cloud_release_switches w WHERE w.id), false) IS NOT TRUE THEN   /*GATE:upload:scope_messages*/
    RETURN jsonb_build_object('ok', false, 'error', 'feature_off');
  END IF;
  IF s.message_scope IS DISTINCT FROM 'all' THEN                                              /*SCOPEW:level*/
    RETURN jsonb_build_object('ok', false, 'error', 'level_not_allowed');
  END IF;
  IF jsonb_typeof(p_rows) IS DISTINCT FROM 'array' THEN RETURN jsonb_build_object('ok', false, 'error', 'invalid_input'); END IF;
  IF jsonb_array_length(p_rows) > 500 THEN RETURN jsonb_build_object('ok', false, 'error', 'batch_too_large'); END IF;   /*CAP:rows:scope_messages*/
  IF octet_length(p_rows::text) > 16777216 THEN RETURN jsonb_build_object('ok', false, 'error', 'batch_too_large'); END IF;   /*CAP:bytes:scope_messages*/
  FOR r IN SELECT value FROM jsonb_array_elements(p_rows) LOOP
    IF jsonb_typeof(r) IS DISTINCT FROM 'object'
       OR jsonb_typeof(r -> 'local_id') IS DISTINCT FROM 'string' OR (length(r ->> 'local_id') BETWEEN 1 AND 200) IS NOT TRUE
       OR ((r ->> 'content_hash') ~ '^[0-9a-f]{64}$') IS NOT TRUE
       OR (r ->> 'channel_kind') IN ('email', 'text') IS NOT TRUE
       OR (r ? 'base_version' AND jsonb_typeof(r -> 'base_version') <> 'null'
           AND (jsonb_typeof(r -> 'base_version') <> 'number' OR NOT pg_input_is_valid(r ->> 'base_version', 'bigint'))) THEN
      RETURN jsonb_build_object('ok', false, 'error', 'invalid_input', 'detail', jsonb_build_object('index', i));
    END IF;
    i := i + 1;
  END LOOP;
  -- per row, before any write: a refusal reason or '' (accepted). Owner and computer come from the caller, never the row;
  -- the window from the stored level, never the row.
  FOR r IN SELECT value FROM jsonb_array_elements(p_rows) LOOP
    v_kind := r ->> 'channel_kind'; v_reason := NULL;
    v_bad := public._cloud_bad_field(r, ARRAY['sent_at', 'received_at'], ARRAY[]::text[], ARRAY[]::text[], ARRAY[]::text[]);
    IF v_bad IS NULL AND r ->> 'channel' IS NOT NULL AND (r ->> 'channel') NOT IN ('email', 'sms', 'imessage') THEN v_bad := 'channel'; END IF;
    IF v_bad IS NOT NULL THEN
      v_reason := 'invalid_value';                                                            /*SCOPEW:values*/
    ELSIF v_kind = 'text' AND r ->> 'thread_key' IS NULL THEN
      v_reason := 'thread_key_required';
    ELSE
      v_when := coalesce((r ->> 'sent_at')::timestamptz, (r ->> 'received_at')::timestamptz);
      IF v_when IS NULL THEN
        v_reason := 'no_date';                                                                /*SCOPEW:no_date*/
      ELSIF v_when > now() + public._cloud_scope_future_skew() THEN
        v_reason := 'future_date';                                                            /*SCOPEW:future*/
      ELSIF v_when < now() - make_interval(days => CASE v_kind WHEN 'text' THEN s.scope_text_days ELSE s.scope_email_days END) THEN
        v_reason := 'outside_window';                                                         /*SCOPEW:window*/
      END IF;
    END IF;
    v_rej := v_rej || coalesce(v_reason, ''); v_field := v_field || coalesce(v_bad, '');
  END LOOP;
  -- the accepted messages in key order (owner, install, kind, local_message_id): the missing rows are inserted in that
  -- order at version 1 (the deal writer's unused-row delete takes only version 0), then every accepted message of the call
  -- is locked in that order; the settings row is locked first, above
  INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, thread_key, scope_reason, version)
  SELECT v_uid, p_source_install_id, k.kind, k.local_id, k.thread_key, 'none', 1                 /*SCOPEW:version1*/
    FROM (SELECT DISTINCT ON (e.value ->> 'channel_kind', e.value ->> 'local_id')
                 e.value ->> 'channel_kind' AS kind, e.value ->> 'local_id' AS local_id, e.value ->> 'thread_key' AS thread_key
            FROM jsonb_array_elements(p_rows) WITH ORDINALITY e(value, n)
           WHERE v_rej[e.n] = ''
           ORDER BY e.value ->> 'channel_kind', e.value ->> 'local_id') k
   ORDER BY k.kind, k.local_id
  ON CONFLICT (owner_user_id, source_install_id, channel_kind, local_message_id) DO NOTHING;     /*SCOPEW:keyorder_insert*/
  PERFORM 1 FROM public.cloud_messages m
   WHERE m.owner_user_id = v_uid AND m.source_install_id = p_source_install_id                /*OWNER:scope_messages*/
     AND (m.channel_kind, m.local_message_id) IN (SELECT e.value ->> 'channel_kind', e.value ->> 'local_id'
                                                    FROM jsonb_array_elements(p_rows) WITH ORDINALITY e(value, n) WHERE v_rej[e.n] = '')
   ORDER BY m.channel_kind, m.local_message_id
   FOR UPDATE;                                                                                    /*SCOPEW:keyorder_lock*/
  i := 0;
  FOR r IN SELECT value FROM jsonb_array_elements(p_rows) LOOP
    i := i + 1;
    IF v_rej[i] <> '' THEN
      out := out || jsonb_strip_nulls(jsonb_build_object('local_id', r ->> 'local_id', 'channel_kind', r ->> 'channel_kind', 'status', 'rejected',
                                                         'reason', v_rej[i], 'field', nullif(v_field[i], '')));
      CONTINUE;
    END IF;
    v_kind := r ->> 'channel_kind';
    SELECT m.id, m.scope_reason, m.removed_at, m.scope_written_at, m.scope_version, m.scope_content_hash, m.body_truncated INTO cur
      FROM public.cloud_messages m
     WHERE m.owner_user_id = v_uid AND m.source_install_id = p_source_install_id
       AND m.channel_kind = v_kind AND m.local_message_id = r ->> 'local_id';
    IF cur.id IS NULL THEN                                                                    /*SCOPEW:vanished*/
      -- deleted and committed by another transaction after this call's insert found it: insert it again and lock it
      -- (as the deal writer does per row); a row still missing is refused with a reason the desktop retries
      INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, thread_key, scope_reason, version)
      VALUES (v_uid, p_source_install_id, v_kind, r ->> 'local_id', r ->> 'thread_key', 'none', 1)
      ON CONFLICT (owner_user_id, source_install_id, channel_kind, local_message_id) DO NOTHING;
      SELECT m.id, m.scope_reason, m.removed_at, m.scope_written_at, m.scope_version, m.scope_content_hash, m.body_truncated INTO cur
        FROM public.cloud_messages m
       WHERE m.owner_user_id = v_uid AND m.source_install_id = p_source_install_id
         AND m.channel_kind = v_kind AND m.local_message_id = r ->> 'local_id'
       FOR UPDATE;                                                                              /*SCOPEW:relock*/
    END IF;
    IF cur.id IS NULL THEN
      out := out || jsonb_build_object('local_id', r ->> 'local_id', 'channel_kind', v_kind, 'status', 'rejected', 'reason', 'retry');
      CONTINUE;
    END IF;
    -- A row counts as held only while it is live at 'all' and was written after the latest raise; any other row (new,
    -- deal-only, erased, or stale from before a lower and a new raise) is applied and restamped.
    v_ver := CASE WHEN cur.scope_reason = 'all' AND cur.removed_at IS NULL AND cur.scope_written_at >= s.scope_raised_at
                  THEN cur.scope_version ELSE 0 END;                                            /*SCOPEW:stale*/
    v_status := public._cloud_row_status(v_ver, NULL, cur.scope_content_hash, r ->> 'content_hash', (r ->> 'base_version')::bigint);
    IF v_status = 'applied' THEN
      v_body := r ->> 'body_text'; v_trunc := false;
      IF char_length(v_body) > 1000000 THEN v_body := left(v_body, 1000000); v_trunc := true; END IF;   /*SCOPEW:truncate*/
      UPDATE public.cloud_messages m SET
        channel = r ->> 'channel', direction = r ->> 'direction',
        subject = r ->> 'subject', body_text = v_body, body_truncated = v_trunc,
        participants = CASE WHEN jsonb_typeof(r -> 'participants') = 'null' THEN NULL ELSE r -> 'participants' END,
        thread_key = r ->> 'thread_key',
        sent_at = (r ->> 'sent_at')::timestamptz, received_at = (r ->> 'received_at')::timestamptz,
        scope_reason = 'all', scope_content_hash = r ->> 'content_hash', scope_version = m.scope_version + 1,
        scope_written_at = now(), version = m.version + 1, updated_at = now(), removed_at = NULL   /*SCOPEW:write*/
       WHERE m.id = cur.id AND m.owner_user_id = v_uid
      RETURNING m.scope_version, m.scope_content_hash, m.body_truncated INTO v_new;
      out := out || jsonb_build_object('local_id', r ->> 'local_id', 'channel_kind', v_kind, 'cloud_id', cur.id, 'version', v_new.scope_version,
                                       'content_hash', v_new.scope_content_hash, 'status', v_status, 'body_truncated', v_new.body_truncated);
    ELSE
      out := out || jsonb_build_object('local_id', r ->> 'local_id', 'channel_kind', v_kind, 'cloud_id', cur.id, 'version', cur.scope_version,
                                       'content_hash', cur.scope_content_hash, 'status', v_status, 'body_truncated', cur.body_truncated);
    END IF;
  END LOOP;
  -- no answer names a stored row without its id: such a call fails whole
  IF EXISTS (SELECT 1 FROM jsonb_array_elements(out) e
              WHERE e ->> 'status' <> 'rejected' AND (e ->> 'cloud_id' IS NULL OR e ->> 'version' IS NULL)) THEN   /*SCOPEW:invariant*/
    RAISE EXCEPTION 'cloud_upsert_scope_messages: a result without its stored row' USING ERRCODE = 'XX000';
  END IF;
  RETURN jsonb_build_object('ok', true, 'results', out);
END $f$;
REVOKE ALL ON FUNCTION public.cloud_upsert_scope_messages(uuid, uuid, jsonb) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.cloud_upsert_scope_messages(uuid, uuid, jsonb) TO authenticated;

@@REPLACED@@
-- ============================================================================ new: the erase job's scope round, owners (service_role)
CREATE OR REPLACE FUNCTION public.cloud_scope_erase_owners(p_run_id uuid, p_dry_run boolean)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $f$
DECLARE v_mode text; v_ended timestamptz; v_owners uuid[];
BEGIN
  IF auth.role() IS DISTINCT FROM 'service_role' THEN                                            /*CALLER:scope_erase_owners*/
    RAISE EXCEPTION 'service_role only' USING ERRCODE = '42501';
  END IF;
  SELECT r.mode, r.ended_at INTO v_mode, v_ended FROM public.cloud_blob_erase_runs r WHERE r.id = p_run_id;
  IF NOT FOUND OR p_dry_run IS NULL OR v_ended IS NULL                                           /*SCOPEO:run*/
     OR v_mode IS DISTINCT FROM (CASE WHEN p_dry_run THEN 'dry_run' ELSE 'live' END) THEN
    RAISE EXCEPTION 'cloud_scope_erase_owners: no finished run of this mode' USING ERRCODE = '22023';
  END IF;
  -- the scope round started on this live run (read by _cloud_erase_job_live): this function's only write
  IF NOT p_dry_run THEN
    UPDATE public.cloud_blob_erase_runs r SET scope_step_at = now() WHERE r.id = p_run_id;      /*SCOPEO:step*/
  END IF;
  SELECT coalesce(array_agg(o.owner_user_id ORDER BY o.owner_user_id), '{}') INTO v_owners FROM (
    SELECT DISTINCT m.owner_user_id
      FROM public.cloud_messages m JOIN public.cloud_autosave_settings s ON s.user_id = m.owner_user_id
     WHERE m.scope_reason = 'all' AND m.removed_at IS NULL
       AND public._cloud_scope_arm(s.message_scope, s.scope_text_days, s.scope_email_days, s.scope_lowered_at,
                                   m.channel_kind, coalesce(m.sent_at, m.received_at), m.scope_written_at) IS NOT NULL   /*SCOPEO:candidates*/
     ORDER BY m.owner_user_id LIMIT 201) o;
  RETURN jsonb_build_object('ok', true, 'owners', to_jsonb(v_owners[1:200]), 'more', cardinality(v_owners) > 200);
END $f$;
REVOKE ALL ON FUNCTION public.cloud_scope_erase_owners(uuid, boolean) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.cloud_scope_erase_owners(uuid, boolean) TO service_role;

-- ============================================================================ new: the erase job's scope round, one owner (service_role)
CREATE OR REPLACE FUNCTION public.cloud_scope_erase(p_run_id uuid, p_owner uuid, p_dry_run boolean, p_limit integer DEFAULT 1000)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $f$
DECLARE v_mode text; v_ended timestamptz; s record; v_cap bigint := public._cloud_off_inline_max_bytes();
        v_lim integer := least(greatest(coalesce(p_limit, 1000), 1), 5000); v_ids uuid[] := '{}'; v_aged bigint := 0;
        v_lowered bigint := 0; v_fence uuid[]; v_fenced integer := 0;
BEGIN
  IF auth.role() IS DISTINCT FROM 'service_role' THEN                                            /*CALLER:scope_erase*/
    RAISE EXCEPTION 'service_role only' USING ERRCODE = '42501';
  END IF;
  SELECT r.mode, r.ended_at INTO v_mode, v_ended FROM public.cloud_blob_erase_runs r WHERE r.id = p_run_id;
  IF NOT FOUND OR p_dry_run IS NULL OR v_ended IS NULL OR p_owner IS NULL                        /*SCOPEE:run*/
     OR v_mode IS DISTINCT FROM (CASE WHEN p_dry_run THEN 'dry_run' ELSE 'live' END) THEN
    RAISE EXCEPTION 'cloud_scope_erase: no finished run of this mode' USING ERRCODE = '22023';
  END IF;
  -- the owner's settings row first; a live call skips an owner whose row a setter or turn-off holds
  IF p_dry_run THEN
    SELECT x.message_scope, x.scope_text_days, x.scope_email_days, x.scope_lowered_at INTO s
      FROM public.cloud_autosave_settings x WHERE x.user_id = p_owner;
  ELSE
    SELECT x.message_scope, x.scope_text_days, x.scope_email_days, x.scope_lowered_at INTO s
      FROM public.cloud_autosave_settings x WHERE x.user_id = p_owner FOR SHARE SKIP LOCKED;  /*SCOPEE:settings_lock*/
  END IF;
  IF NOT FOUND THEN
    RETURN jsonb_build_object('ok', true, 'aged', 0, 'lowered', 0, 'fenced', 0, 'more', false,
      'state', CASE WHEN EXISTS (SELECT 1 FROM public.cloud_autosave_settings x WHERE x.user_id = p_owner) THEN 'skipped' ELSE 'none' END);
  END IF;
  IF p_dry_run THEN
    SELECT count(*) FILTER (WHERE a.arm = 'aged'), count(*) FILTER (WHERE a.arm = 'lowered') INTO v_aged, v_lowered
      FROM (SELECT public._cloud_scope_arm(s.message_scope, s.scope_text_days, s.scope_email_days, s.scope_lowered_at,
                                           m.channel_kind, coalesce(m.sent_at, m.received_at), m.scope_written_at) AS arm
              FROM public.cloud_messages m
             WHERE m.owner_user_id = p_owner AND m.scope_reason = 'all' AND m.removed_at IS NULL) a;
    RETURN jsonb_build_object('ok', true, 'state', 'dry_run', 'aged', v_aged, 'lowered', v_lowered, 'fenced', 0, 'more', false);
  END IF;
  -- one batch in key order: at most v_lim rows and, past the first row, at most v_cap stored body bytes
  SELECT coalesce(array_agg(w.id ORDER BY w.n), '{}') INTO v_ids FROM (
    SELECT l.id, row_number() OVER (ORDER BY l.k1, l.k2, l.k3) AS n, sum(l.b) OVER (ORDER BY l.k1, l.k2, l.k3) AS run
      FROM (SELECT m.id, m.source_install_id AS k1, m.channel_kind AS k2, m.local_message_id AS k3,
                   coalesce(pg_column_size(m.body_text), 0) AS b
              FROM public.cloud_messages m
             WHERE m.owner_user_id = p_owner AND m.scope_reason = 'all' AND m.removed_at IS NULL   /*OWNER:scope_erase*/
               AND public._cloud_scope_arm(s.message_scope, s.scope_text_days, s.scope_email_days, s.scope_lowered_at,
                                           m.channel_kind, coalesce(m.sent_at, m.received_at), m.scope_written_at) IS NOT NULL
             ORDER BY m.source_install_id, m.channel_kind, m.local_message_id
             LIMIT v_lim FOR UPDATE SKIP LOCKED) l) w
   WHERE w.n = 1 OR w.run <= v_cap;                                                              /*SCOPEE:batch*/
  -- the arm is read again in the write: a row re-sent or re-dated since the selection is kept
  WITH u AS (
    UPDATE public.cloud_messages m SET scope_reason = 'none', scope_content_hash = NULL, updated_at = now()
     WHERE m.id = ANY (v_ids) AND m.owner_user_id = p_owner AND m.scope_reason = 'all' AND m.removed_at IS NULL
       AND public._cloud_scope_arm(s.message_scope, s.scope_text_days, s.scope_email_days, s.scope_lowered_at,
                                   m.channel_kind, coalesce(m.sent_at, m.received_at), m.scope_written_at) IS NOT NULL   /*SCOPEE:recheck*/
    RETURNING m.id, public._cloud_scope_arm(s.message_scope, s.scope_text_days, s.scope_email_days, s.scope_lowered_at,
                                            m.channel_kind, coalesce(m.sent_at, m.received_at), m.scope_written_at) AS arm)
  SELECT coalesce(array_agg(u.id), '{}'), count(*) FILTER (WHERE u.arm = 'aged'), count(*) FILTER (WHERE u.arm = 'lowered')
    INTO v_ids, v_aged, v_lowered FROM u;
  -- the orphan rule: a message no live deal link holds goes, with its files; one a deal link holds stays as a deal message
  v_fence := public._cloud_message_orphans(p_owner, v_ids);                                     /*SCOPEE:orphans*/
  v_fenced := public._cloud_fence_unreferenced(p_owner, v_fence);                               /*SCOPEE:fence*/
  RETURN jsonb_build_object('ok', true, 'state', 'erased', 'aged', v_aged, 'lowered', v_lowered, 'fenced', coalesce(v_fenced, 0),
    'more', EXISTS (SELECT 1 FROM public.cloud_messages m
                     WHERE m.owner_user_id = p_owner AND m.scope_reason = 'all' AND m.removed_at IS NULL
                       AND public._cloud_scope_arm(s.message_scope, s.scope_text_days, s.scope_email_days, s.scope_lowered_at,
                                                   m.channel_kind, coalesce(m.sent_at, m.received_at), m.scope_written_at) IS NOT NULL));
END $f$;
REVOKE ALL ON FUNCTION public.cloud_scope_erase(uuid, uuid, boolean, integer) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.cloud_scope_erase(uuid, uuid, boolean, integer) TO service_role;
