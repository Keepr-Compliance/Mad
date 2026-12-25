-- qa-read-4292.sql (BACKLOG-4292; hand-written, not generator output). Hosted test database. READ ONLY.
-- The QA item and its decisions: status, answer, revisions, events and comments in seq order. Booleans, counts and labels only.
SET TRANSACTION READ ONLY;
SELECT jsonb_build_object(
  'item', (SELECT jsonb_build_object('status', i.status,
                                     'hold_rows', (SELECT count(*) FROM public.pm_decision_item_holds h WHERE h.item_id = i.id))
           FROM public.pm_backlog_items i WHERE i.title = 'QA 4292: decisions preview item'),
  'decisions', (SELECT coalesce(jsonb_agg(jsonb_build_object(
      'number', d.decision_number,
      'title', d.title,
      'status', d.status,
      'chosen_option', d.answer_choice,
      'other_text_present', d.answer_text IS NOT NULL,
      'answer_source', d.answer_source,
      'content_rev', d.content_rev,
      'answered_content_rev', d.answered_content_rev,
      'answered_rev_equals_content_rev', d.answered_content_rev = d.content_rev,
      'answered_by_on_owner_list', CASE WHEN d.answered_by IS NULL THEN NULL ELSE EXISTS (SELECT 1 FROM public.pm_decision_owners o WHERE o.user_id = d.answered_by) END,
      'caller_id', CASE WHEN d.caller_id IS NULL THEN 'null' ELSE 'non-null' END,
      'events', (SELECT coalesce(jsonb_agg(jsonb_build_object(
                    'type', e.event_type, 'actor_kind', e.actor_kind, 'caller_id_set', e.caller_id IS NOT NULL, 'content_rev', e.content_rev) ORDER BY e.seq), '[]'::jsonb)
                 FROM public.pm_decision_events e WHERE e.decision_id = d.id),
      'comments', (SELECT coalesce(jsonb_agg(jsonb_build_object(
                    'author_kind', c.author_kind, 'label', c.author_label, 'caller_id_set', c.caller_id IS NOT NULL) ORDER BY c.seq), '[]'::jsonb)
                 FROM public.pm_decision_comments c WHERE c.decision_id = d.id)
    ) ORDER BY d.decision_number), '[]'::jsonb)
    FROM public.pm_decisions d JOIN public.pm_backlog_items i ON i.id = d.item_id WHERE i.title = 'QA 4292: decisions preview item')
) AS qa_read;
