-- ============================================================================
-- Migration 20261222110000: owner decisions, RPCs (BACKLOG-4292 PR-1, part 2 of 2)
--
-- New functions only; requires 20261222100000. No existing function is replaced.
--
--   reads   pm_list_decisions, pm_get_decision_detail, pm_list_item_decisions, pm_decisions_waiting_count
--           caller: an internal user (auth.uid() with an internal_roles row) or service_role
--   agent-or-owner writes   pm_create_decision, pm_add_decision_comment, pm_withdraw_decision
--           caller: an internal user (acts on the owner path when the call arrives through the portal session) or
--           service_role (acts as an agent: no JWT subject, never the owner path)
--   owner writes   pm_answer_decision, pm_reopen_decision
--           caller: a user on pm_decision_owners who still has an internal_roles row, JWT role authenticated, through
--           the portal session; no service_role bypass
--
-- Every function: SECURITY DEFINER, SET search_path = '', caller checked inside; EXECUTE revoked from PUBLIC, anon
-- (and service_role where not named), granted to authenticated and, where named, service_role.
-- Rollback: supabase/tests/backlog-4292/rollback-20261222110000.sql. No transaction control in this file.
-- ============================================================================

DO $pre4292r$
BEGIN
  IF pg_catalog.to_regclass('public.pm_decisions') IS NULL OR pg_catalog.to_regprocedure('public.pm_decision_owner_path()') IS NULL THEN
    RAISE EXCEPTION '4292 pre-check: 20261222100000 is not applied';
  END IF;
  IF pg_catalog.to_regprocedure('public.pm_answer_decision(uuid,text,text)') IS NOT NULL THEN
    RAISE EXCEPTION '4292 pre-check: pm_answer_decision already exists';
  END IF;
END
$pre4292r$;

-- ---------------------------------------------------------------------------- private helpers (postgres only)

CREATE FUNCTION public.pm_decision_require_reader()
RETURNS void
LANGUAGE plpgsql
STABLE
SET search_path = ''
AS $fn$
BEGIN
  IF auth.role() IS DISTINCT FROM 'service_role' AND NOT public.pm_decision_caller_is_internal() THEN
    RAISE EXCEPTION 'Access denied: internal role required' USING ERRCODE = '42501';
  END IF;
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_decision_require_reader() FROM PUBLIC, anon, authenticated, service_role;

-- Owner calls: a listed owner with JWT role authenticated, through the portal session. Sets the transaction-local
-- flag the guard reads; pm_decision_owner_call_end clears it.
CREATE FUNCTION public.pm_decision_owner_call_begin()
RETURNS void
LANGUAGE plpgsql
SET search_path = ''
AS $fn$
BEGIN
  IF auth.role() IS DISTINCT FROM 'authenticated' OR NOT public.pm_decision_caller_is_internal() THEN
    RAISE EXCEPTION 'Access denied: internal role required' USING ERRCODE = '42501';
  END IF;
  IF NOT public.pm_decision_caller_is_owner() THEN
    RAISE EXCEPTION 'Access denied: not on the decision owner list' USING ERRCODE = '42501';
  END IF;
  IF NOT public.pm_decision_portal_session() THEN
    RAISE EXCEPTION 'Access denied: owner answers are accepted from the admin portal only' USING ERRCODE = '42501';
  END IF;
  PERFORM pg_catalog.set_config('pm_decisions.owner_call', 'on', true);
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_decision_owner_call_begin() FROM PUBLIC, anon, authenticated, service_role;

CREATE FUNCTION public.pm_decision_owner_call_end()
RETURNS void
LANGUAGE plpgsql
SET search_path = ''
AS $fn$
BEGIN
  PERFORM pg_catalog.set_config('pm_decisions.owner_call', '', true);
  PERFORM pg_catalog.set_config('pm_decisions.actor_label', '', true);
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_decision_owner_call_end() FROM PUBLIC, anon, authenticated, service_role;

-- Writes that agents may also make: the owner path when available, else an agent write (no flag).
CREATE FUNCTION public.pm_decision_writer_begin()
RETURNS void
LANGUAGE plpgsql
SET search_path = ''
AS $fn$
BEGIN
  IF auth.role() = 'service_role' THEN
    PERFORM pg_catalog.set_config('pm_decisions.owner_call', '', true);
    RETURN;
  END IF;
  IF auth.role() IS DISTINCT FROM 'authenticated' OR NOT public.pm_decision_caller_is_internal() THEN
    RAISE EXCEPTION 'Access denied: internal role required' USING ERRCODE = '42501';
  END IF;
  PERFORM pg_catalog.set_config('pm_decisions.owner_call', CASE WHEN public.pm_decision_portal_session() THEN 'on' ELSE '' END, true);
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_decision_writer_begin() FROM PUBLIC, anon, authenticated, service_role;

CREATE FUNCTION public.pm_decision_json(p_id uuid)
RETURNS jsonb
LANGUAGE sql
STABLE
SET search_path = ''
AS $fn$
  SELECT pg_catalog.jsonb_build_object(
    'id', d.id, 'decision_number', d.decision_number, 'title', d.title, 'context', d.context,
    'status', d.status, 'options', d.options, 'recommended_key', d.recommended_key,
    'answer_choice', d.answer_choice, 'answer_text', d.answer_text, 'answered_at', d.answered_at,
    'answer_source', d.answer_source, 'answered_by', d.answered_by, 'created_by_id', d.created_by_id,
    'answer', public.pm_decision_answer_json(d.options, d.answer_choice, d.answer_text),
    'created_by_kind', d.created_by_kind, 'created_by_label', d.created_by_label, 'created_at', d.created_at,
    'last_activity_at', d.last_activity_at, 'last_activity_kind', d.last_activity_kind, 'last_activity_by', d.last_activity_by,
    'last_owner_activity_at', d.last_owner_activity_at, 'updated_at', d.updated_at,
    'item', pg_catalog.jsonb_build_object('id', i.id, 'legacy_id', i.legacy_id, 'item_number', i.item_number,
                                          'title', i.title, 'status', i.status),
    'comment_count', (SELECT count(*) FROM public.pm_decision_comments c WHERE c.decision_id = d.id),
    'last_comments', coalesce((
      SELECT pg_catalog.jsonb_agg(x.j ORDER BY x.created_at)
      FROM (SELECT c.created_at, pg_catalog.jsonb_build_object('id', c.id, 'author_kind', c.author_kind, 'author_label', c.author_label,
                                                               'body', c.body, 'created_at', c.created_at) AS j
            FROM public.pm_decision_comments c WHERE c.decision_id = d.id
            ORDER BY c.created_at DESC, c.id DESC LIMIT 2) x), '[]'::jsonb))
  FROM public.pm_decisions d
  JOIN public.pm_backlog_items i ON i.id = d.item_id
  WHERE d.id = p_id;
$fn$;
REVOKE ALL ON FUNCTION public.pm_decision_json(uuid) FROM PUBLIC, anon, authenticated, service_role;

-- ---------------------------------------------------------------------------- reads

-- Filters (each NULL or empty = no filter): status, backlog item ids, who wrote last ('owner' | 'agent'), free text
-- (D-<number>, BACKLOG-<n>, decision title, item title, the Other text). Sort: default (open, answered, withdrawn;
-- then last activity, newest first), activity, number (newest first), item (item number, then decision number).
CREATE FUNCTION public.pm_list_decisions(
  p_status text[] DEFAULT NULL,
  p_item_ids uuid[] DEFAULT NULL,
  p_last_by text[] DEFAULT NULL,
  p_search text DEFAULT NULL,
  p_sort text DEFAULT 'default',
  p_limit integer DEFAULT 100,
  p_offset integer DEFAULT 0)
RETURNS jsonb
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $fn$
DECLARE
  v_q text := nullif(pg_catalog.lower(pg_catalog.btrim(coalesce(p_search, ''))), '');
  v_sort text := coalesce(p_sort, 'default');
  v_total bigint;
  v_rows jsonb;
BEGIN
  PERFORM public.pm_decision_require_reader();
  IF v_sort NOT IN ('default', 'activity', 'number', 'item') THEN
    RAISE EXCEPTION 'Invalid sort: %', v_sort;
  END IF;
  IF p_limit IS NULL OR p_limit < 1 OR p_limit > 500 OR p_offset IS NULL OR p_offset < 0 THEN
    RAISE EXCEPTION 'Invalid page: limit 1-500, offset >= 0';
  END IF;

  WITH f AS (
    SELECT d.id, d.status, d.last_activity_at, d.decision_number, i.item_number
    FROM public.pm_decisions d
    JOIN public.pm_backlog_items i ON i.id = d.item_id
    WHERE (p_status IS NULL OR cardinality(p_status) = 0 OR d.status = ANY (p_status))
      AND (p_item_ids IS NULL OR cardinality(p_item_ids) = 0 OR d.item_id = ANY (p_item_ids))
      AND (p_last_by IS NULL OR cardinality(p_last_by) = 0 OR d.last_activity_by = ANY (p_last_by))
      AND (v_q IS NULL OR pg_catalog.strpos(pg_catalog.lower(
             'd-' || d.decision_number || ' ' || d.title || ' ' || coalesce(i.legacy_id, '') || ' backlog-' || i.item_number
             || ' ' || i.title || ' ' || coalesce(d.answer_text, '')), v_q) > 0)
  ), o AS (
    SELECT f.id, row_number() OVER (ORDER BY
      CASE WHEN v_sort = 'default' THEN CASE f.status WHEN 'open' THEN 0 WHEN 'answered' THEN 1 ELSE 2 END END,
      CASE WHEN v_sort IN ('default', 'activity') THEN f.last_activity_at END DESC,
      CASE WHEN v_sort = 'item' THEN f.item_number END,
      CASE WHEN v_sort = 'item' THEN f.decision_number END,
      f.decision_number DESC) AS rn
    FROM f
  )
  SELECT (SELECT count(*) FROM f),
         coalesce(pg_catalog.jsonb_agg(public.pm_decision_json(o.id) ORDER BY o.rn) FILTER (WHERE o.rn > p_offset AND o.rn <= p_offset + p_limit), '[]'::jsonb)
  INTO v_total, v_rows
  FROM o;

  RETURN pg_catalog.jsonb_build_object('total', coalesce(v_total, 0), 'decisions', coalesce(v_rows, '[]'::jsonb),
    'open', (SELECT count(*) FROM public.pm_decisions d WHERE d.status = 'open'));
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_list_decisions(text[], uuid[], text[], text, text, integer, integer) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.pm_list_decisions(text[], uuid[], text[], text, text, integer, integer) TO authenticated, service_role;

-- One decision with its whole thread (comments and events, oldest first) and the other decisions on the same item.
CREATE FUNCTION public.pm_get_decision_detail(p_decision_id uuid)
RETURNS jsonb
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $fn$
DECLARE v jsonb; v_item uuid;
BEGIN
  PERFORM public.pm_decision_require_reader();
  SELECT d.item_id INTO v_item FROM public.pm_decisions d WHERE d.id = p_decision_id;
  IF v_item IS NULL THEN
    RAISE EXCEPTION 'Decision not found: %', p_decision_id USING ERRCODE = 'P0002';
  END IF;
  v := pg_catalog.jsonb_build_object(
    'decision', public.pm_decision_json(p_decision_id),
    'comments', coalesce((SELECT pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object('id', c.id, 'author_kind', c.author_kind,
                   'author_id', c.author_id, 'author_label', c.author_label, 'body', c.body, 'created_at', c.created_at) ORDER BY c.created_at, c.id)
                 FROM public.pm_decision_comments c WHERE c.decision_id = p_decision_id), '[]'::jsonb),
    'events', coalesce((SELECT pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object('id', e.id, 'event_type', e.event_type,
                   'actor_kind', e.actor_kind, 'actor_id', e.actor_id, 'actor_label', e.actor_label, 'old_value', e.old_value, 'new_value', e.new_value,
                   'created_at', e.created_at) ORDER BY e.created_at, e.id)
                 FROM public.pm_decision_events e WHERE e.decision_id = p_decision_id), '[]'::jsonb),
    'related', coalesce((SELECT pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object('id', d.id, 'decision_number', d.decision_number,
                   'title', d.title, 'status', d.status) ORDER BY d.decision_number)
                 FROM public.pm_decisions d WHERE d.item_id = v_item AND d.id <> p_decision_id), '[]'::jsonb));
  RETURN v;
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_get_decision_detail(uuid) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.pm_get_decision_detail(uuid) TO authenticated, service_role;

-- The backlog item page's panel: the item's decisions by number, and how many are open.
CREATE FUNCTION public.pm_list_item_decisions(p_item_id uuid)
RETURNS jsonb
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $fn$
BEGIN
  PERFORM public.pm_decision_require_reader();
  RETURN pg_catalog.jsonb_build_object(
    'decisions', coalesce((SELECT pg_catalog.jsonb_agg(public.pm_decision_json(d.id) ORDER BY d.decision_number)
                           FROM public.pm_decisions d WHERE d.item_id = p_item_id), '[]'::jsonb),
    'open', (SELECT count(*) FROM public.pm_decisions d WHERE d.item_id = p_item_id AND d.status = 'open'));
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_list_item_decisions(uuid) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.pm_list_item_decisions(uuid) TO authenticated, service_role;

-- The nav badge: open decisions, and of those the ones where an agent wrote last.
CREATE FUNCTION public.pm_decisions_waiting_count()
RETURNS jsonb
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $fn$
BEGIN
  PERFORM public.pm_decision_require_reader();
  RETURN (SELECT pg_catalog.jsonb_build_object('open', count(*),
                   'agent_wrote_last', count(*) FILTER (WHERE d.last_activity_by = 'agent'))
          FROM public.pm_decisions d WHERE d.status = 'open');
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_decisions_waiting_count() FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.pm_decisions_waiting_count() TO authenticated, service_role;

-- ---------------------------------------------------------------------------- agent-or-owner writes

CREATE FUNCTION public.pm_create_decision(
  p_item_id uuid,
  p_title text,
  p_context text,
  p_options jsonb,
  p_recommended_key text DEFAULT NULL,
  p_created_by_label text DEFAULT NULL)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $fn$
DECLARE v_id uuid;
BEGIN
  PERFORM public.pm_decision_writer_begin();
  IF NOT EXISTS (SELECT 1 FROM public.pm_backlog_items i WHERE i.id = p_item_id AND i.deleted_at IS NULL) THEN
    RAISE EXCEPTION 'Item not found: %', p_item_id USING ERRCODE = 'P0002';
  END IF;
  INSERT INTO public.pm_decisions (item_id, title, context, options, recommended_key, created_by_label)
  VALUES (p_item_id, pg_catalog.btrim(p_title), coalesce(p_context, ''), p_options, p_recommended_key,
          coalesce(nullif(pg_catalog.btrim(p_created_by_label), ''), 'agent'))
  RETURNING id INTO v_id;
  PERFORM public.pm_decision_owner_call_end();
  RETURN public.pm_decision_json(v_id);
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_create_decision(uuid, text, text, jsonb, text, text) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.pm_create_decision(uuid, text, text, jsonb, text, text) TO authenticated, service_role;

CREATE FUNCTION public.pm_add_decision_comment(p_decision_id uuid, p_body text, p_author_label text DEFAULT NULL)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $fn$
DECLARE v_id uuid;
BEGIN
  PERFORM public.pm_decision_writer_begin();
  IF NOT EXISTS (SELECT 1 FROM public.pm_decisions d WHERE d.id = p_decision_id) THEN
    RAISE EXCEPTION 'Decision not found: %', p_decision_id USING ERRCODE = 'P0002';
  END IF;
  INSERT INTO public.pm_decision_comments (decision_id, body, author_label)
  VALUES (p_decision_id, p_body, coalesce(nullif(pg_catalog.btrim(p_author_label), ''), 'agent'))
  RETURNING id INTO v_id;
  PERFORM public.pm_decision_owner_call_end();
  RETURN (SELECT pg_catalog.jsonb_build_object('id', c.id, 'decision_id', c.decision_id, 'author_kind', c.author_kind,
                   'author_label', c.author_label, 'body', c.body, 'created_at', c.created_at)
          FROM public.pm_decision_comments c WHERE c.id = v_id);
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_add_decision_comment(uuid, text, text) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.pm_add_decision_comment(uuid, text, text) TO authenticated, service_role;

CREATE FUNCTION public.pm_withdraw_decision(p_decision_id uuid, p_actor_label text DEFAULT NULL)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $fn$
DECLARE v_status text;
BEGIN
  PERFORM public.pm_decision_writer_begin();
  PERFORM pg_catalog.set_config('pm_decisions.actor_label', coalesce(p_actor_label, ''), true);
  SELECT d.status INTO v_status FROM public.pm_decisions d WHERE d.id = p_decision_id FOR UPDATE;
  IF v_status IS NULL THEN
    RAISE EXCEPTION 'Decision not found: %', p_decision_id USING ERRCODE = 'P0002';
  END IF;
  IF v_status <> 'open' THEN
    RAISE EXCEPTION 'Only an open decision can be withdrawn (status %)', v_status;
  END IF;
  UPDATE public.pm_decisions SET status = 'withdrawn' WHERE id = p_decision_id;
  PERFORM public.pm_decision_owner_call_end();
  RETURN public.pm_decision_json(p_decision_id);
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_withdraw_decision(uuid, text) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.pm_withdraw_decision(uuid, text) TO authenticated, service_role;

-- ---------------------------------------------------------------------------- owner writes (no service_role)

-- Answer an open decision, or change the answer of an answered one. p_choice is an option key or 'other';
-- 'other' needs p_other_text (1-4000 characters); an option key takes no text.
CREATE FUNCTION public.pm_answer_decision(p_decision_id uuid, p_choice text, p_other_text text DEFAULT NULL)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $fn$
DECLARE
  d public.pm_decisions%ROWTYPE;
  v_text text := nullif(pg_catalog.btrim(coalesce(p_other_text, '')), '');
BEGIN
  PERFORM public.pm_decision_owner_call_begin();
  SELECT * INTO d FROM public.pm_decisions WHERE id = p_decision_id FOR UPDATE;
  IF d.id IS NULL THEN
    RAISE EXCEPTION 'Decision not found: %', p_decision_id USING ERRCODE = 'P0002';
  END IF;
  IF d.status NOT IN ('open', 'answered') THEN
    RAISE EXCEPTION 'A withdrawn decision cannot be answered; reopen it first';
  END IF;
  IF p_choice IS NULL THEN
    RAISE EXCEPTION 'Choose an option or Other';
  END IF;
  IF p_choice = 'other' THEN
    IF v_text IS NULL THEN
      RAISE EXCEPTION 'Other needs a text';
    END IF;
  ELSE
    IF NOT (d.options @> pg_catalog.jsonb_build_array(pg_catalog.jsonb_build_object('key', p_choice))) THEN
      RAISE EXCEPTION 'Unknown option: %', p_choice;
    END IF;
    IF v_text IS NOT NULL THEN
      RAISE EXCEPTION 'Only Other takes a text';
    END IF;
  END IF;
  IF d.status = 'answered' AND d.answer_choice = p_choice AND d.answer_text IS NOT DISTINCT FROM v_text THEN
    PERFORM public.pm_decision_owner_call_end();
    RETURN public.pm_decision_json(p_decision_id) || pg_catalog.jsonb_build_object('changed', false);
  END IF;
  UPDATE public.pm_decisions SET status = 'answered', answer_choice = p_choice, answer_text = v_text
  WHERE id = p_decision_id;
  PERFORM public.pm_decision_owner_call_end();
  RETURN public.pm_decision_json(p_decision_id) || pg_catalog.jsonb_build_object('changed', true);
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_answer_decision(uuid, text, text) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.pm_answer_decision(uuid, text, text) TO authenticated;

-- Reopen an answered or withdrawn decision. The earlier answer stays in pm_decision_events.
CREATE FUNCTION public.pm_reopen_decision(p_decision_id uuid)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $fn$
DECLARE v_status text;
BEGIN
  PERFORM public.pm_decision_owner_call_begin();
  SELECT d.status INTO v_status FROM public.pm_decisions d WHERE d.id = p_decision_id FOR UPDATE;
  IF v_status IS NULL THEN
    RAISE EXCEPTION 'Decision not found: %', p_decision_id USING ERRCODE = 'P0002';
  END IF;
  IF v_status = 'open' THEN
    RAISE EXCEPTION 'The decision is already open';
  END IF;
  UPDATE public.pm_decisions
  SET status = 'open', answer_choice = NULL, answer_text = NULL, answered_by = NULL, answered_at = NULL, answer_source = NULL
  WHERE id = p_decision_id;
  PERFORM public.pm_decision_owner_call_end();
  RETURN public.pm_decision_json(p_decision_id);
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_reopen_decision(uuid) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.pm_reopen_decision(uuid) TO authenticated;
