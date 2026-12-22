-- ============================================================================
-- Migration 20261222100000: owner decisions, tables and guard (BACKLOG-4292 PR-1, part 1 of 2)
--
-- New objects only. No existing table, trigger, function or policy is altered or replaced.
--
-- Tables
--   pm_decisions             one decision, linked to a backlog item (item_id NOT NULL); global decision_number;
--                            options jsonb [{key,label,detail}] 2-6 entries; status open | answered | withdrawn
--   pm_decision_comments     the discussion thread; author_kind owner | agent, set by the guard
--   pm_decision_events       append-only history; written only by the triggers below
--   pm_decision_item_holds   the item status a decision replaced with waiting_for_user, kept until the item's
--                            last open decision closes
--   pm_decision_owners       the users who may answer: the internal_roles user ids present when this migration
--                            runs; fixed afterwards (every write refused)
--
-- Owner-only (accepted only on the owner path, see pm_decision_owner_path):
--   pm_decisions: status -> answered, answered -> answered with a different answer, answered | withdrawn -> open
--     (reopen); the columns answer_choice, answer_text, answered_by, answered_at, answer_source,
--     last_owner_activity_at; created_by_kind = 'owner', created_by_id
--   pm_decision_comments: author_kind = 'owner', author_id
--   pm_decision_events: actor_kind = 'owner' (events are written by the triggers only, never directly)
-- Allowed on every path (agents included): create an open decision on a live item; edit title, context, options,
--   recommended key while open; open -> withdrawn; set agent_seen_at; add an agent comment; read.
-- Refused on every path: DELETE and TRUNCATE on all five tables; UPDATE of comments and events; any write to the
--   owner list; any change to the item link, number, creator or creation time; content edits once answered or
--   withdrawn; the label "owner" on an agent row.
--
-- Status link: an open decision sets its backlog item to waiting_for_user (unless the item is completed, obsolete,
--   deleted or already waiting) and records the replaced status in pm_decision_item_holds; when the item's last
--   open decision is answered or withdrawn, the item gets that status back if it is still waiting_for_user. Both
--   sides lock the item row first. Done by a trigger on pm_decisions; pm_backlog_items' own triggers and RPCs are
--   not changed.
--
-- Grants: every table REVOKE ALL from PUBLIC, anon, authenticated, service_role; SELECT back to authenticated (RLS:
--   internal users only) and service_role on the four decision tables; nothing on the owner list. Every function
--   REVOKE ALL from PUBLIC, anon, authenticated, service_role. Every trigger is ENABLE ALWAYS.
-- Pre-check: refuses unless every status CHECK on pm_backlog_items admits waiting_for_user, internal_roles and the
--   authenticator role exist, internal_roles has at least one user, and no 4292 object exists yet.
-- Rollback: supabase/tests/backlog-4292/rollback-20261222100000.sql. No transaction control in this file.
-- ============================================================================

DO $pre4292t$
DECLARE c record;
BEGIN
  IF pg_catalog.to_regclass('public.pm_decisions') IS NOT NULL
     OR pg_catalog.to_regclass('public.pm_decision_comments') IS NOT NULL
     OR pg_catalog.to_regclass('public.pm_decision_events') IS NOT NULL
     OR pg_catalog.to_regclass('public.pm_decision_item_holds') IS NOT NULL
     OR pg_catalog.to_regclass('public.pm_decision_owners') IS NOT NULL THEN
    RAISE EXCEPTION '4292 pre-check: a pm_decision* table already exists';
  END IF;
  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NULL OR pg_catalog.to_regclass('public.internal_roles') IS NULL THEN
    RAISE EXCEPTION '4292 pre-check: pm_backlog_items or internal_roles is missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'authenticator') THEN
    RAISE EXCEPTION '4292 pre-check: role authenticator is missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM public.internal_roles r WHERE r.user_id IS NOT NULL) THEN
    RAISE EXCEPTION '4292 pre-check: internal_roles holds no user (the owner list would be empty)';
  END IF;
  FOR c IN
    SELECT con.conname::text AS name, pg_catalog.pg_get_constraintdef(con.oid) AS def
    FROM pg_catalog.pg_constraint con
    WHERE con.conrelid = 'public.pm_backlog_items'::regclass AND con.contype = 'c'
      AND pg_catalog.pg_get_constraintdef(con.oid) LIKE '%status%'
  LOOP
    IF c.def NOT LIKE '%waiting_for_user%' THEN
      RAISE EXCEPTION '4292 pre-check: CHECK % on pm_backlog_items does not admit waiting_for_user: %', c.name, c.def;
    END IF;
  END LOOP;
END
$pre4292t$;

-- ---------------------------------------------------------------------------- helpers

-- Options: a JSON array of 2 to 6 objects {key, label, detail?}; key 1-16 of [A-Za-z0-9_-], unique, never "other";
-- label 1-300 characters; detail absent, null or up to 4000 characters; no other members.
CREATE FUNCTION public.pm_decision_options_ok(p_options jsonb)
RETURNS boolean
LANGUAGE plpgsql
IMMUTABLE
SET search_path = ''
AS $fn$
DECLARE
  e jsonb;
  k text;
  seen text[] := '{}';
BEGIN
  IF p_options IS NULL OR pg_catalog.jsonb_typeof(p_options) <> 'array' THEN
    RETURN false;
  END IF;
  IF pg_catalog.jsonb_array_length(p_options) < 2 OR pg_catalog.jsonb_array_length(p_options) > 6 THEN
    RETURN false;
  END IF;
  FOR e IN SELECT x FROM pg_catalog.jsonb_array_elements(p_options) AS t(x) LOOP
    IF pg_catalog.jsonb_typeof(e) <> 'object' THEN RETURN false; END IF;
    IF EXISTS (SELECT 1 FROM pg_catalog.jsonb_object_keys(e) AS o(n) WHERE o.n NOT IN ('key', 'label', 'detail')) THEN
      RETURN false;
    END IF;
    IF pg_catalog.jsonb_typeof(e -> 'key') IS DISTINCT FROM 'string' OR pg_catalog.jsonb_typeof(e -> 'label') IS DISTINCT FROM 'string' THEN
      RETURN false;
    END IF;
    k := e ->> 'key';
    IF k !~ '^[A-Za-z0-9_-]{1,16}$' OR pg_catalog.lower(k) = 'other' OR k = ANY (seen) THEN
      RETURN false;
    END IF;
    seen := seen || k;
    IF pg_catalog.length(pg_catalog.btrim(e ->> 'label')) < 1 OR pg_catalog.length(e ->> 'label') > 300 THEN
      RETURN false;
    END IF;
    IF e ? 'detail' AND pg_catalog.jsonb_typeof(e -> 'detail') <> 'null'
       AND (pg_catalog.jsonb_typeof(e -> 'detail') <> 'string' OR pg_catalog.length(e ->> 'detail') > 4000) THEN
      RETURN false;
    END IF;
  END LOOP;
  RETURN true;
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_decision_options_ok(jsonb) FROM PUBLIC, anon, authenticated, service_role;

-- True when the connection's login role is authenticator.
CREATE FUNCTION public.pm_decision_portal_session()
RETURNS boolean
LANGUAGE sql
STABLE
SET search_path = ''
AS $fn$
  SELECT session_user = 'authenticator';
$fn$;
REVOKE ALL ON FUNCTION public.pm_decision_portal_session() FROM PUBLIC, anon, authenticated, service_role;

-- A signed-in internal user: a JWT subject with an internal_roles row.
CREATE FUNCTION public.pm_decision_caller_is_internal()
RETURNS boolean
LANGUAGE sql
STABLE
SET search_path = ''
AS $fn$
  SELECT auth.uid() IS NOT NULL
     AND EXISTS (SELECT 1 FROM public.internal_roles r WHERE r.user_id = auth.uid());
$fn$;
REVOKE ALL ON FUNCTION public.pm_decision_caller_is_internal() FROM PUBLIC, anon, authenticated, service_role;

-- ---------------------------------------------------------------------------- the owner list (fixed after the seed)

CREATE TABLE public.pm_decision_owners (
  user_id uuid PRIMARY KEY,
  added_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON TABLE public.pm_decision_owners FROM PUBLIC, anon, authenticated, service_role;
REVOKE TRUNCATE ON TABLE public.pm_decision_owners FROM anon, authenticated;
ALTER TABLE public.pm_decision_owners ENABLE ROW LEVEL SECURITY;

INSERT INTO public.pm_decision_owners (user_id)
SELECT DISTINCT r.user_id FROM public.internal_roles r WHERE r.user_id IS NOT NULL;

DO $seed4292$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM public.pm_decision_owners) THEN
    RAISE EXCEPTION '4292: the owner list is empty';
  END IF;
END
$seed4292$;

CREATE FUNCTION public.pm_decision_owners_fixed()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $fn$
BEGIN
  RAISE EXCEPTION 'pm_decision_owners guard: the owner list is fixed' USING ERRCODE = '42501';
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_decision_owners_fixed() FROM PUBLIC, anon, authenticated, service_role;

CREATE TRIGGER pm_decision_owners_fixed BEFORE INSERT OR UPDATE OR DELETE ON public.pm_decision_owners
  FOR EACH ROW EXECUTE FUNCTION public.pm_decision_owners_fixed();
CREATE TRIGGER pm_decision_owners_no_truncate BEFORE TRUNCATE ON public.pm_decision_owners
  FOR EACH STATEMENT EXECUTE FUNCTION public.pm_decision_owners_fixed();
ALTER TABLE public.pm_decision_owners ENABLE ALWAYS TRIGGER pm_decision_owners_fixed;
ALTER TABLE public.pm_decision_owners ENABLE ALWAYS TRIGGER pm_decision_owners_no_truncate;

-- A listed owner who still holds an internal_roles row.
CREATE FUNCTION public.pm_decision_caller_is_owner()
RETURNS boolean
LANGUAGE sql
STABLE
SET search_path = ''
AS $fn$
  SELECT public.pm_decision_caller_is_internal()
     AND EXISTS (SELECT 1 FROM public.pm_decision_owners o WHERE o.user_id = auth.uid());
$fn$;
REVOKE ALL ON FUNCTION public.pm_decision_caller_is_owner() FROM PUBLIC, anon, authenticated, service_role;

-- The owner path: the portal session, the flag the RPCs set for their own work, JWT role authenticated, a listed
-- owner.
CREATE FUNCTION public.pm_decision_owner_path()
RETURNS boolean
LANGUAGE sql
STABLE
SET search_path = ''
AS $fn$
  SELECT public.pm_decision_portal_session()
     AND coalesce(pg_catalog.current_setting('pm_decisions.owner_call', true), '') = 'on'
     AND auth.role() = 'authenticated'
     AND public.pm_decision_caller_is_owner();
$fn$;
REVOKE ALL ON FUNCTION public.pm_decision_owner_path() FROM PUBLIC, anon, authenticated, service_role;

-- The acting agent's label: the transaction-local setting pm_decisions.actor_label, else 'agent'; never "owner".
CREATE FUNCTION public.pm_decision_actor_label()
RETURNS text
LANGUAGE sql
STABLE
SET search_path = ''
AS $fn$
  SELECT CASE WHEN l IS NULL OR pg_catalog.lower(l) = 'owner' THEN 'agent' ELSE pg_catalog.left(l, 80) END
  FROM (SELECT nullif(pg_catalog.btrim(coalesce(pg_catalog.current_setting('pm_decisions.actor_label', true), '')), '') AS l) s;
$fn$;
REVOKE ALL ON FUNCTION public.pm_decision_actor_label() FROM PUBLIC, anon, authenticated, service_role;

-- ---------------------------------------------------------------------------- tables

-- One write-order key for comments and events: set by their guard triggers on insert, never by the caller.
CREATE SEQUENCE public.pm_decision_thread_seq;
REVOKE ALL ON SEQUENCE public.pm_decision_thread_seq FROM PUBLIC, anon, authenticated, service_role;

CREATE TABLE public.pm_decisions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  decision_number bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
  item_id uuid NOT NULL REFERENCES public.pm_backlog_items(id) ON DELETE RESTRICT,
  title text NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 300),
  context text NOT NULL DEFAULT '' CHECK (length(context) <= 20000),
  options jsonb NOT NULL CHECK (public.pm_decision_options_ok(options)),
  recommended_key text,
  status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'answered', 'withdrawn')),
  answer_choice text,
  answer_text text,
  answered_by uuid,
  answered_at timestamptz,
  answer_source text CHECK (answer_source IN ('owner_portal', 'imported')),
  created_by_kind text NOT NULL DEFAULT 'agent' CHECK (created_by_kind IN ('owner', 'agent')),
  created_by_id uuid,
  created_by_label text NOT NULL DEFAULT 'agent' CHECK (length(btrim(created_by_label)) BETWEEN 1 AND 80),
  last_activity_at timestamptz NOT NULL DEFAULT now(),
  last_activity_kind text NOT NULL DEFAULT 'created'
    CHECK (last_activity_kind IN ('created', 'edited', 'answered', 'answer_changed', 'reopened', 'withdrawn', 'comment')),
  last_activity_by text NOT NULL DEFAULT 'agent' CHECK (last_activity_by IN ('owner', 'agent')),
  last_owner_activity_at timestamptz,
  agent_seen_at timestamptz,
  legacy_ref text UNIQUE,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT pm_decisions_recommended_ck CHECK (
    recommended_key IS NULL OR options @> jsonb_build_array(jsonb_build_object('key', recommended_key))),
  CONSTRAINT pm_decisions_choice_ck CHECK (
    answer_choice IS NULL OR answer_choice = 'other' OR options @> jsonb_build_array(jsonb_build_object('key', answer_choice))),
  CONSTRAINT pm_decisions_other_text_ck CHECK (
    (answer_choice = 'other' AND answer_text IS NOT NULL AND length(btrim(answer_text)) BETWEEN 1 AND 4000)
    OR (answer_choice IS DISTINCT FROM 'other' AND answer_text IS NULL)),
  CONSTRAINT pm_decisions_state_ck CHECK (
    (status = 'answered' AND answer_choice IS NOT NULL AND answered_at IS NOT NULL AND answer_source IS NOT NULL
       AND (answer_source = 'imported' OR answered_by IS NOT NULL))
    OR (status <> 'answered' AND answer_choice IS NULL AND answer_text IS NULL AND answered_by IS NULL
       AND answered_at IS NULL AND answer_source IS NULL)),
  CONSTRAINT pm_decisions_creator_ck CHECK (created_by_kind = 'owner' OR created_by_id IS NULL)
);
CREATE INDEX idx_pm_decisions_item ON public.pm_decisions (item_id);
CREATE INDEX idx_pm_decisions_status_activity ON public.pm_decisions (status, last_activity_at DESC);

CREATE TABLE public.pm_decision_comments (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  decision_id uuid NOT NULL REFERENCES public.pm_decisions(id) ON DELETE RESTRICT,
  seq bigint NOT NULL UNIQUE DEFAULT nextval('public.pm_decision_thread_seq'),
  author_kind text NOT NULL DEFAULT 'agent' CHECK (author_kind IN ('owner', 'agent')),
  author_id uuid,
  author_label text NOT NULL DEFAULT 'agent' CHECK (length(btrim(author_label)) BETWEEN 1 AND 80),
  body text NOT NULL CHECK (length(btrim(body)) BETWEEN 1 AND 20000),
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT pm_decision_comments_author_ck CHECK (author_kind = 'owner' OR author_id IS NULL)
);
CREATE INDEX idx_pm_decision_comments_decision ON public.pm_decision_comments (decision_id, seq);

CREATE TABLE public.pm_decision_events (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  decision_id uuid NOT NULL REFERENCES public.pm_decisions(id) ON DELETE RESTRICT,
  seq bigint NOT NULL UNIQUE DEFAULT nextval('public.pm_decision_thread_seq'),
  event_type text NOT NULL
    CHECK (event_type IN ('created', 'edited', 'answered', 'answer_changed', 'reopened', 'withdrawn')),
  actor_kind text NOT NULL CHECK (actor_kind IN ('owner', 'agent')),
  actor_id uuid,
  actor_label text,
  old_value jsonb,
  new_value jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT pm_decision_events_actor_ck CHECK (actor_kind = 'owner' OR actor_id IS NULL)
);
CREATE INDEX idx_pm_decision_events_decision ON public.pm_decision_events (decision_id, seq);

CREATE TABLE public.pm_decision_item_holds (
  item_id uuid PRIMARY KEY REFERENCES public.pm_backlog_items(id) ON DELETE RESTRICT,
  prev_status text NOT NULL,
  decision_id uuid NOT NULL REFERENCES public.pm_decisions(id) ON DELETE RESTRICT,
  created_at timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------- privileges and RLS

REVOKE ALL ON TABLE public.pm_decisions, public.pm_decision_comments, public.pm_decision_events,
  public.pm_decision_item_holds FROM PUBLIC, anon, authenticated, service_role;
REVOKE TRUNCATE ON TABLE public.pm_decisions, public.pm_decision_comments, public.pm_decision_events,
  public.pm_decision_item_holds FROM anon, authenticated;
GRANT SELECT ON TABLE public.pm_decisions, public.pm_decision_comments, public.pm_decision_events,
  public.pm_decision_item_holds TO authenticated, service_role;
REVOKE ALL ON SEQUENCE public.pm_decisions_decision_number_seq FROM PUBLIC, anon, authenticated, service_role;

ALTER TABLE public.pm_decisions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.pm_decision_comments ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.pm_decision_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.pm_decision_item_holds ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Internal users can read pm_decisions" ON public.pm_decisions
  FOR SELECT TO authenticated USING (EXISTS (SELECT 1 FROM public.internal_roles r WHERE r.user_id = (SELECT auth.uid())));
CREATE POLICY "Internal users can read pm_decision_comments" ON public.pm_decision_comments
  FOR SELECT TO authenticated USING (EXISTS (SELECT 1 FROM public.internal_roles r WHERE r.user_id = (SELECT auth.uid())));
CREATE POLICY "Internal users can read pm_decision_events" ON public.pm_decision_events
  FOR SELECT TO authenticated USING (EXISTS (SELECT 1 FROM public.internal_roles r WHERE r.user_id = (SELECT auth.uid())));
CREATE POLICY "Internal users can read pm_decision_item_holds" ON public.pm_decision_item_holds
  FOR SELECT TO authenticated USING (EXISTS (SELECT 1 FROM public.internal_roles r WHERE r.user_id = (SELECT auth.uid())));

-- ---------------------------------------------------------------------------- guard: pm_decisions

CREATE FUNCTION public.pm_decisions_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $fn$
DECLARE
  v_owner boolean := public.pm_decision_owner_path();
  v_kind text;
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'pm_decisions guard: decisions are never deleted' USING ERRCODE = '42501';
  END IF;

  IF TG_OP = 'INSERT' THEN
    IF pg_catalog.pg_trigger_depth() > 1 THEN
      RAISE EXCEPTION 'pm_decisions guard: insert from a trigger refused' USING ERRCODE = '42501';
    END IF;
    IF NEW.status IS DISTINCT FROM 'open' OR NEW.answer_choice IS NOT NULL OR NEW.answer_text IS NOT NULL
       OR NEW.answered_by IS NOT NULL OR NEW.answered_at IS NOT NULL OR NEW.answer_source IS NOT NULL THEN
      RAISE EXCEPTION 'pm_decisions guard: owner answer refused (a decision is created open, unanswered)' USING ERRCODE = '42501';
    END IF;
    IF NOT v_owner AND (NEW.created_by_kind = 'owner' OR NEW.created_by_id IS NOT NULL
                        OR NEW.last_owner_activity_at IS NOT NULL OR NEW.last_activity_by = 'owner'
                        OR pg_catalog.lower(pg_catalog.btrim(NEW.created_by_label)) = 'owner') THEN
      RAISE EXCEPTION 'pm_decisions guard: owner attribution refused' USING ERRCODE = '42501';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.pm_backlog_items i WHERE i.id = NEW.item_id AND i.deleted_at IS NULL) THEN
      RAISE EXCEPTION 'pm_decisions guard: the backlog item is missing or deleted' USING ERRCODE = '23503';
    END IF;
    v_kind := CASE WHEN v_owner THEN 'owner' ELSE 'agent' END;
    NEW.created_by_kind := v_kind;
    NEW.created_by_id := CASE WHEN v_owner THEN auth.uid() END;
    IF v_owner THEN
      NEW.created_by_label := 'Owner';
    END IF;
    NEW.last_activity_at := now();
    NEW.last_activity_kind := 'created';
    NEW.last_activity_by := v_kind;
    NEW.last_owner_activity_at := CASE WHEN v_owner THEN now() END;
    NEW.created_at := now();
    NEW.updated_at := now();
    RETURN NEW;
  END IF;

  -- UPDATE: columns nobody changes
  IF NEW.id IS DISTINCT FROM OLD.id OR NEW.decision_number IS DISTINCT FROM OLD.decision_number
     OR NEW.item_id IS DISTINCT FROM OLD.item_id OR NEW.created_at IS DISTINCT FROM OLD.created_at
     OR NEW.created_by_kind IS DISTINCT FROM OLD.created_by_kind OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
     OR NEW.created_by_label IS DISTINCT FROM OLD.created_by_label OR NEW.legacy_ref IS DISTINCT FROM OLD.legacy_ref THEN
    RAISE EXCEPTION 'pm_decisions guard: item link, number and creator are fixed' USING ERRCODE = '42501';
  END IF;

  -- Nested (the comment trigger's activity bump): only the activity columns move; the owner one only on the owner path
  IF pg_catalog.pg_trigger_depth() > 1 THEN
    IF NEW.title IS DISTINCT FROM OLD.title OR NEW.context IS DISTINCT FROM OLD.context
       OR NEW.options IS DISTINCT FROM OLD.options OR NEW.recommended_key IS DISTINCT FROM OLD.recommended_key
       OR NEW.status IS DISTINCT FROM OLD.status OR NEW.answer_choice IS DISTINCT FROM OLD.answer_choice
       OR NEW.answer_text IS DISTINCT FROM OLD.answer_text OR NEW.answered_by IS DISTINCT FROM OLD.answered_by
       OR NEW.answered_at IS DISTINCT FROM OLD.answered_at OR NEW.answer_source IS DISTINCT FROM OLD.answer_source
       OR NEW.agent_seen_at IS DISTINCT FROM OLD.agent_seen_at THEN
      RAISE EXCEPTION 'pm_decisions guard: nested update may move only the activity columns' USING ERRCODE = '42501';
    END IF;
    IF NOT v_owner AND (NEW.last_owner_activity_at IS DISTINCT FROM OLD.last_owner_activity_at
                        OR NEW.last_activity_by = 'owner') THEN
      RAISE EXCEPTION 'pm_decisions guard: owner activity refused' USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
  END IF;

  -- Direct update: the activity columns belong to this trigger
  IF NEW.last_activity_at IS DISTINCT FROM OLD.last_activity_at OR NEW.last_activity_kind IS DISTINCT FROM OLD.last_activity_kind
     OR NEW.last_activity_by IS DISTINCT FROM OLD.last_activity_by
     OR NEW.last_owner_activity_at IS DISTINCT FROM OLD.last_owner_activity_at THEN
    RAISE EXCEPTION 'pm_decisions guard: activity columns are set by the trigger' USING ERRCODE = '42501';
  END IF;

  -- Owner-only: anything that touches the answer, and every status change except open -> withdrawn
  IF (NEW.status IS DISTINCT FROM OLD.status AND NOT (OLD.status = 'open' AND NEW.status = 'withdrawn'))
     OR NEW.answer_choice IS DISTINCT FROM OLD.answer_choice OR NEW.answer_text IS DISTINCT FROM OLD.answer_text
     OR NEW.answered_by IS DISTINCT FROM OLD.answered_by OR NEW.answered_at IS DISTINCT FROM OLD.answered_at
     OR NEW.answer_source IS DISTINCT FROM OLD.answer_source THEN
    IF NOT v_owner THEN
      RAISE EXCEPTION 'pm_decisions guard: owner answer refused' USING ERRCODE = '42501';
    END IF;
  END IF;

  -- Content is editable only while open
  IF OLD.status <> 'open' AND (NEW.title IS DISTINCT FROM OLD.title OR NEW.context IS DISTINCT FROM OLD.context
       OR NEW.options IS DISTINCT FROM OLD.options OR NEW.recommended_key IS DISTINCT FROM OLD.recommended_key) THEN
    RAISE EXCEPTION 'pm_decisions guard: content is fixed once answered or withdrawn' USING ERRCODE = '42501';
  END IF;

  v_kind := CASE WHEN v_owner THEN 'owner' ELSE 'agent' END;

  IF NEW.status IS DISTINCT FROM OLD.status THEN
    IF OLD.status = 'open' AND NEW.status = 'answered' THEN
      NEW.last_activity_kind := 'answered';
    ELSIF OLD.status = 'open' AND NEW.status = 'withdrawn' THEN
      NEW.last_activity_kind := 'withdrawn';
    ELSIF OLD.status IN ('answered', 'withdrawn') AND NEW.status = 'open' THEN
      NEW.last_activity_kind := 'reopened';
    ELSE
      RAISE EXCEPTION 'pm_decisions guard: status % -> % refused (reopen first)', OLD.status, NEW.status USING ERRCODE = '42501';
    END IF;
  ELSIF NEW.status = 'answered' AND (NEW.answer_choice IS DISTINCT FROM OLD.answer_choice OR NEW.answer_text IS DISTINCT FROM OLD.answer_text) THEN
    NEW.last_activity_kind := 'answer_changed';
  ELSIF NEW.title IS DISTINCT FROM OLD.title OR NEW.context IS DISTINCT FROM OLD.context
        OR NEW.options IS DISTINCT FROM OLD.options OR NEW.recommended_key IS DISTINCT FROM OLD.recommended_key THEN
    NEW.last_activity_kind := 'edited';
  ELSIF NEW.answered_by IS DISTINCT FROM OLD.answered_by OR NEW.answered_at IS DISTINCT FROM OLD.answered_at
        OR NEW.answer_source IS DISTINCT FROM OLD.answer_source THEN
    RAISE EXCEPTION 'pm_decisions guard: answer metadata is set by the trigger' USING ERRCODE = '42501';
  ELSE
    NEW.updated_at := now();
    RETURN NEW;   -- agent_seen_at only (or nothing): no activity
  END IF;

  -- The answer metadata is the trigger's, never the caller's
  IF NEW.status = 'answered' THEN
    NEW.answered_by := auth.uid();
    NEW.answered_at := now();
    NEW.answer_source := 'owner_portal';
  ELSE
    NEW.answered_by := NULL;
    NEW.answered_at := NULL;
    NEW.answer_source := NULL;
  END IF;
  NEW.last_activity_at := now();
  NEW.last_activity_by := v_kind;
  IF v_owner THEN
    NEW.last_owner_activity_at := now();
  END IF;
  NEW.updated_at := now();
  RETURN NEW;
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_decisions_guard() FROM PUBLIC, anon, authenticated, service_role;

-- ---------------------------------------------------------------------------- events and the status link

CREATE FUNCTION public.pm_decision_answer_json(p_options jsonb, p_choice text, p_text text)
RETURNS jsonb
LANGUAGE sql
IMMUTABLE
SET search_path = ''
AS $fn$
  SELECT CASE WHEN p_choice IS NULL THEN NULL ELSE pg_catalog.jsonb_build_object(
    'choice', p_choice,
    'label', CASE WHEN p_choice = 'other' THEN 'Other'
                  ELSE (SELECT e ->> 'label' FROM pg_catalog.jsonb_array_elements(p_options) AS t(e) WHERE e ->> 'key' = p_choice LIMIT 1) END,
    'text', p_text) END;
$fn$;
REVOKE ALL ON FUNCTION public.pm_decision_answer_json(jsonb, text, text) FROM PUBLIC, anon, authenticated, service_role;

-- Both link functions lock the item row first, so an open and a close on one item run one after the other.
CREATE FUNCTION public.pm_decision_link_open(p_item_id uuid, p_decision_id uuid, p_actor uuid)
RETURNS void
LANGUAGE plpgsql
SET search_path = ''
AS $fn$
DECLARE v_status text; v_deleted timestamptz;
BEGIN
  SELECT i.status, i.deleted_at INTO v_status, v_deleted FROM public.pm_backlog_items i WHERE i.id = p_item_id FOR UPDATE;
  IF v_status IS NULL OR v_deleted IS NOT NULL OR v_status IN ('waiting_for_user', 'completed', 'obsolete')
     OR EXISTS (SELECT 1 FROM public.pm_decision_item_holds h WHERE h.item_id = p_item_id) THEN
    RETURN;
  END IF;
  INSERT INTO public.pm_decision_item_holds (item_id, prev_status, decision_id) VALUES (p_item_id, v_status, p_decision_id);
  UPDATE public.pm_backlog_items SET status = 'waiting_for_user' WHERE id = p_item_id;
  INSERT INTO public.pm_events (item_id, actor_id, event_type, old_value, new_value, metadata)
  VALUES (p_item_id, p_actor, 'status_changed', v_status, 'waiting_for_user',
          pg_catalog.jsonb_build_object('source', 'pm_decisions', 'decision_id', p_decision_id));
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_decision_link_open(uuid, uuid, uuid) FROM PUBLIC, anon, authenticated, service_role;

CREATE FUNCTION public.pm_decision_link_close(p_item_id uuid, p_decision_id uuid, p_actor uuid)
RETURNS void
LANGUAGE plpgsql
SET search_path = ''
AS $fn$
DECLARE v_status text; v_prev text;
BEGIN
  SELECT i.status INTO v_status FROM public.pm_backlog_items i WHERE i.id = p_item_id FOR UPDATE;
  IF EXISTS (SELECT 1 FROM public.pm_decisions d WHERE d.item_id = p_item_id AND d.status = 'open') THEN
    RETURN;
  END IF;
  SELECT h.prev_status INTO v_prev FROM public.pm_decision_item_holds h WHERE h.item_id = p_item_id;
  IF v_prev IS NULL THEN
    RETURN;
  END IF;
  DELETE FROM public.pm_decision_item_holds WHERE item_id = p_item_id;
  IF v_status = 'waiting_for_user' THEN
    UPDATE public.pm_backlog_items SET status = v_prev WHERE id = p_item_id;
    INSERT INTO public.pm_events (item_id, actor_id, event_type, old_value, new_value, metadata)
    VALUES (p_item_id, p_actor, 'status_changed', 'waiting_for_user', v_prev,
            pg_catalog.jsonb_build_object('source', 'pm_decisions', 'decision_id', p_decision_id));
  END IF;
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_decision_link_close(uuid, uuid, uuid) FROM PUBLIC, anon, authenticated, service_role;

-- SECURITY DEFINER: the event, hold and item writes do not depend on the privileges of whoever fired the trigger.
CREATE FUNCTION public.pm_decisions_after()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $fn$
DECLARE
  v_owner boolean;
  v_kind text;
  v_actor uuid;
  v_label text;
BEGIN
  IF pg_catalog.pg_trigger_depth() > 1 THEN
    RETURN NULL;   -- the comment trigger's activity bump: no event, no link change
  END IF;
  v_owner := public.pm_decision_owner_path();
  v_kind := CASE WHEN v_owner THEN 'owner' ELSE 'agent' END;
  v_actor := CASE WHEN v_owner THEN auth.uid() END;
  IF TG_OP = 'INSERT' THEN
    v_label := CASE WHEN v_owner THEN NULL ELSE NEW.created_by_label END;
    INSERT INTO public.pm_decision_events (decision_id, event_type, actor_kind, actor_id, actor_label, new_value)
    VALUES (NEW.id, 'created', v_kind, v_actor, v_label,
            pg_catalog.jsonb_build_object('title', NEW.title, 'options', NEW.options, 'recommended_key', NEW.recommended_key));
    PERFORM public.pm_decision_link_open(NEW.item_id, NEW.id, v_actor);
    RETURN NULL;
  END IF;
  IF NEW.status IS NOT DISTINCT FROM OLD.status AND NEW.answer_choice IS NOT DISTINCT FROM OLD.answer_choice
     AND NEW.answer_text IS NOT DISTINCT FROM OLD.answer_text AND NEW.title IS NOT DISTINCT FROM OLD.title
     AND NEW.context IS NOT DISTINCT FROM OLD.context AND NEW.options IS NOT DISTINCT FROM OLD.options
     AND NEW.recommended_key IS NOT DISTINCT FROM OLD.recommended_key THEN
    RETURN NULL;   -- agent_seen_at only
  END IF;
  v_label := CASE WHEN v_owner THEN NULL ELSE public.pm_decision_actor_label() END;
  INSERT INTO public.pm_decision_events (decision_id, event_type, actor_kind, actor_id, actor_label, old_value, new_value)
  VALUES (NEW.id, NEW.last_activity_kind, v_kind, v_actor, v_label,
          CASE WHEN NEW.last_activity_kind = 'edited'
               THEN pg_catalog.jsonb_build_object('title', OLD.title, 'context', OLD.context, 'options', OLD.options, 'recommended_key', OLD.recommended_key)
               ELSE pg_catalog.jsonb_build_object('status', OLD.status, 'answer', public.pm_decision_answer_json(OLD.options, OLD.answer_choice, OLD.answer_text)) END,
          CASE WHEN NEW.last_activity_kind = 'edited'
               THEN pg_catalog.jsonb_build_object('title', NEW.title, 'context', NEW.context, 'options', NEW.options, 'recommended_key', NEW.recommended_key)
               ELSE pg_catalog.jsonb_build_object('status', NEW.status, 'answer', public.pm_decision_answer_json(NEW.options, NEW.answer_choice, NEW.answer_text)) END);
  IF OLD.status = 'open' AND NEW.status <> 'open' THEN
    PERFORM public.pm_decision_link_close(NEW.item_id, NEW.id, v_actor);
  ELSIF OLD.status <> 'open' AND NEW.status = 'open' THEN
    PERFORM public.pm_decision_link_open(NEW.item_id, NEW.id, v_actor);
  END IF;
  RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_decisions_after() FROM PUBLIC, anon, authenticated, service_role;

-- ---------------------------------------------------------------------------- guard: comments, events, holds

CREATE FUNCTION public.pm_decision_comments_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $fn$
DECLARE v_owner boolean := public.pm_decision_owner_path();
BEGIN
  IF TG_OP <> 'INSERT' THEN
    RAISE EXCEPTION 'pm_decision_comments guard: comments are never changed or deleted' USING ERRCODE = '42501';
  END IF;
  IF pg_catalog.pg_trigger_depth() > 1 THEN
    RAISE EXCEPTION 'pm_decision_comments guard: insert from a trigger refused' USING ERRCODE = '42501';
  END IF;
  IF v_owner THEN
    NEW.author_kind := 'owner';
    NEW.author_id := auth.uid();
    NEW.author_label := 'Owner';
  ELSE
    IF NEW.author_kind = 'owner' OR NEW.author_id IS NOT NULL OR pg_catalog.lower(pg_catalog.btrim(NEW.author_label)) = 'owner' THEN
      RAISE EXCEPTION 'pm_decision_comments guard: owner-attributed comment refused' USING ERRCODE = '42501';
    END IF;
    NEW.author_kind := 'agent';
  END IF;
  NEW.seq := pg_catalog.nextval('public.pm_decision_thread_seq');
  NEW.created_at := now();
  RETURN NEW;
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_decision_comments_guard() FROM PUBLIC, anon, authenticated, service_role;

-- SECURITY DEFINER for the same reason as pm_decisions_after.
CREATE FUNCTION public.pm_decision_comments_after()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $fn$
BEGIN
  UPDATE public.pm_decisions d
  SET last_activity_at = NEW.created_at,
      last_activity_kind = 'comment',
      last_activity_by = NEW.author_kind,
      last_owner_activity_at = CASE WHEN NEW.author_kind = 'owner' THEN NEW.created_at ELSE d.last_owner_activity_at END,
      updated_at = now()
  WHERE d.id = NEW.decision_id;
  RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_decision_comments_after() FROM PUBLIC, anon, authenticated, service_role;

-- Events and holds are written by the triggers above only (one level down); a direct write is refused.
CREATE FUNCTION public.pm_decision_trigger_only()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $fn$
BEGIN
  IF TG_OP = 'UPDATE' AND TG_TABLE_NAME = 'pm_decision_events' THEN
    RAISE EXCEPTION 'pm_decision_events guard: events are never changed' USING ERRCODE = '42501';
  END IF;
  IF TG_OP = 'DELETE' AND TG_TABLE_NAME = 'pm_decision_events' THEN
    RAISE EXCEPTION 'pm_decision_events guard: events are never deleted' USING ERRCODE = '42501';
  END IF;
  IF pg_catalog.pg_trigger_depth() < 2 THEN
    RAISE EXCEPTION '% guard: written by the decision triggers only', TG_TABLE_NAME USING ERRCODE = '42501';
  END IF;
  IF TG_OP = 'INSERT' AND TG_TABLE_NAME = 'pm_decision_events' THEN
    IF NEW.actor_kind = 'owner' AND NOT public.pm_decision_owner_path() THEN
      RAISE EXCEPTION 'pm_decision_events guard: owner-attributed event refused' USING ERRCODE = '42501';
    END IF;
    NEW.seq := pg_catalog.nextval('public.pm_decision_thread_seq');
  END IF;
  IF TG_OP = 'DELETE' THEN
    RETURN OLD;
  END IF;
  RETURN NEW;
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_decision_trigger_only() FROM PUBLIC, anon, authenticated, service_role;

CREATE FUNCTION public.pm_decision_no_truncate()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $fn$
BEGIN
  RAISE EXCEPTION '% guard: TRUNCATE refused', TG_TABLE_NAME USING ERRCODE = '42501';
END
$fn$;
REVOKE ALL ON FUNCTION public.pm_decision_no_truncate() FROM PUBLIC, anon, authenticated, service_role;

-- ---------------------------------------------------------------------------- triggers (fire in every replication mode)

CREATE TRIGGER pm_decisions_guard BEFORE INSERT OR UPDATE OR DELETE ON public.pm_decisions
  FOR EACH ROW EXECUTE FUNCTION public.pm_decisions_guard();
CREATE TRIGGER pm_decisions_after AFTER INSERT OR UPDATE ON public.pm_decisions
  FOR EACH ROW EXECUTE FUNCTION public.pm_decisions_after();
CREATE TRIGGER pm_decisions_no_truncate BEFORE TRUNCATE ON public.pm_decisions
  FOR EACH STATEMENT EXECUTE FUNCTION public.pm_decision_no_truncate();

CREATE TRIGGER pm_decision_comments_guard BEFORE INSERT OR UPDATE OR DELETE ON public.pm_decision_comments
  FOR EACH ROW EXECUTE FUNCTION public.pm_decision_comments_guard();
CREATE TRIGGER pm_decision_comments_after AFTER INSERT ON public.pm_decision_comments
  FOR EACH ROW EXECUTE FUNCTION public.pm_decision_comments_after();
CREATE TRIGGER pm_decision_comments_no_truncate BEFORE TRUNCATE ON public.pm_decision_comments
  FOR EACH STATEMENT EXECUTE FUNCTION public.pm_decision_no_truncate();

CREATE TRIGGER pm_decision_events_guard BEFORE INSERT OR UPDATE OR DELETE ON public.pm_decision_events
  FOR EACH ROW EXECUTE FUNCTION public.pm_decision_trigger_only();
CREATE TRIGGER pm_decision_events_no_truncate BEFORE TRUNCATE ON public.pm_decision_events
  FOR EACH STATEMENT EXECUTE FUNCTION public.pm_decision_no_truncate();

CREATE TRIGGER pm_decision_item_holds_guard BEFORE INSERT OR UPDATE OR DELETE ON public.pm_decision_item_holds
  FOR EACH ROW EXECUTE FUNCTION public.pm_decision_trigger_only();
CREATE TRIGGER pm_decision_item_holds_no_truncate BEFORE TRUNCATE ON public.pm_decision_item_holds
  FOR EACH STATEMENT EXECUTE FUNCTION public.pm_decision_no_truncate();

ALTER TABLE public.pm_decisions ENABLE ALWAYS TRIGGER pm_decisions_guard;
ALTER TABLE public.pm_decisions ENABLE ALWAYS TRIGGER pm_decisions_after;
ALTER TABLE public.pm_decisions ENABLE ALWAYS TRIGGER pm_decisions_no_truncate;
ALTER TABLE public.pm_decision_comments ENABLE ALWAYS TRIGGER pm_decision_comments_guard;
ALTER TABLE public.pm_decision_comments ENABLE ALWAYS TRIGGER pm_decision_comments_after;
ALTER TABLE public.pm_decision_comments ENABLE ALWAYS TRIGGER pm_decision_comments_no_truncate;
ALTER TABLE public.pm_decision_events ENABLE ALWAYS TRIGGER pm_decision_events_guard;
ALTER TABLE public.pm_decision_events ENABLE ALWAYS TRIGGER pm_decision_events_no_truncate;
ALTER TABLE public.pm_decision_item_holds ENABLE ALWAYS TRIGGER pm_decision_item_holds_guard;
ALTER TABLE public.pm_decision_item_holds ENABLE ALWAYS TRIGGER pm_decision_item_holds_no_truncate;
