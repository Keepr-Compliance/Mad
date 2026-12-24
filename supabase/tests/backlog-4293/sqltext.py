"""BACKLOG-4293 P1: the SQL text of migration 20261230100000 (brokerage groups: tables, write functions, the group
predicate) and its rollback. Imported by gen.py, which assembles, pins and checks it; nothing here writes a file.

Every function statement ends in a line '$fn$;' followed by its REVOKE / GRANT lines (gen.py's static rules hold that).
Anchors in /*TAG:name*/ comments are where the mutation controls edit; they are part of the pinned bodies.
"""

V = '20261230100000'
NAME = 'backlog_4293_groups'
PREV = '20261220190000'   # the last migration on int-portal/brokerage-groups (BACKLOG-4276 T5)

TABLES = ('public.organization_groups', 'public.organization_group_members')

TABLES_SQL = """CREATE TABLE public.organization_groups (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES public.organizations (id) ON DELETE CASCADE,
  name            text NOT NULL,
  archived_at     timestamptz,
  created_by      uuid,
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_by      uuid,
  updated_at      timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT organization_groups_name_check
    CHECK (name = btrim(name) AND char_length(name) BETWEEN 1 AND 80 AND name !~ '[[:cntrl:]]'),
  CONSTRAINT organization_groups_org_id_key UNIQUE (organization_id, id)
);
CREATE UNIQUE INDEX organization_groups_live_name_key
  ON public.organization_groups (organization_id, lower(name)) WHERE archived_at IS NULL;
CREATE INDEX organization_groups_org_live_idx
  ON public.organization_groups (organization_id) WHERE archived_at IS NULL;
CREATE TABLE public.organization_group_members (
  organization_id uuid NOT NULL,
  group_id        uuid NOT NULL,
  user_id         uuid NOT NULL,
  group_role      text NOT NULL,
  added_by        uuid,
  added_at        timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT organization_group_members_pkey PRIMARY KEY (group_id, user_id),
  CONSTRAINT organization_group_members_role_check CHECK (group_role IN ('agent', 'broker', 'admin')),
  CONSTRAINT organization_group_members_group_fkey FOREIGN KEY (organization_id, group_id)
    REFERENCES public.organization_groups (organization_id, id) ON DELETE CASCADE,
  CONSTRAINT organization_group_members_member_fkey FOREIGN KEY (organization_id, user_id)
    REFERENCES public.organization_members (organization_id, user_id) ON DELETE CASCADE ON UPDATE CASCADE
);
CREATE INDEX organization_group_members_org_user_idx
  ON public.organization_group_members (organization_id, user_id);
ALTER TABLE public.organization_groups ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.organization_group_members ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.organization_groups FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON TABLE public.organization_group_members FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON TABLE public.organization_groups TO authenticated;
GRANT SELECT ON TABLE public.organization_group_members TO authenticated;
CREATE POLICY organization_groups_select ON public.organization_groups
  FOR SELECT TO authenticated
  USING (
    organization_id IN (
      SELECT m.organization_id
        FROM public.organization_members m
       WHERE m.user_id = (SELECT auth.uid())
         AND m.role IN ('admin', 'it_admin')
         AND public.member_status_grants_access(m.license_status))
    OR EXISTS (
      SELECT 1
        FROM public.organization_group_members gm
       WHERE gm.group_id = organization_groups.id
         AND gm.user_id = (SELECT auth.uid()))
  );
COMMENT ON TABLE public.organization_groups IS 'BACKLOG-4293: named groups inside one brokerage. Written only by the group functions.';
COMMENT ON TABLE public.organization_group_members IS 'BACKLOG-4293: who is in a group, as agent, broker or admin. Written only by the group functions.';
"""

# created after the functions (it calls one). Who reads a membership row: the person himself, a brokerage admin / IT admin,
# and (owner ruling q37 item 4) a reviewer of that live group. The third arm goes through a SECURITY DEFINER set function:
# a subquery on organization_group_members inside its own policy would recurse.
MEMBERS_POLICY = """CREATE POLICY organization_group_members_select ON public.organization_group_members
  FOR SELECT TO authenticated
  USING (
    user_id = (SELECT auth.uid())
    OR organization_id IN (
      SELECT m.organization_id
        FROM public.organization_members m
       WHERE m.user_id = (SELECT auth.uid())
         AND m.role IN ('admin', 'it_admin')
         AND public.member_status_grants_access(m.license_status))
    OR group_id IN (SELECT public.my_reviewed_organization_groups())
  );
"""

# ------------------------------------------------------------------------------------------------ functions
# name -> (signature, statement). Statement order is creation order (a function is created after the ones it calls).
F = {}

F['_org_group_admin_ok'] = ('public._org_group_admin_ok(uuid,uuid)', """CREATE OR REPLACE FUNCTION public._org_group_admin_ok(p_uid uuid, p_org uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $fn$
  SELECT p_uid IS NOT NULL AND p_org IS NOT NULL AND EXISTS (
    SELECT 1
      FROM public.organization_members m
      JOIN public.organizations o ON o.id = m.organization_id
     WHERE m.organization_id = p_org                                                               /*GADMIN:org*/
       AND m.user_id = p_uid                                                                       /*GADMIN:user*/
       AND m.role IN ('admin', 'it_admin')                                                         /*GADMIN:role*/
       AND public.member_status_grants_access(m.license_status)                                    /*GADMIN:active*/
       AND o.personal_owner_user_id IS NULL)                                                       /*GADMIN:brokerage*/
$fn$;
REVOKE ALL ON FUNCTION public._org_group_admin_ok(uuid, uuid) FROM PUBLIC, anon, authenticated, service_role;
""")

F['_org_group_clause'] = ('public._org_group_clause(uuid,uuid,uuid)', """CREATE OR REPLACE FUNCTION public._org_group_clause(p_viewer uuid, p_org uuid, p_submitter uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $fn$
  SELECT p_viewer IS NOT NULL AND p_org IS NOT NULL AND (
    p_submitter IS NOT DISTINCT FROM p_viewer                                                      /*GC:own*/
    OR EXISTS (SELECT 1 FROM public.organization_members w                                         /*GC:wide*/
             WHERE w.organization_id = p_org AND w.user_id = p_viewer AND w.role IN ('admin', 'it_admin'))
    OR NOT EXISTS (SELECT 1 FROM public.organization_groups z                                      /*GC:no_groups*/
                    WHERE z.organization_id = p_org
                      AND z.archived_at IS NULL)                                                   /*GC:no_groups_live*/
    OR EXISTS (SELECT 1
                 FROM public.organization_group_members r
                 JOIN public.organization_groups g ON g.id = r.group_id AND g.organization_id = r.organization_id
                 JOIN public.organization_group_members a ON a.group_id = r.group_id
                WHERE r.organization_id = p_org                                                    /*GC:org*/
                  AND r.user_id = p_viewer                                                         /*GC:viewer*/
                  AND r.group_role IN ('broker', 'admin')                                          /*GC:reviewer_role*/
                  AND g.archived_at IS NULL                                                        /*GC:live*/
                  AND a.user_id = p_submitter))                                                    /*GC:submitter*/
$fn$;
REVOKE ALL ON FUNCTION public._org_group_clause(uuid, uuid, uuid) FROM PUBLIC, anon, authenticated, service_role;
""")

F['can_review_submission_of'] = ('public.can_review_submission_of(uuid,uuid)', """CREATE OR REPLACE FUNCTION public.can_review_submission_of(p_org_id uuid, p_submitter uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $fn$
  SELECT public.can_review_submission(p_org_id)                                                    /*CRO:gate*/
     AND public._org_group_clause((SELECT auth.uid()), p_org_id, p_submitter)                      /*CRO:clause*/
$fn$;
REVOKE ALL ON FUNCTION public.can_review_submission_of(uuid, uuid) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.can_review_submission_of(uuid, uuid) TO authenticated;
""")

# the live groups the caller reviews: an active broker / admin of the brokerage (can_review_submission) listed as broker or
# admin in the group. Caller-bound, no parameter. Read by the membership SELECT policy.
F['my_reviewed_organization_groups'] = ('public.my_reviewed_organization_groups()', """CREATE OR REPLACE FUNCTION public.my_reviewed_organization_groups()
RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $fn$
  SELECT v.group_id
    FROM public.organization_group_members v
    JOIN public.organization_groups lg ON lg.id = v.group_id AND lg.organization_id = v.organization_id
   WHERE v.user_id = (SELECT auth.uid())                                                           /*RG:viewer*/
     AND v.group_role IN ('broker', 'admin')                                                       /*RG:role*/
     AND lg.archived_at IS NULL                                                                    /*RG:live*/
     AND public.can_review_submission(v.organization_id)                                           /*RG:gate*/
$fn$;
REVOKE ALL ON FUNCTION public.my_reviewed_organization_groups() FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.my_reviewed_organization_groups() TO authenticated;
""")

F['create_organization_group'] = ('public.create_organization_group(uuid,text)', """CREATE OR REPLACE FUNCTION public.create_organization_group(p_org uuid, p_name text)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$
DECLARE
  v_uid  uuid := auth.uid();
  v_name text := btrim(coalesce(p_name, ''));
  v_id   uuid;
BEGIN
  IF v_uid IS NULL THEN
    RETURN jsonb_build_object('ok', false, 'error', 'not_signed_in');
  END IF;
  IF NOT public._org_group_admin_ok(v_uid, p_org) THEN                                             /*GW:create_caller*/
    RETURN jsonb_build_object('ok', false, 'error', 'not_allowed');
  END IF;
  IF char_length(v_name) NOT BETWEEN 1 AND 80 OR v_name ~ '[[:cntrl:]]' THEN
    RETURN jsonb_build_object('ok', false, 'error', 'invalid_name');
  END IF;
  IF EXISTS (SELECT 1 FROM public.organization_groups g
              WHERE g.organization_id = p_org AND g.archived_at IS NULL AND lower(g.name) = lower(v_name)) THEN
    RETURN jsonb_build_object('ok', false, 'error', 'name_taken');
  END IF;
  INSERT INTO public.organization_groups (organization_id, name, created_by, updated_by)
  VALUES (p_org, v_name, v_uid, v_uid)
  RETURNING id INTO v_id;
  RETURN jsonb_build_object('ok', true, 'group_id', v_id);
EXCEPTION WHEN unique_violation THEN
  RETURN jsonb_build_object('ok', false, 'error', 'name_taken');
END
$fn$;
REVOKE ALL ON FUNCTION public.create_organization_group(uuid, text) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.create_organization_group(uuid, text) TO authenticated;
""")

F['rename_organization_group'] = ('public.rename_organization_group(uuid,text)', """CREATE OR REPLACE FUNCTION public.rename_organization_group(p_group uuid, p_name text)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$
DECLARE
  v_uid  uuid := auth.uid();
  v_name text := btrim(coalesce(p_name, ''));
  v_org  uuid;
  v_arch timestamptz;
BEGIN
  IF v_uid IS NULL THEN
    RETURN jsonb_build_object('ok', false, 'error', 'not_signed_in');
  END IF;
  SELECT g.organization_id, g.archived_at INTO v_org, v_arch
    FROM public.organization_groups g
   WHERE g.id = p_group
     AND public._org_group_admin_ok(v_uid, g.organization_id)                                      /*GW:rename_caller*/
     FOR UPDATE;
  IF NOT FOUND THEN
    RETURN jsonb_build_object('ok', false, 'error', 'not_found');
  END IF;
  IF v_arch IS NOT NULL THEN
    RETURN jsonb_build_object('ok', false, 'error', 'archived');
  END IF;
  IF char_length(v_name) NOT BETWEEN 1 AND 80 OR v_name ~ '[[:cntrl:]]' THEN
    RETURN jsonb_build_object('ok', false, 'error', 'invalid_name');
  END IF;
  IF EXISTS (SELECT 1 FROM public.organization_groups g
              WHERE g.organization_id = v_org AND g.archived_at IS NULL AND lower(g.name) = lower(v_name)
                AND g.id <> p_group) THEN
    RETURN jsonb_build_object('ok', false, 'error', 'name_taken');
  END IF;
  UPDATE public.organization_groups g
     SET name = v_name, updated_by = v_uid, updated_at = now()
   WHERE g.id = p_group;
  RETURN jsonb_build_object('ok', true, 'group_id', p_group);
EXCEPTION WHEN unique_violation THEN
  RETURN jsonb_build_object('ok', false, 'error', 'name_taken');
END
$fn$;
REVOKE ALL ON FUNCTION public.rename_organization_group(uuid, text) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.rename_organization_group(uuid, text) TO authenticated;
""")

F['archive_organization_group'] = ('public.archive_organization_group(uuid)', """CREATE OR REPLACE FUNCTION public.archive_organization_group(p_group uuid)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$
DECLARE
  v_uid  uuid := auth.uid();
  v_arch timestamptz;
BEGIN
  IF v_uid IS NULL THEN
    RETURN jsonb_build_object('ok', false, 'error', 'not_signed_in');
  END IF;
  SELECT g.archived_at INTO v_arch
    FROM public.organization_groups g
   WHERE g.id = p_group
     AND public._org_group_admin_ok(v_uid, g.organization_id)                                      /*GW:archive_caller*/
     FOR UPDATE;
  IF NOT FOUND THEN
    RETURN jsonb_build_object('ok', false, 'error', 'not_found');
  END IF;
  IF v_arch IS NOT NULL THEN
    RETURN jsonb_build_object('ok', true, 'group_id', p_group, 'already_archived', true);
  END IF;
  UPDATE public.organization_groups g
     SET archived_at = now(), updated_by = v_uid, updated_at = now()
   WHERE g.id = p_group;
  RETURN jsonb_build_object('ok', true, 'group_id', p_group, 'already_archived', false);
END
$fn$;
REVOKE ALL ON FUNCTION public.archive_organization_group(uuid) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.archive_organization_group(uuid) TO authenticated;
""")

F['set_organization_group_members'] = ('public.set_organization_group_members(uuid,jsonb)', """CREATE OR REPLACE FUNCTION public.set_organization_group_members(p_group uuid, p_members jsonb)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$
DECLARE
  v_uid      uuid := auth.uid();
  v_org      uuid;
  v_arch     timestamptz;
  v_n        integer;
  v_distinct integer;
  v_valid    boolean;
BEGIN
  IF v_uid IS NULL THEN
    RETURN jsonb_build_object('ok', false, 'error', 'not_signed_in');
  END IF;
  SELECT g.organization_id, g.archived_at INTO v_org, v_arch
    FROM public.organization_groups g
   WHERE g.id = p_group
     AND public._org_group_admin_ok(v_uid, g.organization_id)                                      /*GW:set_caller*/
     FOR UPDATE;
  IF NOT FOUND THEN
    RETURN jsonb_build_object('ok', false, 'error', 'not_found');
  END IF;
  IF v_arch IS NOT NULL THEN
    RETURN jsonb_build_object('ok', false, 'error', 'archived');
  END IF;
  IF p_members IS NULL OR jsonb_typeof(p_members) <> 'array' OR jsonb_array_length(p_members) > 500 THEN
    RETURN jsonb_build_object('ok', false, 'error', 'invalid_members');
  END IF;
  SELECT count(*), count(DISTINCT lower(e ->> 'user_id')),
         coalesce(bool_and(jsonb_typeof(e) = 'object'
                           AND coalesce(e ->> 'user_id', '') ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
                           AND coalesce(e ->> 'group_role', '') IN ('agent', 'broker', 'admin')), true)
    INTO v_n, v_distinct, v_valid
    FROM jsonb_array_elements(p_members) e;
  IF NOT v_valid OR v_n <> v_distinct THEN
    RETURN jsonb_build_object('ok', false, 'error', 'invalid_members');
  END IF;
  IF EXISTS (SELECT 1 FROM jsonb_array_elements(p_members) e                                       /*GW:set_in_org*/
              WHERE NOT EXISTS (SELECT 1 FROM public.organization_members m
                                 WHERE m.organization_id = v_org AND m.user_id = (e ->> 'user_id')::uuid)) THEN
    RETURN jsonb_build_object('ok', false, 'error', 'member_not_in_org');
  END IF;
  IF EXISTS (SELECT 1 FROM jsonb_array_elements(p_members) e                                       /*GW:set_role*/
              WHERE e ->> 'group_role' IN ('broker', 'admin')
                AND NOT EXISTS (SELECT 1 FROM public.organization_members m
                                 WHERE m.organization_id = v_org AND m.user_id = (e ->> 'user_id')::uuid
                                   AND m.role IN ('broker', 'admin'))) THEN
    RETURN jsonb_build_object('ok', false, 'error', 'role_not_allowed');
  END IF;
  DELETE FROM public.organization_group_members gm
   WHERE gm.group_id = p_group
     AND gm.user_id NOT IN (SELECT (e ->> 'user_id')::uuid FROM jsonb_array_elements(p_members) e);
  INSERT INTO public.organization_group_members AS t (organization_id, group_id, user_id, group_role, added_by)
  SELECT v_org, p_group, (e ->> 'user_id')::uuid, e ->> 'group_role', v_uid
    FROM jsonb_array_elements(p_members) e
  ON CONFLICT (group_id, user_id) DO UPDATE
     SET group_role = excluded.group_role, added_by = excluded.added_by, added_at = now()
   WHERE t.group_role IS DISTINCT FROM excluded.group_role;
  UPDATE public.organization_groups g
     SET updated_by = v_uid, updated_at = now()
   WHERE g.id = p_group;
  RETURN jsonb_build_object('ok', true, 'group_id', p_group, 'members', v_n);
END
$fn$;
REVOKE ALL ON FUNCTION public.set_organization_group_members(uuid, jsonb) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.set_organization_group_members(uuid, jsonb) TO authenticated;
""")

# EXECUTE per role after the migration (gen.py checks the GRANT lines against this, and the post-check reads it live)
EXEC = {n: (n in ('can_review_submission_of', 'my_reviewed_organization_groups', 'create_organization_group', 'rename_organization_group',
                  'archive_organization_group', 'set_organization_group_members')) for n in F}
SECDEF = {n: not n.startswith('_') for n in F}
