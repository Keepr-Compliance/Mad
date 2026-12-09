-- ============================================================================ constants and readers (no API role)
CREATE OR REPLACE FUNCTION public._cloud_off_inline_max_bytes() RETURNS bigint
LANGUAGE sql IMMUTABLE SECURITY INVOKER SET search_path = '' AS $f$
  SELECT @@THRESHOLD_BYTES@@
$f$;
REVOKE ALL ON FUNCTION public._cloud_off_inline_max_bytes() FROM PUBLIC, anon, authenticated, service_role;

CREATE OR REPLACE FUNCTION public._cloud_off_inline_max_rows() RETURNS bigint
LANGUAGE sql IMMUTABLE SECURITY INVOKER SET search_path = '' AS $f$
  SELECT @@THRESHOLD_ROWS@@
$f$;
REVOKE ALL ON FUNCTION public._cloud_off_inline_max_rows() FROM PUBLIC, anon, authenticated, service_role;

CREATE OR REPLACE FUNCTION public._cloud_scope_notice_current() RETURNS integer
LANGUAGE sql IMMUTABLE SECURITY INVOKER SET search_path = '' AS $f$
  SELECT 1
$f$;
REVOKE ALL ON FUNCTION public._cloud_scope_notice_current() FROM PUBLIC, anon, authenticated, service_role;

CREATE OR REPLACE FUNCTION public._cloud_erase_job_live() RETURNS boolean
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $f$
  -- A live erase run that ended in the last two hours and whose scope round started (scope_step_at set). It shows
  -- that the round started on a live run; it does not show that the round's work succeeded.
  SELECT EXISTS (SELECT 1 FROM public.cloud_blob_erase_runs r
                  WHERE r.mode = 'live' AND r.outcome IN ('ok', 'partial')
                    AND r.ended_at > now() - interval '2 hours'
                    AND r.scope_step_at IS NOT NULL)
$f$;
REVOKE ALL ON FUNCTION public._cloud_erase_job_live() FROM PUBLIC, anon, authenticated, service_role;

CREATE OR REPLACE FUNCTION public._cloud_scope_ready() RETURNS boolean
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $f$
  SELECT coalesce((SELECT w.messages_all FROM public.cloud_release_switches w WHERE w.id), false)
         AND public._cloud_erase_job_live()
$f$;
REVOKE ALL ON FUNCTION public._cloud_scope_ready() FROM PUBLIC, anon, authenticated, service_role;

-- ============================================================================ replaced: the level gate (trigger)
CREATE OR REPLACE FUNCTION public._cloud_message_scope_gate() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $f$
BEGIN
  IF NEW.message_scope = 'deal' THEN RETURN NEW; END IF;                                          /*GATE:deal*/
  IF NEW.message_scope = 'all' AND current_setting('keepr.scope_setter', true) = 'on' THEN         /*GATE:flag*/
    RETURN NEW;
  END IF;
  RAISE EXCEPTION 'message_scope % is not available', NEW.message_scope USING ERRCODE = '22023';
END $f$;
REVOKE ALL ON FUNCTION public._cloud_message_scope_gate() FROM PUBLIC, anon, authenticated, service_role;

-- ============================================================================ new: the level setter (the signed-in owner)
CREATE OR REPLACE FUNCTION public.set_my_cloud_message_scope(p_expected_user_id uuid, p_source_install_id uuid, p_scope text,
                                                           p_text_days integer, p_email_days integer, p_scope_notice integer)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $f$
DECLARE v_uid uuid := auth.uid(); s record; v_raise boolean; v_lower boolean; v_widen boolean; v_narrow boolean;
        v_kind text; v_gen bigint;
BEGIN
  IF v_uid IS NULL THEN RETURN jsonb_build_object('ok', false, 'error', 'not_authorized'); END IF;           /*SCOPE:uid*/
  IF p_expected_user_id IS DISTINCT FROM v_uid THEN                                                      /*SCOPE:who*/
    RETURN jsonb_build_object('ok', false, 'error', 'wrong_account');
  END IF;
  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN                                                  /*SCOPE:impersonating*/
    RETURN jsonb_build_object('ok', false, 'error', 'impersonating');
  END IF;
  IF ((p_scope = 'deal' AND p_text_days IS NULL AND p_email_days IS NULL)
      OR (p_scope = 'all' AND p_text_days BETWEEN 1 AND 366 AND p_email_days BETWEEN 1 AND 366)) IS NOT TRUE THEN   /*SCOPE:input*/
    RETURN jsonb_build_object('ok', false, 'error', 'invalid_input');
  END IF;
  SELECT x.enabled, x.message_scope, x.scope_text_days, x.scope_email_days, x.active_install_id, x.scope_generation
    INTO s FROM public.cloud_autosave_settings x WHERE x.user_id = v_uid FOR UPDATE;                     /*SCOPE:lock*/
  IF NOT FOUND THEN
    IF p_scope = 'deal' THEN
      RETURN jsonb_build_object('ok', true, 'message_scope', 'deal', 'scope_text_days', NULL, 'scope_email_days', NULL,
                                'scope_generation', 0, 'changed', false);
    END IF;
    RETURN jsonb_build_object('ok', false, 'error', 'not_enabled');
  END IF;
  v_raise := p_scope = 'all' AND s.message_scope IS DISTINCT FROM 'all';
  v_lower := p_scope = 'deal' AND s.message_scope = 'all';
  v_widen := p_scope = 'all' AND s.message_scope = 'all'
             AND (p_text_days > s.scope_text_days OR p_email_days > s.scope_email_days);
  v_narrow := p_scope = 'all' AND s.message_scope = 'all'
              AND (p_text_days < s.scope_text_days OR p_email_days < s.scope_email_days);
  IF NOT (v_raise OR v_lower OR v_widen OR v_narrow) THEN                                                /*SCOPE:unchanged*/
    RETURN jsonb_build_object('ok', true, 'message_scope', s.message_scope, 'scope_text_days', s.scope_text_days,
                              'scope_email_days', s.scope_email_days, 'scope_generation', s.scope_generation, 'changed', false);
  END IF;
  -- Raise and widen are gated; lower and narrow are not (any computer of the owner, install id ignored).
  IF v_raise OR v_widen THEN                                                                             /*SCOPE:gated*/
    IF s.enabled IS NOT TRUE THEN RETURN jsonb_build_object('ok', false, 'error', 'not_enabled'); END IF;
    IF (SELECT l.licensed FROM public._cloud_autosave_license(v_uid) l) IS NOT TRUE THEN
      RETURN jsonb_build_object('ok', false, 'error', 'not_licensed');
    END IF;
    IF coalesce((SELECT w.messages_upload FROM public.cloud_release_switches w WHERE w.id), false) IS NOT TRUE THEN
      RETURN jsonb_build_object('ok', false, 'error', 'feature_off');
    END IF;
    IF p_scope_notice IS DISTINCT FROM public._cloud_scope_notice_current() THEN
      RETURN jsonb_build_object('ok', false, 'error', 'notice_outdated');
    END IF;
    IF coalesce((SELECT w.one_computer FROM public.cloud_release_switches w WHERE w.id), false)          /*SCOPE:active*/
       AND (s.active_install_id IS NULL OR p_source_install_id IS DISTINCT FROM s.active_install_id) THEN
      RETURN jsonb_build_object('ok', false, 'error', 'computer_not_active');
    END IF;
    IF v_raise AND public._cloud_scope_ready() IS NOT TRUE THEN                                          /*SCOPE:ready*/
      RETURN jsonb_build_object('ok', false, 'error', 'level_not_available');
    END IF;
  END IF;
  UPDATE public.mcp_authorization_requests r SET expires_at = '-infinity'                                /*SCOPE:requests*/
   WHERE r.claimed_by = v_uid AND r.status = 'pending' AND r.expires_at > now();
  PERFORM set_config('keepr.scope_setter', 'on', true);                                                  /*SCOPE:flag_on*/
  UPDATE public.cloud_autosave_settings x
     SET message_scope = p_scope, scope_text_days = p_text_days, scope_email_days = p_email_days,
         scope_raised_at = CASE WHEN v_raise THEN now() ELSE x.scope_raised_at END,
         scope_lowered_at = CASE WHEN v_lower THEN now() ELSE x.scope_lowered_at END,
         scope_accepted_notice = CASE WHEN v_raise OR v_widen THEN p_scope_notice ELSE x.scope_accepted_notice END,
         scope_generation = x.scope_generation + 1, updated_at = now()                                   /*SCOPE:generation*/
   WHERE x.user_id = v_uid
  RETURNING x.scope_generation INTO v_gen;
  PERFORM set_config('keepr.scope_setter', 'off', true);                                                 /*SCOPE:flag_off*/
  v_kind := CASE WHEN v_raise THEN 'level_raised' WHEN v_lower THEN 'level_lowered' WHEN v_widen THEN 'window_widened' END;
  IF v_kind IS NOT NULL THEN                                                                             /*SCOPE:notice*/
    INSERT INTO public.cloud_account_notices (user_id, kind) VALUES (v_uid, v_kind);
  END IF;
  RETURN jsonb_build_object('ok', true, 'message_scope', p_scope, 'scope_text_days', p_text_days, 'scope_email_days', p_email_days,
                            'scope_generation', v_gen, 'changed', true);
END $f$;
REVOKE ALL ON FUNCTION public.set_my_cloud_message_scope(uuid, uuid, text, integer, integer, integer) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.set_my_cloud_message_scope(uuid, uuid, text, integer, integer, integer) TO authenticated;

-- ============================================================================ replaced: the state answer (new keys under settings)
CREATE OR REPLACE FUNCTION public.get_my_cloud_autosave_state() RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = '' AS $f$
DECLARE v_uid uuid := auth.uid(); l record; s record; v_cur integer := public._cloud_autosave_current_notice_version();
        v_entitled boolean; v_reason text; v_used bigint;
BEGIN
  IF v_uid IS NULL THEN RAISE EXCEPTION 'not signed in' USING ERRCODE = '42501'; END IF;
  SELECT * INTO l FROM public._cloud_autosave_license(v_uid);
  SELECT * INTO s FROM public.cloud_autosave_settings x WHERE x.user_id = v_uid;
  v_entitled := coalesce(l.licensed AND s.enabled AND s.notice_version = v_cur, false);
  v_reason := CASE
    WHEN v_entitled THEN NULL
    WHEN l.licensed IS NOT TRUE THEN coalesce(l.reason, 'no_license')
    WHEN s.enabled IS NOT TRUE THEN 'not_enabled'
    ELSE 'notice_outdated' END;
  SELECT coalesce(sum(b.size_bytes), 0) INTO v_used FROM public.cloud_blobs b
   WHERE b.owner_user_id = v_uid AND b.uploaded_at IS NOT NULL AND b.purge_requested_at IS NULL;
  RETURN jsonb_build_object(
    'schema_version', 1,
    'user_id', v_uid,
    'licensed', coalesce(l.licensed, false),
    'entitled', v_entitled,
    'path', l.path,
    'organization_id', l.organization_id,
    'reason', v_reason,
    'settings', jsonb_build_object('enabled', coalesce(s.enabled, false), 'notice_version', s.notice_version, 'accepted_at', s.accepted_at,
                                   'message_scope', coalesce(s.message_scope, 'deal'),                    /*STATE:scope*/
                                   'scope_text_days', s.scope_text_days, 'scope_email_days', s.scope_email_days,
                                   'scope_generation', coalesce(s.scope_generation, 0),
                                   'message_scope_available', public._cloud_scope_ready(),
                                   'scope_notice_version', public._cloud_scope_notice_current(),
                                   'purge_pending', EXISTS (SELECT 1 FROM public.cloud_off_purges p WHERE p.owner_user_id = v_uid)),
    'current_notice_version', v_cur,
    'active_install_id', s.active_install_id,                                                         /*STATE:active*/
    'switches', coalesce((SELECT jsonb_build_object('one_computer', w.one_computer, 'messages_upload', w.messages_upload)
                            FROM public.cloud_release_switches w WHERE w.id),
                         jsonb_build_object('one_computer', false, 'messages_upload', false)),         /*STATE:switches*/
    'storage', jsonb_build_object('used_bytes', v_used, 'quota_bytes', NULL));
END $f$;
REVOKE ALL ON FUNCTION public.get_my_cloud_autosave_state() FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.get_my_cloud_autosave_state() TO authenticated;

-- ============================================================================ replaced: on / off (scope reset, purge owed above the threshold)
CREATE OR REPLACE FUNCTION public.set_my_cloud_autosave(p_expected_user_id uuid, p_enabled boolean, p_notice_version integer DEFAULT NULL,
                                                      p_source_install_id uuid DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $f$
/*BODY:4263*/
DECLARE v_uid uuid := auth.uid(); v_cur integer := public._cloud_autosave_current_notice_version();
        v_d jsonb; v_fenced integer; v_ai integer; v_bytes bigint; v_rows bigint; v_batched boolean;
BEGIN
  IF v_uid IS NULL THEN RETURN jsonb_build_object('success', false, 'error', 'not_authorized'); END IF;
  IF p_expected_user_id IS DISTINCT FROM v_uid THEN RETURN jsonb_build_object('success', false, 'error', 'wrong_account'); END IF;   /*WHO:set*/
  IF p_enabled IS NULL THEN RETURN jsonb_build_object('success', false, 'error', 'invalid_input'); END IF;
  -- Default settings row (enabled = false), locked FOR UPDATE below; a refused call can leave it in place.
  INSERT INTO public.cloud_autosave_settings (user_id) VALUES (v_uid) ON CONFLICT (user_id) DO NOTHING;
  PERFORM 1 FROM public.cloud_autosave_settings WHERE user_id = v_uid FOR UPDATE;
  IF p_enabled THEN
    IF (SELECT l.licensed FROM public._cloud_autosave_license(v_uid) l) IS NOT TRUE THEN      /*SET:licence*/
      RETURN jsonb_build_object('success', false, 'error', 'not_licensed');
    END IF;
    IF p_notice_version IS DISTINCT FROM v_cur THEN                                          /*SET:notice*/
      RETURN jsonb_build_object('success', false, 'error', 'notice_outdated');
    END IF;
    PERFORM 1 FROM public.cloud_off_purges p WHERE p.owner_user_id = v_uid FOR UPDATE;      /*SET:purge_pending*/
    IF FOUND THEN
      RETURN jsonb_build_object('success', false, 'error', 'purge_pending');
    END IF;
    UPDATE public.cloud_autosave_settings
       SET enabled = true, notice_version = p_notice_version, accepted_at = now(), enabled_at = now(), updated_at = now()
     WHERE user_id = v_uid;
    RETURN jsonb_build_object('success', true, 'enabled', true);
  END IF;
  -- One computer (20261123100000): while the switch is on, a computer is active and the caller is licensed, only the
  -- active computer turns off.
  IF coalesce((SELECT w.one_computer FROM public.cloud_release_switches w WHERE w.id), false)                 /*SET:active:switch*/
     AND (SELECT x.active_install_id FROM public.cloud_autosave_settings x WHERE x.user_id = v_uid) IS NOT NULL
     AND (SELECT l.licensed FROM public._cloud_autosave_license(v_uid) l) IS TRUE THEN                        /*SET:active:licence*/
    IF p_source_install_id IS NULL THEN                                                                      /*SET:active:required*/
      RETURN jsonb_build_object('success', false, 'error', 'install_required');
    END IF;
    IF p_source_install_id IS DISTINCT FROM
       (SELECT x.active_install_id FROM public.cloud_autosave_settings x WHERE x.user_id = v_uid) THEN       /*SET:active:other*/
      RETURN jsonb_build_object('success', false, 'error', 'computer_not_active');
    END IF;
  END IF;
  -- Messages are deleted in this call, or, above the byte or row threshold while the erase job runs live, by the erase job
  -- in batches (cloud_off_purge). Either way the readers stop at once (enabled = false).
  -- Bytes and rows the in-call delete would remove through the messages (their files go with them; links go with the
  -- deals on either path, so they are not counted).
  SELECT coalesce(sum(pg_column_size(m.body_text)), 0), count(*) INTO v_bytes, v_rows
    FROM public.cloud_messages m WHERE m.owner_user_id = v_uid;                                  /*SET:bytes*/
  v_rows := v_rows + (SELECT count(*) FROM public.cloud_message_files f WHERE f.owner_user_id = v_uid);   /*SET:rows*/
  v_batched := (v_bytes > public._cloud_off_inline_max_bytes() OR v_rows > public._cloud_off_inline_max_rows())
               AND public._cloud_erase_job_live();                                               /*SET:batched*/
  -- Off: one unit. Any error undoes all of it and the call is refused.
  BEGIN
    UPDATE public.cloud_autosave_settings SET enabled = false, disabled_at = now(), updated_at = now() WHERE user_id = v_uid;
    UPDATE public.cloud_autosave_settings SET active_install_id = NULL, active_since = NULL WHERE user_id = v_uid;   /*SET:active:clear*/
    UPDATE public.cloud_autosave_settings x
       SET message_scope = 'deal', scope_text_days = NULL, scope_email_days = NULL,
           scope_generation = x.scope_generation + 1
     WHERE x.user_id = v_uid;                                                                    /*SET:scope_reset*/
    IF v_batched THEN
      INSERT INTO public.cloud_off_purges (owner_user_id, bytes) VALUES (v_uid, v_bytes)
      ON CONFLICT (owner_user_id) DO UPDATE SET bytes = excluded.bytes;                          /*SET:purge_owed*/
    ELSE
      DELETE FROM public.cloud_off_purges WHERE owner_user_id = v_uid;                           /*SET:purge_clear*/
    END IF;
    PERFORM 1 FROM public.cloud_todo_feed_head h WHERE h.owner_user_id = v_uid FOR UPDATE;      /*SET:head*/
    SELECT jsonb_build_object(
      'deals', (SELECT count(*) FROM public.cloud_deals WHERE owner_user_id = v_uid),
      'parties', (SELECT count(*) FROM public.cloud_deal_parties WHERE owner_user_id = v_uid),
      'checklists', (SELECT count(*) FROM public.cloud_deal_checklists WHERE owner_user_id = v_uid),
      'checklist_items', (SELECT count(*) FROM public.cloud_deal_checklist_items WHERE owner_user_id = v_uid),
      'messages', (SELECT count(*) FROM public.cloud_messages WHERE owner_user_id = v_uid),
      'files', (SELECT count(*) FROM public.cloud_message_files WHERE owner_user_id = v_uid),
      'todo_history', (SELECT count(*) FROM public.cloud_todo_history WHERE owner_user_id = v_uid)) INTO v_d;
    DELETE FROM public.cloud_todo_history WHERE owner_user_id = v_uid;                            /*SET:history*/
    DELETE FROM public.cloud_deals WHERE owner_user_id = v_uid;                                  /*SET:delete*/
    IF NOT v_batched THEN
      DELETE FROM public.cloud_messages WHERE owner_user_id = v_uid;                             /*SET:messages*/
    END IF;
    DELETE FROM public.cloud_todo_ops WHERE owner_user_id = v_uid;                                /*SET:ops*/
    DELETE FROM public.cloud_removed_installs WHERE owner_user_id = v_uid;                        /*SET:installs*/
    DELETE FROM public.cloud_todo_feed_head WHERE owner_user_id = v_uid;                          /*SET:feed_head*/
    UPDATE public.cloud_blobs SET purge_requested_at = now()
     WHERE owner_user_id = v_uid AND purge_requested_at IS NULL;                                 /*SET:fence*/
    GET DIAGNOSTICS v_fenced = ROW_COUNT;
    IF to_regprocedure('public._mcp_disconnect_all_for(uuid,text)') IS NOT NULL THEN            /*SET:mcp*/
      v_ai := public._mcp_disconnect_all_for(v_uid, 'cloud_off');
    END IF;
  EXCEPTION WHEN OTHERS THEN                                                                     /*SET:unit*/
    RETURN jsonb_build_object('success', false, 'error', 'turn_off_failed');
  END;
  RETURN jsonb_build_object('success', true, 'enabled', false, 'deleted', v_d, 'blobs_fenced', v_fenced,
                            'ai_apps_disconnected', v_ai);
END $f$;
REVOKE ALL ON FUNCTION public.set_my_cloud_autosave(uuid, boolean, integer, uuid) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.set_my_cloud_autosave(uuid, boolean, integer, uuid) TO authenticated;

-- ============================================================================ new: the erase job's purge after a turn-off (service_role)
CREATE OR REPLACE FUNCTION public.cloud_off_purge(p_run_id uuid, p_dry_run boolean, p_limit integer)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $f$
DECLARE v_mode text; v_ended timestamptz; v_owner uuid; v_cap bigint := public._cloud_off_inline_max_bytes();
        v_lim integer := least(greatest(coalesce(p_limit, 0), 1), 5000); v_n bigint := 0; v_state text;
BEGIN
  IF auth.role() IS DISTINCT FROM 'service_role' THEN                                            /*CALLER:off_purge*/
    RAISE EXCEPTION 'service_role only' USING ERRCODE = '42501';
  END IF;
  SELECT r.mode, r.ended_at INTO v_mode, v_ended FROM public.cloud_blob_erase_runs r WHERE r.id = p_run_id;
  IF NOT FOUND OR p_dry_run IS NULL OR v_ended IS NULL                                           /*PURGE:run*/
     OR v_mode IS DISTINCT FROM (CASE WHEN p_dry_run THEN 'dry_run' ELSE 'live' END) THEN
    RAISE EXCEPTION 'cloud_off_purge: no finished run of this mode' USING ERRCODE = '22023';
  END IF;
  SELECT p.owner_user_id INTO v_owner FROM public.cloud_off_purges p
   ORDER BY p.requested_at, p.owner_user_id LIMIT 1 FOR UPDATE SKIP LOCKED;                     /*PURGE:owner*/
  IF v_owner IS NULL THEN
    v_state := 'none';
  ELSIF p_dry_run THEN
    SELECT count(*) INTO v_n FROM public.cloud_messages m WHERE m.owner_user_id = v_owner;
    v_state := 'dry_run';
  ELSE
    -- one batch in key order: at most v_lim rows and, past the first row, at most v_cap stored body bytes
    WITH c AS (
      SELECT m.id, coalesce(pg_column_size(m.body_text), 0) AS b,
             sum(coalesce(pg_column_size(m.body_text), 0)) OVER (ORDER BY m.source_install_id, m.channel_kind, m.local_message_id) AS run,
             row_number() OVER (ORDER BY m.source_install_id, m.channel_kind, m.local_message_id) AS n
        FROM public.cloud_messages m
       WHERE m.owner_user_id = v_owner
       ORDER BY m.source_install_id, m.channel_kind, m.local_message_id
       LIMIT v_lim)
    DELETE FROM public.cloud_messages m
     USING c
     WHERE m.id = c.id AND m.owner_user_id = v_owner AND (c.n = 1 OR c.run <= v_cap);           /*PURGE:batch*/
    GET DIAGNOSTICS v_n = ROW_COUNT;
    IF NOT EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.owner_user_id = v_owner) THEN
      DELETE FROM public.cloud_off_purges p WHERE p.owner_user_id = v_owner;                     /*PURGE:done*/
      v_state := 'purged';
    ELSE
      v_state := 'more';
    END IF;
  END IF;
  RETURN jsonb_build_object('ok', true, 'state', v_state, 'rows', v_n,
                            'owners_left', (SELECT count(*) FROM public.cloud_off_purges));
END $f$;
REVOKE ALL ON FUNCTION public.cloud_off_purge(uuid, boolean, integer) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.cloud_off_purge(uuid, boolean, integer) TO service_role;

-- ============================================================================ new: account notice e-mails (service_role; no caller until the notice job)
CREATE OR REPLACE FUNCTION public.cloud_account_notice_claim(p_limit integer)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $f$
DECLARE
  v_rows jsonb;
BEGIN
  IF auth.role() IS DISTINCT FROM 'service_role' THEN   /*CALLER:account_notice_claim*/
    RAISE EXCEPTION 'Unauthorized' USING ERRCODE = '42501';
  END IF;
  UPDATE public.cloud_account_notices n
     SET status = 'skipped', last_error = 'stale', lease_until = NULL
   WHERE n.id IN (SELECT x.id FROM public.cloud_account_notices x
                   WHERE x.status = 'due' AND x.created_at < now() - interval '2 days'
                     AND (x.lease_until IS NULL OR x.lease_until <= now())
                   LIMIT 500 FOR UPDATE SKIP LOCKED);
  UPDATE public.cloud_account_notices n
     SET status = 'failed', last_error = coalesce(n.last_error, 'attempts'), lease_until = NULL
   WHERE n.id IN (SELECT x.id FROM public.cloud_account_notices x
                   WHERE x.status = 'due' AND x.attempts >= 5 AND (x.lease_until IS NULL OR x.lease_until <= now())
                   LIMIT 500 FOR UPDATE SKIP LOCKED);
  DELETE FROM public.cloud_account_notices n
   WHERE n.id IN (SELECT x.id FROM public.cloud_account_notices x
                   WHERE x.status IN ('sent', 'queued', 'failed', 'skipped') AND x.created_at < now() - interval '30 days'
                   LIMIT 500 FOR UPDATE SKIP LOCKED);
  WITH c AS (
    SELECT x.id FROM public.cloud_account_notices x
     WHERE x.status = 'due'
       AND x.attempts < 5
       AND (x.lease_until IS NULL OR x.lease_until <= now())
       AND x.created_at >= now() - interval '2 days'
     ORDER BY x.created_at, x.id
     LIMIT least(greatest(coalesce(p_limit, 0), 0), 50)
     FOR UPDATE SKIP LOCKED),
  u AS (
    UPDATE public.cloud_account_notices n
       SET attempts = n.attempts + 1, lease_until = now() + interval '5 minutes'
      FROM c
     WHERE n.id = c.id
    RETURNING n.id, n.user_id, n.kind, n.created_at, n.attempts)
  SELECT coalesce(jsonb_agg(jsonb_build_object('id', u.id, 'user_id', u.user_id, 'kind', u.kind, 'created_at', u.created_at,
                                               'attempts', u.attempts) ORDER BY u.created_at, u.id), '[]'::jsonb)
    INTO v_rows
    FROM u;
  RETURN v_rows;
END $f$;
REVOKE ALL ON FUNCTION public.cloud_account_notice_claim(integer) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.cloud_account_notice_claim(integer) TO service_role;

CREATE OR REPLACE FUNCTION public.cloud_account_notice_done(p_id uuid, p_attempts integer, p_status text, p_error text)
RETURNS boolean LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $f$
DECLARE
  v_n integer;
BEGIN
  IF auth.role() IS DISTINCT FROM 'service_role' THEN   /*CALLER:account_notice_done*/
    RAISE EXCEPTION 'Unauthorized' USING ERRCODE = '42501';
  END IF;
  IF (p_status IN ('due', 'sent', 'queued', 'failed', 'skipped')) IS NOT TRUE THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'cloud_account_notice_done: unknown status';
  END IF;
  UPDATE public.cloud_account_notices n
     SET status = p_status,
         last_error = left(p_error, 40),
         lease_until = NULL,
         sent_at = CASE WHEN p_status IN ('sent', 'queued') THEN now() ELSE n.sent_at END
   WHERE n.id = p_id
     AND n.attempts = p_attempts
     AND n.status = 'due';
  GET DIAGNOSTICS v_n = ROW_COUNT;
  RETURN v_n = 1;
END $f$;
REVOKE ALL ON FUNCTION public.cloud_account_notice_done(uuid, integer, text, text) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.cloud_account_notice_done(uuid, integer, text, text) TO service_role;
