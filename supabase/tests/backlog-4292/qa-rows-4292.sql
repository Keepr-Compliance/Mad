-- qa-rows-4292.sql (BACKLOG-4292; hand-written, not generator output). Hosted test database ONLY. COMMITTING.
-- Creates the permanent QA rows for the first real answer through the admin-portal preview: one backlog item and two open
-- decisions (created as an agent, label 'QA 4292'). Decisions are never deleted, so these rows stay.
-- Refuses unless 20261222100000, 20261222110000 and 20261222120000 are in the ledger, and refuses when a QA row already exists.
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
    RAISE EXCEPTION 'harness-4292 refuses to run: TEST DATABASE ONLY (production tracker rows present)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = '53a385187695375e2e8695625a20a77a') THEN
    RAISE EXCEPTION 'harness-4292 refuses to run: TEST DATABASE ONLY (test database marker absent)';
  END IF;
END
$guard4292$;
DO $qa4292pre$
BEGIN
  IF (SELECT count(*) FROM supabase_migrations.schema_migrations m WHERE m.version IN ('20261222100000', '20261222110000', '20261222120000')) <> 3 THEN
    RAISE EXCEPTION 'qa-rows-4292 refuses to run: one of 20261222100000, 20261222110000, 20261222120000 is not in the ledger';
  END IF;
  IF EXISTS (SELECT 1 FROM public.pm_backlog_items i WHERE i.title LIKE 'QA 4292:%') THEN
    RAISE EXCEPTION 'qa-rows-4292 refuses to run: a backlog item with a QA 4292 title already exists (nothing changed)';
  END IF;
  IF EXISTS (SELECT 1 FROM public.pm_decisions d WHERE d.title LIKE 'QA 4292:%') THEN
    RAISE EXCEPTION 'qa-rows-4292 refuses to run: a decision with a QA 4292 title already exists (nothing changed)';
  END IF;
END
$qa4292pre$;
DO $qa4292$
DECLARE
  v_item uuid;
  v_d1 uuid;
  v_d2 uuid;
BEGIN
  INSERT INTO public.pm_backlog_items (title, status) VALUES ('QA 4292: decisions preview item', 'in_progress') RETURNING id INTO v_item;
  INSERT INTO public.pm_decisions (item_id, title, context, options, recommended_key, created_by_label)
  VALUES (v_item, 'QA 4292: pick a colour', 'Pick the colour for this check.' || chr(10) || 'Any answer is fine; the row exists to try the answer screen.',
          '[{"key":"A","label":"Blue","detail":"The default"},{"key":"B","label":"Green"},{"key":"C","label":"Red"}]'::jsonb, 'A', 'QA 4292') RETURNING id INTO v_d1;
  INSERT INTO public.pm_decisions (item_id, title, context, options, created_by_label)
  VALUES (v_item, 'QA 4292: free text', 'Answer with the free-text option to try it.',
          '[{"key":"A","label":"Yes"},{"key":"B","label":"No"}]'::jsonb, 'QA 4292') RETURNING id INTO v_d2;
END
$qa4292$;
SELECT i.id AS item_id, i.status AS item_status, d.decision_number, d.id AS decision_id, d.status AS decision_status,
       d.content_rev, d.caller_id IS NULL AS caller_id_null, d.created_by_kind, d.created_by_label,
       (SELECT count(*) FROM public.pm_backlog_items x WHERE x.title LIKE 'QA 4292:%') AS qa_items,
       (SELECT count(*) FROM public.pm_decisions x WHERE x.item_id = i.id) AS qa_decisions,
       (SELECT count(*) FROM public.pm_decision_events e JOIN public.pm_decisions x ON x.id = e.decision_id WHERE x.item_id = i.id) AS qa_events,
       (SELECT count(*) FROM public.pm_decision_item_holds h WHERE h.item_id = i.id) AS qa_holds,
       (SELECT e.event_type || ':' || e.actor_kind || ':' || coalesce(e.actor_label, '') FROM public.pm_decision_events e WHERE e.decision_id = d.id ORDER BY e.seq LIMIT 1) AS first_event
FROM public.pm_backlog_items i
JOIN public.pm_decisions d ON d.item_id = i.id
WHERE i.title = 'QA 4292: decisions preview item'
ORDER BY d.decision_number;
