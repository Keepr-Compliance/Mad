-- fixture-4292-pages.sql (hosted test database ONLY). ROLLED BACK: the main block ends in an unconditional RAISE.
-- Captures the JSON the decisions RPCs return, and their refusal texts, for the admin-portal page fixtures.
-- Applied objects: 20261222100000 (md5 cb03f00a), 20261222110000 (md5 0d746278). Not undone: sequence advances
-- (pm_backlog_items.item_number, pm_decisions decision_number identity, pm_decision_thread_seq).
SET LOCAL statement_timeout = '45s';
SET LOCAL lock_timeout = '3s';
SET LOCAL idle_in_transaction_session_timeout = '60s';
DO $guard4292$
DECLARE n bigint := 0;
BEGIN
  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
  END IF;
  IF n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100 THEN
    RAISE EXCEPTION 'fixture-4292 refuses to run: TEST DATABASE ONLY (production tracker rows present)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = '53a385187695375e2e8695625a20a77a') THEN
    RAISE EXCEPTION 'fixture-4292 refuses to run: TEST DATABASE ONLY (test database marker absent)';
  END IF;
END
$guard4292$;
DO $fx4292p$
DECLARE
  v_owner uuid;
  v_stranger uuid;
  v_role uuid;
  v_item_a uuid;
  v_item_b uuid;
  v_d1 uuid;
  v_d2 uuid;
  v_d3 uuid;
  j jsonb;
  r jsonb := '{}'::jsonb;
  e_state text;
  e_msg text;
  e_detail text;
  e_hint text;
BEGIN
  SELECT o.user_id INTO v_owner FROM public.pm_decision_owners o ORDER BY o.user_id LIMIT 1;
  SELECT u.id INTO v_stranger FROM auth.users u
   WHERE NOT EXISTS (SELECT 1 FROM public.internal_roles ir WHERE ir.user_id = u.id) ORDER BY u.id LIMIT 1;
  SELECT ir.role_id INTO v_role FROM public.internal_roles ir WHERE ir.user_id = v_owner ORDER BY ir.role_id LIMIT 1;
  IF v_owner IS NULL OR v_stranger IS NULL OR v_role IS NULL THEN
    RAISE EXCEPTION 'fixture-4292 precondition: owner %, stranger %, owner role %', v_owner IS NOT NULL, v_stranger IS NOT NULL, v_role IS NOT NULL;
  END IF;
  r := r || jsonb_build_object('session_user', session_user::text,
                               'portal_session_src_before', (SELECT p.prosrc FROM pg_catalog.pg_proc p WHERE p.oid = 'public.pm_decision_portal_session()'::regprocedure));
  INSERT INTO public.pm_backlog_items (title, status) VALUES ('fx4292 page item a', 'in_progress') RETURNING id INTO v_item_a;
  INSERT INTO public.pm_backlog_items (title, status) VALUES ('fx4292 page item b', 'pending') RETURNING id INTO v_item_b;

  -- agent writes through the RPCs as service_role (the CI / hook path)
  PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', NULL::uuid, 'role', 'service_role')::text, true);
  PERFORM set_config('request.jwt.claim.sub', '', true);
  PERFORM set_config('request.jwt.claim.role', 'service_role', true);
  SET LOCAL ROLE service_role;
  j := public.pm_create_decision(v_item_a, 'fx4292 page first', 'Line one.' || chr(10) || 'Line two.',
         '[{"key":"A","label":"First","detail":"Detail A"},{"key":"B","label":"Second"},{"key":"C","label":"Third","detail":null}]'::jsonb, 'A', 'fx lane');
  r := r || jsonb_build_object('create_ret', j);
  v_d1 := (j ->> 'id')::uuid;
  j := public.pm_create_decision(v_item_a, 'fx4292 page second', '', '[{"key":"A","label":"Yes"},{"key":"B","label":"No"}]'::jsonb, NULL, NULL);
  v_d2 := (j ->> 'id')::uuid;
  j := public.pm_create_decision(v_item_b, 'fx4292 page third', 'ctx', '[{"key":"X1","label":"One"},{"key":"X2","label":"Two"}]'::jsonb, 'X2', 'Owner.');
  v_d3 := (j ->> 'id')::uuid;
  r := r || jsonb_build_object('comment_ret_agent', public.pm_add_decision_comment(v_d1, 'Agent comment one.', 'fx lane'));
  PERFORM public.pm_add_decision_comment(v_d1, 'Agent comment two.', NULL);
  r := r || jsonb_build_object('withdraw_ret', public.pm_withdraw_decision(v_d2, 'fx other lane'));
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '', true);
  PERFORM set_config('request.jwt.claim.role', '', true);

  -- agent edit by direct UPDATE as the session user (the MCP / kt-sql path), labelled
  PERFORM set_config('pm_decisions.actor_label', 'fx editor', true);
  UPDATE public.pm_decisions SET title = 'fx4292 page third edited' WHERE id = v_d3;
  PERFORM set_config('pm_decisions.actor_label', '', true);

  -- the owner before the swap: the real session test refuses
  PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', v_owner, 'role', 'authenticated')::text, true);
  PERFORM set_config('request.jwt.claim.sub', v_owner::text, true);
  PERFORM set_config('request.jwt.claim.role', 'authenticated', true);
  SET LOCAL ROLE authenticated;
  BEGIN
    PERFORM public.pm_answer_decision(v_d3, 'X1', NULL);
    r := r || jsonb_build_object('err_owner_not_portal', 'NOT REFUSED');
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_detail = PG_EXCEPTION_DETAIL, e_hint = PG_EXCEPTION_HINT;
    r := r || jsonb_build_object('err_owner_not_portal', jsonb_build_object('code', e_state, 'message', e_msg, 'details', nullif(e_detail, ''), 'hint', nullif(e_hint, '')));
  END;
  RESET ROLE;

  -- the portal session test replaced inside this transaction only (as the harness's B0)
  CREATE OR REPLACE FUNCTION public.pm_decision_portal_session() RETURNS boolean LANGUAGE sql STABLE SET search_path = '' AS $sw$ SELECT true $sw$;
  SET LOCAL ROLE authenticated;
  r := r || jsonb_build_object('comment_ret_owner', public.pm_add_decision_comment(v_d1, 'Owner comment.', NULL));
  r := r || jsonb_build_object('answer_ret', public.pm_answer_decision(v_d1, 'B', NULL));
  r := r || jsonb_build_object('answer_same_ret', public.pm_answer_decision(v_d1, 'B', NULL));
  r := r || jsonb_build_object('answer_change_ret', public.pm_answer_decision(v_d1, 'other', 'Free text answer.'));
  r := r || jsonb_build_object('reopen_ret', public.pm_reopen_decision(v_d1));
  r := r || jsonb_build_object('answer_again_ret', public.pm_answer_decision(v_d1, 'A', NULL));
  BEGIN
    PERFORM public.pm_answer_decision(v_d3, 'other', '   ');
    r := r || jsonb_build_object('err_other_blank', 'NOT REFUSED');
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_detail = PG_EXCEPTION_DETAIL, e_hint = PG_EXCEPTION_HINT;
    r := r || jsonb_build_object('err_other_blank', jsonb_build_object('code', e_state, 'message', e_msg, 'details', nullif(e_detail, ''), 'hint', nullif(e_hint, '')));
  END;
  BEGIN
    PERFORM public.pm_answer_decision(v_d3, 'X1', 'text');
    r := r || jsonb_build_object('err_key_with_text', 'NOT REFUSED');
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_detail = PG_EXCEPTION_DETAIL, e_hint = PG_EXCEPTION_HINT;
    r := r || jsonb_build_object('err_key_with_text', jsonb_build_object('code', e_state, 'message', e_msg, 'details', nullif(e_detail, ''), 'hint', nullif(e_hint, '')));
  END;
  BEGIN
    PERFORM public.pm_answer_decision(v_d3, 'Z', NULL);
    r := r || jsonb_build_object('err_unknown_option', 'NOT REFUSED');
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_detail = PG_EXCEPTION_DETAIL, e_hint = PG_EXCEPTION_HINT;
    r := r || jsonb_build_object('err_unknown_option', jsonb_build_object('code', e_state, 'message', e_msg, 'details', nullif(e_detail, ''), 'hint', nullif(e_hint, '')));
  END;
  BEGIN
    PERFORM public.pm_answer_decision(v_d2, 'A', NULL);
    r := r || jsonb_build_object('err_withdrawn', 'NOT REFUSED');
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_detail = PG_EXCEPTION_DETAIL, e_hint = PG_EXCEPTION_HINT;
    r := r || jsonb_build_object('err_withdrawn', jsonb_build_object('code', e_state, 'message', e_msg, 'details', nullif(e_detail, ''), 'hint', nullif(e_hint, '')));
  END;
  BEGIN
    PERFORM public.pm_reopen_decision(v_d3);
    r := r || jsonb_build_object('err_reopen_open', 'NOT REFUSED');
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_detail = PG_EXCEPTION_DETAIL, e_hint = PG_EXCEPTION_HINT;
    r := r || jsonb_build_object('err_reopen_open', jsonb_build_object('code', e_state, 'message', e_msg, 'details', nullif(e_detail, ''), 'hint', nullif(e_hint, '')));
  END;
  BEGIN
    PERFORM public.pm_get_decision_detail(v_item_b);
    r := r || jsonb_build_object('err_not_found', 'NOT REFUSED');
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_detail = PG_EXCEPTION_DETAIL, e_hint = PG_EXCEPTION_HINT;
    r := r || jsonb_build_object('err_not_found', jsonb_build_object('code', e_state, 'message', e_msg, 'details', nullif(e_detail, ''), 'hint', nullif(e_hint, '')));
  END;

  -- reads as the owner, as the pages make them
  r := r || jsonb_build_object('list_default', public.pm_list_decisions(NULL, NULL, NULL, NULL, 'default', 50, 0));
  r := r || jsonb_build_object('list_filtered', public.pm_list_decisions(ARRAY['open'], ARRAY[v_item_b], ARRAY['agent'], 'fx4292', 'item', 1, 0));
  r := r || jsonb_build_object('detail_d1', public.pm_get_decision_detail(v_d1));
  r := r || jsonb_build_object('detail_d2', public.pm_get_decision_detail(v_d2));
  r := r || jsonb_build_object('detail_d3', public.pm_get_decision_detail(v_d3));
  r := r || jsonb_build_object('item_a', public.pm_list_item_decisions(v_item_a));
  r := r || jsonb_build_object('item_empty', public.pm_list_item_decisions(md5('fx4292 no such item')::uuid));
  r := r || jsonb_build_object('waiting', public.pm_decisions_waiting_count());
  RESET ROLE;

  -- a signed-in user without an internal role
  PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', v_stranger, 'role', 'authenticated')::text, true);
  PERFORM set_config('request.jwt.claim.sub', v_stranger::text, true);
  PERFORM set_config('request.jwt.claim.role', 'authenticated', true);
  SET LOCAL ROLE authenticated;
  BEGIN
    PERFORM public.pm_list_decisions();
    r := r || jsonb_build_object('err_stranger_list', 'NOT REFUSED');
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_detail = PG_EXCEPTION_DETAIL, e_hint = PG_EXCEPTION_HINT;
    r := r || jsonb_build_object('err_stranger_list', jsonb_build_object('code', e_state, 'message', e_msg, 'details', nullif(e_detail, ''), 'hint', nullif(e_hint, '')));
  END;
  RESET ROLE;

  -- the same user made internal but not on the owner list (one internal_roles row, undone with the call)
  INSERT INTO public.internal_roles (user_id, role_id) VALUES (v_stranger, v_role);
  SET LOCAL ROLE authenticated;
  BEGIN
    PERFORM public.pm_answer_decision(v_d3, 'X1', NULL);
    r := r || jsonb_build_object('err_not_owner', 'NOT REFUSED');
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_detail = PG_EXCEPTION_DETAIL, e_hint = PG_EXCEPTION_HINT;
    r := r || jsonb_build_object('err_not_owner', jsonb_build_object('code', e_state, 'message', e_msg, 'details', nullif(e_detail, ''), 'hint', nullif(e_hint, '')));
  END;
  r := r || jsonb_build_object('comment_ret_non_owner', public.pm_add_decision_comment(v_d3, 'Non-owner internal comment.', NULL));
  RESET ROLE;

  PERFORM set_config('request.jwt.claims', '', true);
  PERFORM set_config('request.jwt.claim.sub', '', true);
  PERFORM set_config('request.jwt.claim.role', '', true);
  RAISE EXCEPTION 'D4292-FIXTURE len=% md5=% %', length(r::text), md5(r::text), r::text;
END
$fx4292p$;
