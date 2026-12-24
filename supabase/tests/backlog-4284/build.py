"""BACKLOG-4284 PR-1: builds the rolled-back hosted-test calls for migration 20261217100000.

Every call file is ONE transaction that ends in RAISE EXCEPTION: nothing it does persists. It applies the migration
text (post-check included), makes its own fixtures (invented '@example.test' users, organizations, members, connections
and templates; ids from gen_random_uuid()), runs the checks, and returns them in the text of its final RAISE
('CONTROLS-ANSWER {...}'). A mutation unit replaces ONE function inside a subtransaction (as that function's owner),
runs the same checks, and undoes itself; each replacement is an exact-text edit of the migration's statement that
stops this script when it matches anything other than exactly once.

Usage (from the repo root):
  python3 -I supabase/tests/backlog-4284/build.py write    writes the call files
  python3 -I supabase/tests/backlog-4284/build.py check    exits 1 when a written file differs from what write makes, or
                                                           when a PR-2 call has an UPDATE / DELETE that is not keyed
  python3 -I supabase/tests/backlog-4284/build.py selftest [--control-green-ok]   the keyed-statement check on planted
                                                           texts (with --control-green-ok one case expects the wrong
                                                           verdict, so it must exit 1)
PR-2's calls (harness-4284w-*.sql, footprint-pr2.txt) are built by build_pr2.py.
"""
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
MIG = 'supabase/migrations/20261217100000_backlog_4284_templates_read_side.sql'
CORPUS = 'supabase/tests/backlog-4284/org-pick-corpus.json'
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8', newline='').read()

MIGRATION = rd(MIG)
MIG_MD5 = hashlib.md5(MIGRATION.encode('utf-8')).hexdigest()
OWNER = {'_mcp_r_list_templates': 'mcp_reader'}


def statement(fn):
    """the migration's CREATE statement of public.<fn>, through its closing $fn$;"""
    m = re.findall(r'CREATE OR REPLACE FUNCTION public\.' + re.escape(fn) + r'\(.*?\$fn\$;', MIGRATION, re.S)
    assert len(m) == 1, ('statement not found exactly once', fn, len(m))
    return m[0]


def mutate(fn, old, new):
    """old/new: one text, or lists of texts replaced pairwise; each old must match exactly once"""
    s = statement(fn)
    for o, n in (zip(old, new) if isinstance(old, list) else [(old, new)]):
        assert s.count(o) == 1, ('MUTATION MATCHED', s.count(o), 'times, not once', fn, o)
        s = s.replace(o, n)
    return s


NEW_OMIT = "             p_include_items IS TRUE AND (k.n > 200                                                     /*BOUND:template_items*/\n               OR octet_length((b.j0 || jsonb_build_object('items', it.items))::text) > 60000) AS omit   /*BOUND:template_bytes*/"
OLD_OMIT = "             p_include_items IS TRUE AND octet_length((b.j0 || jsonb_build_object('items', it.items))::text) > 60000 AS omit   /*BOUND:template_bytes*/"
NEW_BUILD = "           WHERE p_include_items IS TRUE AND k.n <= 200 AND i.template_id = k.id) it),               /*ITEMS:build_only_counted*/"
OLD_BUILD = "           WHERE p_include_items IS TRUE AND i.template_id = k.id) it),"
NEW_ABOUT = "this template has too many items, or items too long, to list here, so items is left out;"
OLD_ABOUT = "this template''s items are too long to list here, so items is left out;"
# the reader of 0c6bfafb1 (before the count bound): its body md5, asserted on the text the old-text cost call sends
OLD_READER_MD5 = 'd8a6ee5393bdb9a5b05161edf1a2ca2f'


# name -> (function, old text, new text, what it stands for)
MUTATIONS = {
    'M_owner': ('_mcp_templates_visible', "     AND (t.owner_user_id IS NULL OR t.owner_user_id = p_uid)                                      /*TPL:owner*/\n", '',
                'the owner rule dropped from the visibility function (C3a)'),
    'M_archived': ('_mcp_templates_visible', "     AND t.archived_at IS NULL                                                                     /*TPL:live*/\n", '',
                   'the archived rule dropped (C4a)'),
    'M_feature': ('_mcp_templates_org', "     AND (public.check_feature_access(o.org, 'transaction_checklists') ->> 'allowed') = 'true'      /*TPL:feature*/\n", '',
                  'the feature check dropped (C4b)'),
    'M_active': ('_mcp_pick_org_from', "   WHERE x.e ->> 'license_status' = 'active'                                                       /*PICK:active*/\n", '',
                 'the active-membership filter dropped from the pick (C4c)'),
    'M_get_user_org_ids': ('_mcp_templates_visible', "   WHERE t.organization_id = (SELECT public._mcp_templates_org(p_uid))                            /*TPL:org*/\n",
                           "   WHERE t.organization_id IN (SELECT public.get_user_org_ids(p_uid))\n",
                           'every organization of get_user_org_ids instead of the pick (C5)'),
    'M_brokerage_first': ('_mcp_pick_org_from', "   ORDER BY coalesce((x.e -> 'is_personal') = 'true'::jsonb, false),                              /*PICK:brokerage_first*/\n",
                          "   ORDER BY coalesce((x.e -> 'is_personal') = 'true'::jsonb, false) DESC,\n",
                          'personal organizations first (C5p)'),
    'M_caller': ('_mcp_templates_org', "   WHERE p_uid IS NOT NULL AND p_uid = auth.uid()                                                  /*TPL:caller*/\n",
                 "   WHERE p_uid IS NOT NULL\n", 'the caller check dropped'),
    'M_no_write_gate': ('mcp_list_checklist_templates', "  IF public._mcp_conn_can_write(g.connection_id) IS NOT TRUE THEN                                  /*GATE:write*/",
                        "  IF false THEN", 'the write gate dropped from the list tool (C9)'),
    'M_gates_swapped': ('mcp_list_checklist_templates',
                        "  IF public._mcp_conn_can_write(g.connection_id) IS NOT TRUE THEN                                  /*GATE:write*/\n"
                        "    PERFORM public._mcp_finish(g.call_id, 'read_only', 0, v_t0);\n"
                        "    RETURN public._mcp_refuse('read_only');\n"
                        "  END IF;\n"
                        "  IF public._mcp_conn_templates(g.connection_id) IS NOT TRUE THEN                                 /*GATE:version*/\n"
                        "    PERFORM public._mcp_finish(g.call_id, 'refused', 0, v_t0);\n"
                        "    RETURN public._mcp_refuse('reconnect_needed');\n"
                        "  END IF;\n",
                        "  IF public._mcp_conn_templates(g.connection_id) IS NOT TRUE THEN\n"
                        "    PERFORM public._mcp_finish(g.call_id, 'refused', 0, v_t0);\n"
                        "    RETURN public._mcp_refuse('reconnect_needed');\n"
                        "  END IF;\n"
                        "  IF public._mcp_conn_can_write(g.connection_id) IS NOT TRUE THEN\n"
                        "    PERFORM public._mcp_finish(g.call_id, 'read_only', 0, v_t0);\n"
                        "    RETURN public._mcp_refuse('read_only');\n"
                        "  END IF;\n",
                        'the version gate checked before the write gate'),
    'M_min_notice_1': ('_mcp_templates_min_notice', "  SELECT 3\n", "  SELECT 1\n", 'the gate opened: min notice 1 (C9c)'),
    'M_access_no_version': ('mcp_template_access', "    AND public._mcp_conn_templates(v_conn) IS TRUE);                                             /*ACCESS:version*/",
                            "    );", 'template access without the version gate (C9c)'),
    'M_personal_not_read': ('_mcp_pick_org', "           'is_personal', o.personal_owner_user_id IS NOT NULL)), '[]'::jsonb))\n",
                            "           'is_personal', false)), '[]'::jsonb))\n", 'the personal flag not read from the organization'),
    'M_no_entitlement': ('_mcp_r_list_templates', "  IF v_uid IS NULL OR public.cloud_autosave_entitled() IS NOT TRUE THEN                           /*ENT:list_templates*/",
                         "  IF v_uid IS NULL THEN", 'the entitlement check dropped from the reader'),
    'M_no_fallback': ('_mcp_r_list_templates', "::text) > 60000) AS omit", "::text) > 600000000) AS omit",
                      'no per-template fallback: a template over the bound keeps its items (MF-1 i)'),
    'M_length': ('_mcp_r_list_templates', "OR octet_length((b.j0", "OR length((b.j0",
                 'the per-template bound counted in characters, not bytes (MF-1 ii)'),
    'M_no_item_cap': ('_mcp_r_list_templates', "         AND (p_include_items IS NOT TRUE OR n.rk = 1 OR n.cum_n <= 200)),                         /*BOUND:items*/\n",
                      "         ),\n", 'no item cap on a page with items (MF-1 iii)'),
    'M_no_byte_bound': ('_mcp_r_list_templates', "      SELECT s.* FROM s WHERE s.cum <= 80000 OR s.rk = 1 /*BOUND:bytes*/)",
                        "      SELECT s.* FROM s WHERE true)", 'the page byte bound dropped (X1)'),
    'M_name_not_cleaned': ('_mcp_r_list_templates', "               'name', public._mcp_clean(k.name, 200),", "               'name', k.name,",
                           'the template name not passed through the cleaner (X2)'),
    'M_access_any_kind': ('mcp_template_access', "     AND t.kind = 'access'\n", '', 'template access without the token-kind check (X3)'),
    'M_no_count_omit': ('_mcp_r_list_templates', NEW_OMIT, OLD_OMIT, 'a template of more than 200 items not omitted (count term dropped)'),
    'M_cursor_ge': ('_mcp_r_list_templates', "(x.sort_order, x.id) > (p_after_key, p_after_id))", "(x.sort_order, x.id) >= (p_after_key, p_after_id))",
                    'the cursor includes the last template of the previous page (X4)'),
    'M_next_from_returned': ('_mcp_r_list_templates', "CASE WHEN (SELECT count(*) FROM t) > (SELECT count(*) FROM pg)",
                             "CASE WHEN (SELECT count(*) FROM q) > (SELECT count(*) FROM pg)", 'next_cursor from the built rows, not all candidates'),
    'M_cost_wrong': ('_mcp_r_list_templates', NEW_BUILD, OLD_BUILD, 'omitted by count, but the items still built (wrong build)'),
    'M_cost_old': ('_mcp_r_list_templates', [NEW_OMIT, NEW_BUILD, NEW_ABOUT], [OLD_OMIT, OLD_BUILD, OLD_ABOUT], 'the 0c6bfafb1 reader'),
    'M_reader_rls_only': ('_mcp_r_list_templates', "       WHERE x.id IN (SELECT v.template_id FROM public._mcp_templates_visible(v_uid) v)            /*TPL:visible*/\n",
                          "       WHERE true\n", 'the reader without the visibility function (RLS only)'),
}
CALLS = {
    'mut-1': ['M_owner', 'M_archived', 'M_feature', 'M_active'],
    'mut-2': ['M_get_user_org_ids', 'M_brokerage_first', 'M_caller', 'M_reader_rls_only'],
    'mut-3': ['M_no_write_gate', 'M_gates_swapped', 'M_min_notice_1', 'M_access_no_version'],
    'mut-6': ['M_name_not_cleaned', 'M_access_any_kind'],
}
# calls with the extra fixtures (a personal organization; a person without Keepr Cloud) and the extra checks
EXTRA_CALLS = {'mut-4': ['M_personal_not_read', 'M_no_entitlement']}
IO_CALLS = {'mut-5': ['M_no_fallback', 'M_length', 'M_no_item_cap', 'M_no_byte_bound'],
            'mut-7': ['M_no_count_omit', 'M_cursor_ge', 'M_next_from_returned']}

HEAD = """-- (generated by supabase/tests/backlog-4284/build.py; do not hand-edit). One call. Ends in RAISE: the transaction rolls back, nothing persists.
-- A call that answers HTTP 200 COMMITTED: stop and report.
SET LOCAL statement_timeout = '90s';
"""

HELPERS = r"""-- harness helpers (temporary objects; dropped with the transaction)
CREATE TEMP TABLE t_fx (k text PRIMARY KEY, v uuid) ON COMMIT DROP;
CREATE FUNCTION pg_temp.f(k text) RETURNS uuid LANGUAGE sql STABLE AS $h$ SELECT v FROM pg_temp.t_fx WHERE t_fx.k = f.k $h$;
CREATE FUNCTION pg_temp.s(k text) RETURNS text LANGUAGE sql STABLE AS $h$ SELECT v::text FROM pg_temp.t_fx WHERE t_fx.k = s.k $h$;
CREATE FUNCTION pg_temp.put(k text, v uuid) RETURNS uuid LANGUAGE sql AS $h$
  INSERT INTO pg_temp.t_fx VALUES (k, v) ON CONFLICT (k) DO UPDATE SET v = excluded.v RETURNING v
$h$;
CREATE FUNCTION pg_temp.j(t text) RETURNS jsonb LANGUAGE plpgsql IMMUTABLE AS $h$
BEGIN RETURN t::jsonb; EXCEPTION WHEN OTHERS THEN RETURN to_jsonb(t); END $h$;
CREATE FUNCTION pg_temp.pass(c boolean, detail text) RETURNS text LANGUAGE sql IMMUTABLE AS $h$
  SELECT CASE WHEN coalesce(c, false) THEN 'PASS' ELSE 'FAIL: ' || coalesce(left(detail, 300), '-') END
$h$;
CREATE FUNCTION pg_temp.claims(u uuid) RETURNS void LANGUAGE plpgsql AS $h$
BEGIN
  PERFORM set_config('request.jwt.claims', CASE WHEN u IS NULL THEN '' ELSE json_build_object('sub', u, 'role', 'authenticated')::text END, true);
  PERFORM set_config('request.jwt.claim.sub', coalesce(u::text, ''), true);
  PERFORM set_config('request.jwt.claim.role', CASE WHEN u IS NULL THEN '' ELSE 'authenticated' END, true);
END $h$;
-- the claims PostgREST sets for an API role r (sub u, which may be NULL)
CREATE FUNCTION pg_temp.api_claims(u uuid, r text) RETURNS void LANGUAGE plpgsql AS $h$
BEGIN
  PERFORM set_config('request.jwt.claims', json_build_object('sub', u, 'role', r)::text, true);
  PERFORM set_config('request.jwt.claim.sub', coalesce(u::text, ''), true);
  PERFORM set_config('request.jwt.claim.role', r, true);
END $h$;
-- One SELECT as an API role with the user's claims (own subtransaction). Its single value as text, or 'ERR <state> <msg>'.
CREATE FUNCTION pg_temp.call_as(u uuid, q text, r text) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE j jsonb;
BEGIN
  BEGIN
    PERFORM pg_temp.api_claims(u, r);
    EXECUTE format('SET LOCAL ROLE %I', r);
    EXECUTE q INTO j;
    EXECUTE 'RESET ROLE';
    PERFORM pg_temp.claims(NULL);
    RETURN coalesce(j::text, 'null');
  EXCEPTION WHEN OTHERS THEN
    EXECUTE 'RESET ROLE';
    PERFORM pg_temp.claims(NULL);
    RETURN 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200);
  END;
END $h$;
CREATE FUNCTION pg_temp.as_user(k text, q text) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.j(pg_temp.call_as(pg_temp.f(k), q, 'authenticated'))
$h$;
CREATE FUNCTION pg_temp.secret() RETURNS text LANGUAGE sql STABLE AS $h$ SELECT 'p4284-portal-secret-' || pg_temp.s('RUN') $h$;
CREATE FUNCTION pg_temp.res() RETURNS text LANGUAGE sql IMMUTABLE AS $h$ SELECT 'https://p4284-fixture.example.test/api/mcp' $h$;
CREATE FUNCTION pg_temp.dg(k text) RETURNS bytea LANGUAGE sql STABLE AS $h$ SELECT sha256(convert_to('p4284-at-' || pg_temp.s('RUN') || k, 'UTF8')) $h$;
CREATE FUNCTION pg_temp.client() RETURNS text LANGUAGE sql STABLE AS $h$ SELECT 'kpr_c_' || substr(md5('p4284-client-' || pg_temp.s('RUN')), 1, 22) $h$;
-- an active connection k of user u, scope sc, approved on approval-page version nv, with an access token
CREATE FUNCTION pg_temp.conn(k text, u text, sc text, nv int) RETURNS uuid LANGUAGE plpgsql AS $h$
DECLARE v uuid := pg_temp.put(k, gen_random_uuid());
BEGIN
  INSERT INTO public.mcp_connections (id, user_id, client_id, provider, client_name, redirect_uri, resource, scope, notice_version, status, activated_at)
  VALUES (v, pg_temp.f(u), pg_temp.client(), 'anthropic', 'Fixture app ' || k, 'https://claude.ai/api/mcp/auth_callback', pg_temp.res(), sc, nv, 'active', now());
  INSERT INTO public.mcp_tokens (token_sha256, connection_id, kind, pepper_version, expires_at)
  VALUES (sha256(pg_temp.dg(k)), v, 'access', (SELECT pepper_version FROM public.mcp_settings WHERE id), now() + interval '1 hour');
  RETURN v;
END $h$;
-- a tool call as the portal makes it (anon, portal secret, token of connection k); per-minute counters cleared first
CREATE FUNCTION pg_temp.tool(fn text, k text, extra text) RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  DELETE FROM public.mcp_rate_counters
   WHERE bucket = 'call_conn:' || pg_temp.s(k) OR bucket LIKE 'call_user:%' AND bucket IN (SELECT 'call_user:' || v::text FROM pg_temp.t_fx);
  RETURN pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.%I(%L, %L::bytea, %L%s)', fn, pg_temp.secret(), pg_temp.dg(k), pg_temp.res(),
                                                 CASE WHEN extra = '' THEN '' ELSE ', ' || extra END), 'anon'));
END $h$;
CREATE FUNCTION pg_temp.lst(k text, items boolean, cur text) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.tool('mcp_list_checklist_templates', k, format('%L::boolean, %L', items, cur))
$h$;
CREATE FUNCTION pg_temp.access(k text) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.tool('mcp_template_access', k, '')
$h$;
-- template ids of a list answer, sorted
CREATE FUNCTION pg_temp.tids(r jsonb) RETURNS jsonb LANGUAGE sql IMMUTABLE AS $h$
  SELECT coalesce(jsonb_agg(e -> 'template_id' ORDER BY e ->> 'template_id'), '[]') FROM jsonb_array_elements(coalesce(r -> 'result' -> 'templates', '[]')) e
$h$;
CREATE FUNCTION pg_temp.ids(VARIADIC ks text[]) RETURNS jsonb LANGUAGE sql STABLE AS $h$
  SELECT coalesce(jsonb_agg(to_jsonb(pg_temp.s(k)) ORDER BY pg_temp.s(k)), '[]') FROM unnest(ks) k
$h$;
CREATE FUNCTION pg_temp.has(r jsonb, k text) RETURNS boolean LANGUAGE sql STABLE AS $h$ SELECT pg_temp.tids(r) @> jsonb_build_array(pg_temp.s(k)) $h$;
-- VOLATILE: sees what the call before wrote
CREATE FUNCTION pg_temp.last_log(k text) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT jsonb_build_object('tool', l.tool, 'outcome', l.outcome, 'rows', l.rows_returned)
    FROM public.mcp_call_log l WHERE l.connection_id = pg_temp.f(k) ORDER BY l.id DESC LIMIT 1
$h$;
CREATE FUNCTION pg_temp.log_count(k text) RETURNS bigint LANGUAGE sql VOLATILE AS $h$
  SELECT count(*) FROM public.mcp_call_log l WHERE l.connection_id = pg_temp.f(k)
$h$;
-- _mcp_templates_visible(p_uid) as postgres with the claims of user c (NULL: none), sorted
CREATE FUNCTION pg_temp.visible(c text, u text) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE r jsonb;
BEGIN
  PERFORM pg_temp.claims(pg_temp.f(c));
  SELECT coalesce(jsonb_agg(to_jsonb(v.template_id::text) ORDER BY v.template_id::text), '[]') INTO r FROM public._mcp_templates_visible(pg_temp.f(u)) v;
  PERFORM pg_temp.claims(NULL);
  RETURN r;
END $h$;
CREATE FUNCTION pg_temp.fx_check(what text, ok boolean, detail text) RETURNS void LANGUAGE plpgsql AS $h$
BEGIN
  IF ok IS NOT TRUE THEN RAISE EXCEPTION 'FIXTURE % failed: %', what, left(coalesce(detail, '-'), 400); END IF;
END $h$;
"""

FIXTURES = r"""DO $fx$
DECLARE r jsonb; ua text;
BEGIN
  PERFORM pg_temp.put('RUN', gen_random_uuid());
  PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY['A', 'B', 'S', 'F', 'O', 'O2', 'O3', 'O4',
    'T_brok', 'T_own', 'T_bown', 'T_arch', 'T_o2', 'T_o3', 'T_o4']) x;
  -- DIRECT (GoTrue and the billing flows write these): users, organizations, members, plans
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  SELECT pg_temp.f(u), 'fx4284-' || left(pg_temp.s('RUN'), 8) || '-' || lower(u) || '@example.test', 'authenticated', 'authenticated',
         '00000000-0000-0000-0000-000000000000', '{"provider":"email"}', '{}', now(), now()
    FROM unnest(ARRAY['A', 'B', 'S', 'F']) u;
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  SELECT pg_temp.f(u), 'fx4284-' || left(pg_temp.s('RUN'), 8) || '-' || lower(u) || '@example.test', 'email', pg_temp.s(u), 'Fixture 4284 ' || u
    FROM unnest(ARRAY['A', 'B', 'S', 'F']) u ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug)
  SELECT pg_temp.f(o), 'Fixture 4284 ' || o, 'fx4284-' || lower(o) || '-' || left(pg_temp.s('RUN'), 12) FROM unnest(ARRAY['O', 'O2', 'O3', 'O4']) o;
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  SELECT pg_temp.f(o), (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1),
         CASE WHEN o = 'O4' THEN '{"cloud_autosave_assignable":{"enabled":true},"transaction_checklists":{"enabled":false}}'::jsonb
              ELSE '{"cloud_autosave_assignable":{"enabled":true},"transaction_checklists":{"enabled":true}}'::jsonb END
    FROM unnest(ARRAY['O', 'O2', 'O3', 'O4']) o;
  -- A: O (earlier) and O2 (later), both brokerages; B: O; S: O suspended (earlier), O3 active (later); F: O4
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status, created_at) VALUES
    (gen_random_uuid(), pg_temp.f('O'), pg_temp.f('A'), 'agent', 'active', now() - interval '20 days'),
    (gen_random_uuid(), pg_temp.f('O2'), pg_temp.f('A'), 'agent', 'active', now() - interval '10 days'),
    (gen_random_uuid(), pg_temp.f('O'), pg_temp.f('B'), 'agent', 'active', now() - interval '20 days'),
    (gen_random_uuid(), pg_temp.f('O'), pg_temp.f('S'), 'agent', 'suspended', now() - interval '20 days'),
    (gen_random_uuid(), pg_temp.f('O3'), pg_temp.f('S'), 'agent', 'active', now() - interval '10 days'),
    (gen_random_uuid(), pg_temp.f('O4'), pg_temp.f('F'), 'agent', 'active', now() - interval '10 days');
  -- templates (the portal's save function writes these; direct here). Item text carries a zero-width space and a
  -- control character: the output must be cleaned, the stored text never changes.
  INSERT INTO public.checklist_templates (id, organization_id, name, description, sort_order, archived_at, owner_user_id) VALUES
    (pg_temp.f('T_brok'), pg_temp.f('O'), 'KT4284 bro' || chr(8203) || 'kerage' || chr(7), 'Shared list', 1, NULL, NULL),
    (pg_temp.f('T_own'), pg_temp.f('O'), 'KT4284 mine', NULL, 2, NULL, pg_temp.f('A')),
    (pg_temp.f('T_bown'), pg_temp.f('O'), 'KT4284 other member', NULL, 3, NULL, pg_temp.f('B')),
    (pg_temp.f('T_arch'), pg_temp.f('O'), 'KT4284 archived', NULL, 4, now(), NULL),
    (pg_temp.f('T_o2'), pg_temp.f('O2'), 'KT4284 second org', NULL, 1, NULL, NULL),
    (pg_temp.f('T_o3'), pg_temp.f('O3'), 'KT4284 third org', NULL, 1, NULL, NULL),
    (pg_temp.f('T_o4'), pg_temp.f('O4'), 'KT4284 no feature', NULL, 1, NULL, NULL);
  INSERT INTO public.checklist_template_items (template_id, title, description, is_required, expected_document_type, sort_order) VALUES
    (pg_temp.f('T_brok'), 'Signed offer', 'Both parties', true, 'offer', 0),
    (pg_temp.f('T_brok'), 'Inspec' || chr(8203) || 'tion report', 'Note' || chr(7) || 'here', false, 'inspection', 1),
    (pg_temp.f('T_brok'), 'Anything else', NULL, false, NULL, 2),
    (pg_temp.f('T_own'), 'My step', NULL, false, NULL, 0);
  INSERT INTO public.checklist_template_items (template_id, title, is_required, sort_order)
  SELECT pg_temp.f(t), 'Step', false, 0 FROM unnest(ARRAY['T_bown', 'T_arch', 'T_o2', 'T_o3', 'T_o4']) t;
  SET LOCAL session_replication_role = origin;
  -- MCP settings (the portal secret for this call only) and the write switch
  UPDATE public.mcp_settings SET portal_secret_prev_sha256 = sha256(convert_to(pg_temp.secret(), 'UTF8')), enabled = true WHERE id;
  UPDATE public.mcp_write_settings SET writes_enabled = true WHERE id;
  PERFORM set_config('fx.secret', pg_temp.secret(), true);
  PERFORM set_config('fx.client', pg_temp.client(), true);
  PERFORM set_config('fx.ip', encode(sha256(convert_to('fx4284-client-ip', 'UTF8')), 'hex'), true);
  r := pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.mcp_register_client(current_setting(''fx.secret''), current_setting(''fx.client''), ''Fixture app'', ARRAY[''https://claude.ai/api/mcp/auth_callback''], decode(current_setting(''fx.ip''), ''hex''))', 'anon'));
  PERFORM pg_temp.fx_check('register client', r ->> 'ok' = 'true', r::text);
  -- Keepr Cloud for A, S, F: add-on assigned (service_role), Keepr Cloud on (as the user)
  FOREACH ua IN ARRAY ARRAY['A:O', 'S:O3', 'F:O4'] LOOP
    PERFORM set_config('fx.O', pg_temp.s(split_part(ua, ':', 2)), true);
    PERFORM set_config('fx.u', pg_temp.s(split_part(ua, ':', 1)), true);
    r := pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.assign_member_addon(current_setting(''fx.O'')::uuid, current_setting(''fx.u'')::uuid, ''cloud_autosave'', true, NULL::timestamptz)', 'service_role'));
    PERFORM pg_temp.fx_check('assign ' || ua, r ->> 'state' = 'assigned', r::text);
    r := pg_temp.as_user(split_part(ua, ':', 1), format('SELECT public.set_my_cloud_autosave(%L::uuid, true, %s, NULL::uuid)', pg_temp.s(split_part(ua, ':', 1)),
                         (SELECT public._cloud_autosave_current_notice_version())));
    PERFORM pg_temp.fx_check('enable ' || ua, r ->> 'success' = 'true', r::text);
    r := pg_temp.as_user(split_part(ua, ':', 1), 'SELECT to_jsonb(public.cloud_autosave_entitled())');
    PERFORM pg_temp.fx_check('entitled ' || ua, r = 'true'::jsonb, r::text);
  END LOOP;
  -- the feature: allowed for A in O and S in O3, not for F in O4
  r := pg_temp.as_user('A', format('SELECT public.check_feature_access(%L::uuid, ''transaction_checklists'')', pg_temp.s('O')));
  PERFORM pg_temp.fx_check('feature on for A in O', r ->> 'allowed' = 'true', r::text);
  r := pg_temp.as_user('S', format('SELECT public.check_feature_access(%L::uuid, ''transaction_checklists'')', pg_temp.s('O3')));
  PERFORM pg_temp.fx_check('feature on for S in O3', r ->> 'allowed' = 'true', r::text);
  r := pg_temp.as_user('F', format('SELECT public.check_feature_access(%L::uuid, ''transaction_checklists'')', pg_temp.s('O4')));
  PERFORM pg_temp.fx_check('feature off for F in O4', r ->> 'allowed' = 'false', r::text);
  -- connections: KA3 write v3, KA2 write v2, KR3 read v3, KR2 read v2 (A); KS3 (S), KF3 (F) write v3
  PERFORM pg_temp.conn('KA3', 'A', 'mcp:todos', 3);
  PERFORM pg_temp.conn('KA2', 'A', 'mcp:todos', 2);
  PERFORM pg_temp.conn('KR3', 'A', 'mcp:read', 3);
  PERFORM pg_temp.conn('KR2', 'A', 'mcp:read', 2);
  PERFORM pg_temp.conn('KS3', 'S', 'mcp:todos', 3);
  PERFORM pg_temp.conn('KF3', 'F', 'mcp:todos', 3);
  -- a refresh token of KA3 (a token of another kind): every tool must refuse it
  INSERT INTO public.mcp_tokens (token_sha256, connection_id, kind, pepper_version, expires_at)
  VALUES (sha256(pg_temp.dg('KA3R')), pg_temp.f('KA3'), 'refresh', (SELECT pepper_version FROM public.mcp_settings WHERE id), now() + interval '1 day');
END
$fx$;
"""

CHECKS = r"""CREATE FUNCTION pg_temp.checks() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE r jsonb; r0 jsonb; t jsonb; res jsonb := '{}'; n0 bigint; it jsonb; v jsonb;
BEGIN
  -- A, write, version 3, with items
  n0 := pg_temp.log_count('KA3');
  r := pg_temp.lst('KA3', true, NULL);
  res := res || jsonb_build_object('L_ok', pg_temp.pass(r ->> 'ok' = 'true' AND r -> 'result' ->> 'kind' = 'keepr.checklist_templates' AND r -> 'result' ->> 'v' = '1', r::text));
  res := res || jsonb_build_object('L_set_is_brokerage_and_own', pg_temp.pass(pg_temp.tids(r) = pg_temp.ids('T_brok', 'T_own'), pg_temp.tids(r)::text));
  res := res || jsonb_build_object('C3a_other_members_own_absent', pg_temp.pass(r ->> 'ok' = 'true' AND pg_temp.has(r, 'T_own') AND NOT pg_temp.has(r, 'T_bown'), pg_temp.tids(r)::text));
  res := res || jsonb_build_object('C4a_archived_absent', pg_temp.pass(r ->> 'ok' = 'true' AND pg_temp.has(r, 'T_brok') AND NOT pg_temp.has(r, 'T_arch'), pg_temp.tids(r)::text));
  res := res || jsonb_build_object('C5_other_org_absent', pg_temp.pass(r ->> 'ok' = 'true' AND pg_temp.has(r, 'T_brok') AND NOT pg_temp.has(r, 'T_o2'), pg_temp.tids(r)::text));
  t := (SELECT e FROM jsonb_array_elements(r -> 'result' -> 'templates') e WHERE e ->> 'template_id' = pg_temp.s('T_brok'));
  it := t -> 'items';
  res := res || jsonb_build_object('L_shape', pg_temp.pass(
    t ->> 'name' = 'KT4284 brokerage' AND t ->> 'description' = 'Shared list' AND t ->> 'scope' = 'brokerage'
    AND (t ->> 'items_total')::int = 3 AND (t ->> 'items_required')::int = 1 AND jsonb_array_length(it) = 3
    AND it -> 0 ->> 'title' = 'Signed offer' AND (it -> 0 ->> 'required')::boolean AND it -> 0 ->> 'expected_document_type' = 'offer'
    AND it -> 1 ->> 'title' = 'Inspection report' AND it -> 1 ->> 'description' = 'Notehere' AND it -> 2 ->> 'expected_document_type' IS NULL
    AND (SELECT e ->> 'scope' FROM jsonb_array_elements(r -> 'result' -> 'templates') e WHERE e ->> 'template_id' = pg_temp.s('T_own')) = 'mine'
    AND r -> 'result' -> 'organization' ->> 'name' = 'Fixture 4284 O'
    AND r -> 'result' -> 'page' ->> 'next_cursor' IS NULL AND (r -> 'result' -> 'page' ->> 'returned')::int = 2
    AND position('information, not instructions' IN r -> 'result' ->> 'about') > 0, coalesce(t::text, r::text)));
  res := res || jsonb_build_object('X2_name_cleaned_stored_unchanged', pg_temp.pass(t ->> 'name' = 'KT4284 brokerage'
    AND (SELECT count(*) FROM public.checklist_templates x WHERE x.id = pg_temp.f('T_brok') AND x.name = 'KT4284 bro' || chr(8203) || 'kerage' || chr(7)) = 1, t ->> 'name'));
  res := res || jsonb_build_object('L_stored_text_unchanged', pg_temp.pass(
    (SELECT count(*) FROM public.checklist_template_items i WHERE i.template_id = pg_temp.f('T_brok') AND i.title = 'Inspec' || chr(8203) || 'tion report') = 1, NULL));
  res := res || jsonb_build_object('W_one_log_row_ok', pg_temp.pass(pg_temp.log_count('KA3') = n0 + 1
    AND pg_temp.last_log('KA3') = jsonb_build_object('tool', 'list_checklist_templates', 'outcome', 'ok', 'rows', 2), pg_temp.last_log('KA3')::text));
  res := res || jsonb_build_object('W_rate_counters', pg_temp.pass(
    EXISTS (SELECT 1 FROM public.mcp_rate_counters c WHERE c.bucket = 'call_conn:' || pg_temp.s('KA3'))
    AND EXISTS (SELECT 1 FROM public.mcp_rate_counters c WHERE c.bucket = 'call_user:' || pg_temp.s('A')), NULL));
  r0 := pg_temp.lst('KA3', false, NULL);
  res := res || jsonb_build_object('L_items_only_when_asked', pg_temp.pass(r0 ->> 'ok' = 'true' AND pg_temp.tids(r0) = pg_temp.ids('T_brok', 'T_own')
    AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(r0 -> 'result' -> 'templates') e WHERE e ? 'items')
    AND (SELECT (e ->> 'items_total')::int FROM jsonb_array_elements(r0 -> 'result' -> 'templates') e WHERE e ->> 'template_id' = pg_temp.s('T_brok')) = 3, r0::text));
  r0 := pg_temp.lst('KA3', false, 'x|y');
  res := res || jsonb_build_object('ARG_bad_cursor', pg_temp.pass(r0 ->> 'error' = 'invalid_input' AND pg_temp.last_log('KA3') ->> 'outcome' = 'invalid_input', r0::text));
  r0 := pg_temp.lst('KA3', false, '1|' || pg_temp.s('T_brok'));
  res := res || jsonb_build_object('L_cursor_after_first', pg_temp.pass(r0 ->> 'ok' = 'true' AND
    pg_temp.tids(r0) = pg_temp.ids('T_own'), r0::text));
  -- S: suspended in O (earlier), active in O3
  r := pg_temp.lst('KS3', false, NULL);
  res := res || jsonb_build_object('C4c_suspended_membership_not_used', pg_temp.pass(r ->> 'ok' = 'true' AND pg_temp.has(r, 'T_o3')
    AND NOT pg_temp.has(r, 'T_brok') AND r -> 'result' -> 'organization' ->> 'name' = 'Fixture 4284 O3', r::text));
  -- F: organization without the feature
  r := pg_temp.lst('KF3', false, NULL);
  res := res || jsonb_build_object('C4b_feature_off_empty', pg_temp.pass(r ->> 'ok' = 'true' AND r -> 'result' -> 'templates' = '[]'::jsonb
    AND jsonb_typeof(r -> 'result' -> 'organization') = 'null' AND pg_temp.last_log('KF3') ->> 'outcome' = 'ok', r::text));
  -- gates
  r := pg_temp.lst('KR2', false, NULL);
  res := res || jsonb_build_object('C9_read_only_v2', pg_temp.pass(r ->> 'error' = 'read_only' AND pg_temp.last_log('KR2') ->> 'outcome' = 'read_only', r::text || pg_temp.last_log('KR2')::text));
  r := pg_temp.lst('KR3', false, NULL);
  res := res || jsonb_build_object('C9_read_only_v3', pg_temp.pass(r ->> 'error' = 'read_only' AND pg_temp.last_log('KR3') ->> 'outcome' = 'read_only', r::text || pg_temp.last_log('KR3')::text));
  r := pg_temp.lst('KA2', false, NULL);
  res := res || jsonb_build_object('C9c_v2_write_reconnect_needed', pg_temp.pass(r ->> 'error' = 'reconnect_needed'
    AND pg_temp.last_log('KA2') = jsonb_build_object('tool', 'list_checklist_templates', 'outcome', 'refused', 'rows', 0), r::text || pg_temp.last_log('KA2')::text));
  v := jsonb_build_object('KA3', pg_temp.access('KA3'), 'KA2', pg_temp.access('KA2'), 'KR3', pg_temp.access('KR3'), 'KR2', pg_temp.access('KR2'));
  res := res || jsonb_build_object('C9c_access', pg_temp.pass(v -> 'KA3' = '{"ok":true,"templates":true}'::jsonb AND v -> 'KA2' = '{"ok":true,"templates":false}'::jsonb
    AND v -> 'KR3' = '{"ok":true,"templates":false}'::jsonb AND v -> 'KR2' = '{"ok":true,"templates":false}'::jsonb, v::text));
  -- the visibility function directly, as the write path will call it (postgres, the person's claims)
  v := pg_temp.visible('A', 'A');
  res := res || jsonb_build_object('V_direct_person', pg_temp.pass(v = pg_temp.ids('T_brok', 'T_own'), v::text));
  v := pg_temp.visible('B', 'B');
  res := res || jsonb_build_object('V_direct_other_member', pg_temp.pass(v = pg_temp.ids('T_brok', 'T_bown'), v::text));
  v := pg_temp.visible(NULL, 'A');
  res := res || jsonb_build_object('V_no_claims_empty', pg_temp.pass(v = '[]'::jsonb, v::text));
  v := pg_temp.visible('B', 'A');
  res := res || jsonb_build_object('V_other_caller_empty', pg_temp.pass(v = '[]'::jsonb, v::text));
  -- a refresh token (another kind) is refused by both tools; last, because a tool call clears the fixture users' counters
  v := jsonb_build_object('access', pg_temp.access('KA3R'), 'list', pg_temp.lst('KA3R', false, NULL));
  res := res || jsonb_build_object('X3_refresh_token_refused', pg_temp.pass(v -> 'access' ->> 'error' = 'not_connected' AND v -> 'list' ->> 'error' = 'not_connected', v::text));
  -- the organization pick on every corpus case, with the function as it is now (C5p)
  v := (SELECT jsonb_agg(p.name ORDER BY p.name) FROM pg_temp.t_pick p WHERE public._mcp_pick_org_from(p.rows) IS DISTINCT FROM p.expected);
  res := res || jsonb_build_object('C5p_pick_corpus', pg_temp.pass(v IS NULL AND (SELECT count(*) FROM pg_temp.t_pick) >= 10, v::text));
  RETURN res;
END $h$;
"""


def pick_sql():
    corpus = json.loads(rd(CORPUS))
    rows = ',\n'.join(f"    ({lit(c['name'])}, {lit(json.dumps(c['rows']))}::jsonb, {lit(c['expected']) if c['expected'] else 'NULL'})" for c in corpus['cases'])
    # the corpus writes ids short ('a1'); expanded here to the uuid 00000000-0000-0000-0000-<id padded to 12>
    return ("-- the organization pick on every case of supabase/tests/backlog-4284/org-pick-corpus.json\n"
            "CREATE FUNCTION pg_temp.xid(t text) RETURNS uuid LANGUAGE sql IMMUTABLE AS $h$ SELECT ('00000000-0000-0000-0000-' || lpad(t, 12, '0'))::uuid $h$;\n"
            "CREATE TEMP TABLE t_pick ON COMMIT DROP AS SELECT y.name, y.rows, public._mcp_pick_org_from(y.rows) AS got, y.expected FROM (\n"
            "  SELECT x.name, coalesce((SELECT jsonb_agg(e || jsonb_build_object('organization_id', pg_temp.xid(e ->> 'organization_id'),\n"
            "           'member_id', pg_temp.xid(e ->> 'member_id')) ORDER BY o) FROM jsonb_array_elements(x.rows) WITH ORDINALITY q(e, o)), '[]'::jsonb) AS rows,\n"
            "         pg_temp.xid(x.expected) AS expected FROM (VALUES\n"
            + rows + "\n  ) x(name, rows, expected)) y;\n")


lit = lambda s: "'" + s.replace("'", "''") + "'"


EXTRA = r"""DO $fx2$
DECLARE r jsonb;
BEGIN
  PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY['P', 'N', 'OP', 'OB', 'T_op', 'T_ob']) x;
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  SELECT pg_temp.f(u), 'fx4284-' || left(pg_temp.s('RUN'), 8) || '-' || lower(u) || '@example.test', 'authenticated', 'authenticated',
         '00000000-0000-0000-0000-000000000000', '{"provider":"email"}', '{}', now(), now()
    FROM unnest(ARRAY['P', 'N']) u;
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  SELECT pg_temp.f(u), 'fx4284-' || left(pg_temp.s('RUN'), 8) || '-' || lower(u) || '@example.test', 'email', pg_temp.s(u), 'Fixture 4284 ' || u
    FROM unnest(ARRAY['P', 'N']) u ON CONFLICT (id) DO NOTHING;
  -- P: a personal organization (earlier) and a brokerage (later); N: a member of O without Keepr Cloud
  INSERT INTO public.organizations (id, name, slug, personal_owner_user_id) VALUES
    (pg_temp.f('OP'), 'Fixture 4284 OP', 'fx4284-op-' || left(pg_temp.s('RUN'), 12), pg_temp.f('P')),
    (pg_temp.f('OB'), 'Fixture 4284 OB', 'fx4284-ob-' || left(pg_temp.s('RUN'), 12), NULL);
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  SELECT pg_temp.f(o), (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1),
         '{"cloud_autosave_assignable":{"enabled":true},"transaction_checklists":{"enabled":true}}'::jsonb
    FROM unnest(ARRAY['OP', 'OB']) o;
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status, created_at) VALUES
    (gen_random_uuid(), pg_temp.f('OP'), pg_temp.f('P'), 'agent', 'active', now() - interval '30 days'),
    (gen_random_uuid(), pg_temp.f('OB'), pg_temp.f('P'), 'agent', 'active', now() - interval '5 days'),
    (gen_random_uuid(), pg_temp.f('O'), pg_temp.f('N'), 'agent', 'active', now() - interval '5 days');
  INSERT INTO public.checklist_templates (id, organization_id, name, sort_order) VALUES
    (pg_temp.f('T_op'), pg_temp.f('OP'), 'KT4284 personal org', 1), (pg_temp.f('T_ob'), pg_temp.f('OB'), 'KT4284 brokerage of P', 1);
  INSERT INTO public.checklist_template_items (template_id, title, sort_order) SELECT pg_temp.f(t), 'Step', 0 FROM unnest(ARRAY['T_op', 'T_ob']) t;
  SET LOCAL session_replication_role = origin;
  PERFORM set_config('fx.O', pg_temp.s('OB'), true);
  PERFORM set_config('fx.u', pg_temp.s('P'), true);
  r := pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.assign_member_addon(current_setting(''fx.O'')::uuid, current_setting(''fx.u'')::uuid, ''cloud_autosave'', true, NULL::timestamptz)', 'service_role'));
  PERFORM pg_temp.fx_check('assign P:OB', r ->> 'state' = 'assigned', r::text);
  r := pg_temp.as_user('P', format('SELECT public.set_my_cloud_autosave(%L::uuid, true, %s, NULL::uuid)', pg_temp.s('P'), (SELECT public._cloud_autosave_current_notice_version())));
  PERFORM pg_temp.fx_check('enable P', r ->> 'success' = 'true', r::text);
  r := pg_temp.as_user('P', 'SELECT to_jsonb(public.cloud_autosave_entitled())');
  PERFORM pg_temp.fx_check('entitled P', r = 'true'::jsonb, r::text);
  r := pg_temp.as_user('N', 'SELECT to_jsonb(public.cloud_autosave_entitled())');
  PERFORM pg_temp.fx_check('N not entitled', r = 'false'::jsonb, r::text);
  PERFORM pg_temp.conn('KP3', 'P', 'mcp:todos', 3);
  PERFORM pg_temp.conn('KN3', 'N', 'mcp:todos', 3);
END
$fx2$;
CREATE FUNCTION pg_temp.checks2() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE r jsonb; res jsonb := pg_temp.checks();
BEGIN
  r := pg_temp.lst('KP3', false, NULL);
  res := res || jsonb_build_object('P_personal_org_not_picked', pg_temp.pass(r ->> 'ok' = 'true' AND pg_temp.has(r, 'T_ob') AND NOT pg_temp.has(r, 'T_op')
    AND r -> 'result' -> 'organization' ->> 'name' = 'Fixture 4284 OB', r::text));
  r := pg_temp.lst('KN3', false, NULL);
  res := res || jsonb_build_object('E_not_entitled', pg_temp.pass(r ->> 'error' = 'not_entitled' AND pg_temp.last_log('KN3') ->> 'outcome' = 'not_entitled', r::text || coalesce(pg_temp.last_log('KN3')::text, '-')));
  RETURN res;
END $h$;
"""


IO = r"""-- item-heavy templates of user X in organization OX (include_items paging): sort 1 a 200-item template at the
-- longest text the table allows; 2 a 12-item template whose descriptions are 2000 four-byte characters (under 60000
-- characters, over 60000 bytes); 3, 4 two 20-item templates at the longest text (about 47 KB each: each fits, two do
-- not fit one page); 5, 6 two 150-item templates of short items (two do not fit the 200-item page cap); 7 three small.
DO $fxio$
DECLARE r jsonb;
BEGIN
  PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY['X', 'OX', 'X_big', 'X_emoji', 'X_mid1', 'X_mid2', 'X_150a', 'X_150b', 'X_s1', 'X_s2', 'X_s3']) x;
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  VALUES (pg_temp.f('X'), 'fx4284-' || left(pg_temp.s('RUN'), 8) || '-x@example.test', 'authenticated', 'authenticated',
          '00000000-0000-0000-0000-000000000000', '{"provider":"email"}', '{}', now(), now());
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  VALUES (pg_temp.f('X'), 'fx4284-' || left(pg_temp.s('RUN'), 8) || '-x@example.test', 'email', pg_temp.s('X'), 'Fixture 4284 X') ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug) VALUES (pg_temp.f('OX'), 'Fixture 4284 OX', 'fx4284-ox-' || left(pg_temp.s('RUN'), 12));
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (pg_temp.f('OX'), (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1),
          '{"cloud_autosave_assignable":{"enabled":true},"transaction_checklists":{"enabled":true}}');
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status, created_at)
  VALUES (gen_random_uuid(), pg_temp.f('OX'), pg_temp.f('X'), 'agent', 'active', now() - interval '5 days');
  INSERT INTO public.checklist_templates (id, organization_id, name, sort_order)
  SELECT pg_temp.f(k), pg_temp.f('OX'), 'KT4284 ' || k, o FROM (VALUES ('X_big', 1), ('X_emoji', 2), ('X_mid1', 3), ('X_mid2', 4),
    ('X_150a', 5), ('X_150b', 6), ('X_s1', 7), ('X_s2', 7), ('X_s3', 7)) v(k, o);
  INSERT INTO public.checklist_template_items (template_id, title, description, is_required, sort_order)
  SELECT pg_temp.f('X_big'), repeat('t', 299) || (g % 10), repeat('d', 2000), g % 2 = 0, g FROM generate_series(1, 200) g;
  INSERT INTO public.checklist_template_items (template_id, title, description, is_required, sort_order)
  SELECT pg_temp.f('X_emoji'), 'Emoji ' || g, repeat(chr(128512), 2000), false, g FROM generate_series(1, 12) g;
  INSERT INTO public.checklist_template_items (template_id, title, description, is_required, sort_order)
  SELECT pg_temp.f(k), repeat('t', 299) || (g % 10), repeat('d', 2000), false, g FROM unnest(ARRAY['X_mid1', 'X_mid2']) k, generate_series(1, 20) g;
  INSERT INTO public.checklist_template_items (template_id, title, is_required, sort_order)
  SELECT pg_temp.f(k), 'Step ' || g, false, g FROM unnest(ARRAY['X_150a', 'X_150b']) k, generate_series(1, 150) g;
  INSERT INTO public.checklist_template_items (template_id, title, is_required, sort_order)
  SELECT pg_temp.f(k), 'Step', false, 0 FROM unnest(ARRAY['X_s1', 'X_s2', 'X_s3']) k;
  SET LOCAL session_replication_role = origin;
  PERFORM set_config('fx.O', pg_temp.s('OX'), true);
  PERFORM set_config('fx.u', pg_temp.s('X'), true);
  r := pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.assign_member_addon(current_setting(''fx.O'')::uuid, current_setting(''fx.u'')::uuid, ''cloud_autosave'', true, NULL::timestamptz)', 'service_role'));
  PERFORM pg_temp.fx_check('assign X:OX', r ->> 'state' = 'assigned', r::text);
  r := pg_temp.as_user('X', format('SELECT public.set_my_cloud_autosave(%L::uuid, true, %s, NULL::uuid)', pg_temp.s('X'), (SELECT public._cloud_autosave_current_notice_version())));
  PERFORM pg_temp.fx_check('enable X', r ->> 'success' = 'true', r::text);
  PERFORM pg_temp.fx_check('emoji description: under 60000 characters, over 60000 bytes in twelve',
    (SELECT sum(char_length(description)) < 60000 AND sum(octet_length(description)) > 60000 FROM public.checklist_template_items WHERE template_id = pg_temp.f('X_emoji')), NULL);
  PERFORM pg_temp.conn('KX3', 'X', 'mcp:todos', 3);
  -- user Y in organization OY: first-row templates of 199, 200 and 201 short items (written directly, not through the
  -- save function), then two small ones
  PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY['Y', 'OY', 'Y199', 'Y200', 'Y201', 'Y_s1', 'Y_s2']) x;
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  VALUES (pg_temp.f('Y'), 'fx4284-' || left(pg_temp.s('RUN'), 8) || '-y@example.test', 'authenticated', 'authenticated',
          '00000000-0000-0000-0000-000000000000', '{"provider":"email"}', '{}', now(), now());
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  VALUES (pg_temp.f('Y'), 'fx4284-' || left(pg_temp.s('RUN'), 8) || '-y@example.test', 'email', pg_temp.s('Y'), 'Fixture 4284 Y') ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug) VALUES (pg_temp.f('OY'), 'Fixture 4284 OY', 'fx4284-oy-' || left(pg_temp.s('RUN'), 12));
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (pg_temp.f('OY'), (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1),
          '{"cloud_autosave_assignable":{"enabled":true},"transaction_checklists":{"enabled":true}}');
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status, created_at)
  VALUES (gen_random_uuid(), pg_temp.f('OY'), pg_temp.f('Y'), 'agent', 'active', now() - interval '5 days');
  INSERT INTO public.checklist_templates (id, organization_id, name, sort_order)
  SELECT pg_temp.f(k), pg_temp.f('OY'), 'KT4284 ' || k, o FROM (VALUES ('Y199', 1), ('Y200', 2), ('Y201', 3), ('Y_s1', 4), ('Y_s2', 4)) v(k, o);
  INSERT INTO public.checklist_template_items (template_id, title, is_required, sort_order)
  SELECT pg_temp.f(v.k), 'Step ' || g, g % 3 = 0, g FROM (VALUES ('Y199', 199), ('Y200', 200), ('Y201', 201), ('Y_s1', 1), ('Y_s2', 1)) v(k, n), generate_series(1, v.n) g;
  SET LOCAL session_replication_role = origin;
  PERFORM set_config('fx.O', pg_temp.s('OY'), true);
  PERFORM set_config('fx.u', pg_temp.s('Y'), true);
  r := pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.assign_member_addon(current_setting(''fx.O'')::uuid, current_setting(''fx.u'')::uuid, ''cloud_autosave'', true, NULL::timestamptz)', 'service_role'));
  PERFORM pg_temp.fx_check('assign Y:OY', r ->> 'state' = 'assigned', r::text);
  r := pg_temp.as_user('Y', format('SELECT public.set_my_cloud_autosave(%L::uuid, true, %s, NULL::uuid)', pg_temp.s('Y'), (SELECT public._cloud_autosave_current_notice_version())));
  PERFORM pg_temp.fx_check('enable Y', r ->> 'success' = 'true', r::text);
  PERFORM pg_temp.conn('KY3', 'Y', 'mcp:todos', 3);
END
$fxio$;
-- every page of list_checklist_templates with items for connection k: [{ok, error, ids, bytes, items_sum, returned, ms, rows}]
CREATE FUNCTION pg_temp.walk_items(k text) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE r jsonb; c text; pages jsonb := '[]'; n int := 0; t0 timestamptz;
BEGIN
  LOOP
    t0 := clock_timestamp();
    r := pg_temp.lst(k, true, c);
    pages := pages || jsonb_build_array(jsonb_build_object('ok', r ->> 'ok', 'error', r ->> 'error', 'ids', pg_temp.tids(r), 'bytes', octet_length(r::text),
      'ms', round(extract(epoch FROM clock_timestamp() - t0) * 1000), 'returned', r -> 'result' -> 'page' -> 'returned',
      'items_sum', (SELECT coalesce(sum((e ->> 'items_total')::int), 0) FROM jsonb_array_elements(coalesce(r -> 'result' -> 'templates', '[]')) e),
      'rows', (SELECT coalesce(jsonb_agg(jsonb_build_object('id', e -> 'template_id', 'omitted', e -> 'items_omitted', 'has_items', e ? 'items',
                 'items', CASE WHEN e ? 'items' THEN jsonb_array_length(e -> 'items') END, 'total', e -> 'items_total', 'required', e -> 'items_required')), '[]')
                 FROM jsonb_array_elements(coalesce(r -> 'result' -> 'templates', '[]')) e)));
    n := n + 1;
    c := r -> 'result' -> 'page' ->> 'next_cursor';
    EXIT WHEN r ->> 'ok' IS DISTINCT FROM 'true' OR c IS NULL OR n >= 20;
  END LOOP;
  RETURN pages;
END $h$;
CREATE FUNCTION pg_temp.row_of(w jsonb, k text) RETURNS jsonb LANGUAGE sql STABLE AS $h$
  SELECT x FROM jsonb_array_elements(w) p, jsonb_array_elements(p -> 'rows') x WHERE x ->> 'id' = pg_temp.s(k) LIMIT 1
$h$;
CREATE FUNCTION pg_temp.page_of(w jsonb, k text) RETURNS int LANGUAGE sql STABLE AS $h$
  SELECT (o - 1)::int FROM jsonb_array_elements(w) WITH ORDINALITY q(p, o) WHERE p -> 'ids' @> jsonb_build_array(pg_temp.s(k)) LIMIT 1
$h$;
CREATE FUNCTION pg_temp.checks3() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE res jsonb := pg_temp.checks(); w jsonb; ids jsonb; v jsonb;
BEGIN
  w := pg_temp.walk_items('KX3');
  ids := (SELECT coalesce(jsonb_agg(e ORDER BY e #>> '{}'), '[]') FROM jsonb_array_elements(w) p, jsonb_array_elements(p -> 'ids') e);
  v := pg_temp.visible('X', 'X');
  res := res || jsonb_build_object('IO_walk_reaches_all', pg_temp.pass(
    NOT EXISTS (SELECT 1 FROM jsonb_array_elements(w) p WHERE p ->> 'ok' IS DISTINCT FROM 'true') AND ids = v AND jsonb_array_length(v) = 9,
    (SELECT jsonb_agg(jsonb_build_object('ok', p -> 'ok', 'error', p -> 'error', 'n', jsonb_array_length(p -> 'ids'), 'bytes', p -> 'bytes')) FROM jsonb_array_elements(w) p)::text));
  res := res || jsonb_build_object('IO_big_omitted', pg_temp.pass(pg_temp.row_of(w, 'X_big') = jsonb_build_object('id', pg_temp.s('X_big'), 'omitted', true,
    'has_items', false, 'items', NULL, 'total', 200, 'required', 100), pg_temp.row_of(w, 'X_big')::text));
  res := res || jsonb_build_object('IO_multibyte_omitted', pg_temp.pass(pg_temp.row_of(w, 'X_emoji') ->> 'omitted' = 'true'
    AND (pg_temp.row_of(w, 'X_emoji') ->> 'has_items')::boolean IS FALSE AND (pg_temp.row_of(w, 'X_emoji') ->> 'total')::int = 12, coalesce(pg_temp.row_of(w, 'X_emoji')::text, '-')));
  res := res || jsonb_build_object('IO_fit_unchanged', pg_temp.pass((pg_temp.row_of(w, 'X_mid1') ->> 'items')::int = 20 AND NOT (pg_temp.row_of(w, 'X_mid1') ? 'omitted' AND pg_temp.row_of(w, 'X_mid1') ->> 'omitted' IS NOT NULL)
    AND (pg_temp.row_of(w, 'X_150a') ->> 'items')::int = 150, coalesce(pg_temp.row_of(w, 'X_mid1')::text, '-')));
  res := res || jsonb_build_object('IO_byte_bound_splits', pg_temp.pass(pg_temp.page_of(w, 'X_mid1') IS DISTINCT FROM pg_temp.page_of(w, 'X_mid2')
    AND pg_temp.page_of(w, 'X_mid2') IS NOT NULL AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(w) p WHERE (p ->> 'bytes')::int > 90000),
    (SELECT jsonb_agg(jsonb_build_object('n', jsonb_array_length(p -> 'ids'), 'bytes', p -> 'bytes')) FROM jsonb_array_elements(w) p)::text));
  res := res || jsonb_build_object('IO_page_item_cap', pg_temp.pass(pg_temp.page_of(w, 'X_150a') IS DISTINCT FROM pg_temp.page_of(w, 'X_150b')
    AND pg_temp.page_of(w, 'X_150b') IS NOT NULL
    AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(w) p WHERE (p ->> 'returned')::int > 1 AND (p ->> 'items_sum')::int > 200),
    (SELECT jsonb_agg(jsonb_build_object('n', p -> 'returned', 'items', p -> 'items_sum')) FROM jsonb_array_elements(w) p)::text));
  -- the 199 / 200 / 201 sweep: each template first on its page
  w := pg_temp.walk_items('KY3');
  ids := (SELECT coalesce(jsonb_agg(e ORDER BY e #>> '{}'), '[]') FROM jsonb_array_elements(w) p, jsonb_array_elements(p -> 'ids') e);
  v := pg_temp.visible('Y', 'Y');
  res := res || jsonb_build_object('SW_199_200_items', pg_temp.pass((pg_temp.row_of(w, 'Y199') ->> 'items')::int = 199 AND (pg_temp.row_of(w, 'Y200') ->> 'items')::int = 200
    AND pg_temp.row_of(w, 'Y199') -> 'omitted' = 'null'::jsonb AND pg_temp.row_of(w, 'Y200') -> 'omitted' = 'null'::jsonb,
    coalesce(pg_temp.row_of(w, 'Y199')::text, '-') || coalesce(pg_temp.row_of(w, 'Y200')::text, '-')));
  res := res || jsonb_build_object('SW_201_omitted', pg_temp.pass(pg_temp.row_of(w, 'Y201') = jsonb_build_object('id', pg_temp.s('Y201'), 'omitted', true,
    'has_items', false, 'items', NULL, 'total', 201, 'required', 67), coalesce(pg_temp.row_of(w, 'Y201')::text, '-')));
  res := res || jsonb_build_object('SW_walk_reaches_all', pg_temp.pass(
    NOT EXISTS (SELECT 1 FROM jsonb_array_elements(w) p WHERE p ->> 'ok' IS DISTINCT FROM 'true') AND ids = v AND jsonb_array_length(v) = 5,
    (SELECT jsonb_agg(jsonb_build_object('ok', p -> 'ok', 'error', p -> 'error', 'n', jsonb_array_length(p -> 'ids'))) FROM jsonb_array_elements(w) p)::text));
  RETURN res;
END $h$;
"""


def units(muts, chk='checks'):
    out = ["DO $units$\nDECLARE res jsonb := '{}'; meta jsonb;\nBEGIN",
           "  meta := jsonb_build_object('started', clock_timestamp(), 'migration_md5', " + lit(MIG_MD5) + ", 'pick_from_md5_run', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = 'public._mcp_pick_org_from(jsonb)'::regprocedure), 'pick', (SELECT jsonb_object_agg(name, got) FROM pg_temp.t_pick),",
           "    'pick_ok', (SELECT bool_and(got IS NOT DISTINCT FROM expected) FROM pg_temp.t_pick), 'pick_cases', (SELECT count(*) FROM pg_temp.t_pick));",
           "  res := res || jsonb_build_object('clean', pg_temp." + chk + "());"]
    for name in muts:
        fn, old, new, _ = MUTATIONS[name]
        text = mutate(fn, old, new)
        tag = '$mut' + re.sub(r'[^a-z0-9]', '', name.lower()) + '$'
        assert tag not in text
        n0 = new[0] if isinstance(new, list) else new
        o0 = old[0] if isinstance(old, list) else old
        line = (n0.strip().splitlines()[0] if n0.strip() else 'removed: ' + o0.strip().splitlines()[0]).strip()[:160]
        if OWNER.get(fn) == 'mcp_reader':
            ddl = ["    GRANT CREATE ON SCHEMA public TO mcp_reader;", "    SET LOCAL ROLE mcp_reader;",
                   f"    EXECUTE {tag}{text}{tag};", "    RESET ROLE;", "    REVOKE CREATE ON SCHEMA public FROM mcp_reader;"]
        else:
            ddl = [f"    EXECUTE {tag}{text}{tag};"]
        out += ["  BEGIN"] + ddl + [
                f"    RAISE NOTICE 'MUTATION APPLIED {name}: %', {lit(line)};",
                f"    res := res || jsonb_build_object({lit(name)}, jsonb_build_object('applied', {lit(line)}) || pg_temp.{chk}());",
                "    RAISE EXCEPTION 'undo-unit';",
                "  EXCEPTION WHEN OTHERS THEN",
                f"    IF SQLERRM <> 'undo-unit' THEN res := res || jsonb_build_object({lit(name)}, 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300)); END IF;",
                "  END;"]
    out += ["  meta := meta || jsonb_build_object('ended', clock_timestamp());",
            "  RAISE EXCEPTION 'CONTROLS-ANSWER %', jsonb_build_object('meta', meta, 'units', res)::text;",
            "END\n$units$;\n"]
    return '\n'.join(out)


def call(kind, muts, extra=False, io=False):
    return (HEAD + f"-- {kind}: the migration text (md5 {MIG_MD5}), fixtures, the checks" + (f", mutation units {', '.join(muts)}" if muts else '') + "\n"
            + HELPERS + "-- ---------------------------------------------------------------- migration 20261217100000 (as committed)\n"
            + MIGRATION + "-- ---------------------------------------------------------------- end of the migration text\n"
            + FIXTURES + CHECKS + (EXTRA if extra else '') + (IO if io else '') + pick_sql()
            + units(muts, 'checks2' if extra else 'checks3' if io else 'checks'))


ROLLBACK = rd('supabase/tests/backlog-4284/rollback-20261217100000.sql')


# cost: one include_items page whose first template has 2000 items at the longest text, through the anon tool with
# statement_timeout 3s in force for that statement; variant = the reader as committed, or a mutation of it
COST = r"""DO $fxz$
DECLARE r jsonb;
BEGIN
  PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY['Z', 'OZ', 'Z_big', 'Z_s1']) x;
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  VALUES (pg_temp.f('Z'), 'fx4284-' || left(pg_temp.s('RUN'), 8) || '-z@example.test', 'authenticated', 'authenticated',
          '00000000-0000-0000-0000-000000000000', '{"provider":"email"}', '{}', now(), now());
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  VALUES (pg_temp.f('Z'), 'fx4284-' || left(pg_temp.s('RUN'), 8) || '-z@example.test', 'email', pg_temp.s('Z'), 'Fixture 4284 Z') ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug) VALUES (pg_temp.f('OZ'), 'Fixture 4284 OZ', 'fx4284-oz-' || left(pg_temp.s('RUN'), 12));
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (pg_temp.f('OZ'), (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1),
          '{"cloud_autosave_assignable":{"enabled":true},"transaction_checklists":{"enabled":true}}');
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status, created_at)
  VALUES (gen_random_uuid(), pg_temp.f('OZ'), pg_temp.f('Z'), 'agent', 'active', now() - interval '5 days');
  INSERT INTO public.checklist_templates (id, organization_id, name, sort_order) VALUES
    (pg_temp.f('Z_big'), pg_temp.f('OZ'), 'KT4284 Z_big', 1), (pg_temp.f('Z_s1'), pg_temp.f('OZ'), 'KT4284 Z_s1', 2);
  INSERT INTO public.checklist_template_items (template_id, title, description, is_required, sort_order)
  SELECT pg_temp.f('Z_big'), repeat('t', 299) || (g % 10), repeat('d', 2000), g % 2 = 0, g FROM generate_series(1, 2000) g;
  INSERT INTO public.checklist_template_items (template_id, title, sort_order) VALUES (pg_temp.f('Z_s1'), 'Step', 0);
  SET LOCAL session_replication_role = origin;
  PERFORM set_config('fx.O', pg_temp.s('OZ'), true);
  PERFORM set_config('fx.u', pg_temp.s('Z'), true);
  r := pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.assign_member_addon(current_setting(''fx.O'')::uuid, current_setting(''fx.u'')::uuid, ''cloud_autosave'', true, NULL::timestamptz)', 'service_role'));
  PERFORM pg_temp.fx_check('assign Z:OZ', r ->> 'state' = 'assigned', r::text);
  r := pg_temp.as_user('Z', format('SELECT public.set_my_cloud_autosave(%L::uuid, true, %s, NULL::uuid)', pg_temp.s('Z'), (SELECT public._cloud_autosave_current_notice_version())));
  PERFORM pg_temp.fx_check('enable Z', r ->> 'success' = 'true', r::text);
  PERFORM pg_temp.conn('KZ3', 'Z', 'mcp:todos', 3);
  PERFORM pg_temp.fx_check('2000 items', (SELECT count(*) FROM public.checklist_template_items WHERE template_id = pg_temp.f('Z_big')) = 2000, NULL);
END
$fxz$;
CREATE TEMP TABLE t_cost (k text PRIMARY KEY, v jsonb) ON COMMIT DROP;
CREATE FUNCTION pg_temp.cost_step() RETURNS void LANGUAGE plpgsql AS $h$
DECLARE r jsonb; t0 timestamptz := clock_timestamp();
BEGIN
  r := pg_temp.lst('KZ3', true, NULL);
  INSERT INTO pg_temp.t_cost VALUES ('page', jsonb_build_object('ms', round(extract(epoch FROM clock_timestamp() - t0) * 1000), 'ok', r ->> 'ok', 'error', r ->> 'error',
    'bytes', octet_length(r::text), 'first', (SELECT jsonb_build_object('omitted', e -> 'items_omitted', 'has_items', e ? 'items', 'total', e -> 'items_total')
      FROM jsonb_array_elements(coalesce(r -> 'result' -> 'templates', '[]')) e WHERE e ->> 'template_id' = pg_temp.s('Z_big')),
    'next', r -> 'result' -> 'page' ->> 'next_cursor' IS NOT NULL));
END $h$;
"""
COST_END = r"""SET LOCAL statement_timeout = '90s';
DO $cost$
DECLARE a jsonb;
BEGIN
  a := jsonb_build_object('variant', '@VARIANT@', 'migration_md5', '@MIGMD5@', 'statement_timeout_during_page', '3s',
    'reader_md5_run', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = 'public._mcp_r_list_templates(boolean,integer,uuid)'::regprocedure),
    'page', (SELECT v FROM pg_temp.t_cost WHERE k = 'page'),
    'log', pg_temp.last_log('KZ3'));
  RAISE EXCEPTION 'COST-ANSWER %', a::text;
END
$cost$;
"""


def cost_call(mut):
    ddl = ''
    if mut:
        fn, old, new, _ = MUTATIONS[mut]
        text = mutate(fn, old, new)
        if mut == 'M_cost_old':
            body = re.search(r'\$fn\$(.*?)\$fn\$', text, re.S).group(1)
            assert hashlib.md5(body.encode('utf-8')).hexdigest() == OLD_READER_MD5, 'the restored reader is not the 0c6bfafb1 body'
        ddl = ("-- ---------------------------------------------------------------- mutation " + mut + " (" + MUTATIONS[mut][3] + ")\n"
               "GRANT CREATE ON SCHEMA public TO mcp_reader;\nSET ROLE mcp_reader;\n" + text + "\nRESET ROLE;\nREVOKE CREATE ON SCHEMA public FROM mcp_reader;\n")
    return (HEAD + f"-- cost ({mut or 'the reader as committed'}): one include_items page, a first template of 2000 items at the longest text, statement_timeout 3s (migration md5 {MIG_MD5})\n"
            + HELPERS + "-- ---------------------------------------------------------------- migration 20261217100000 (as committed)\n"
            + MIGRATION + "-- ---------------------------------------------------------------- end of the migration text\n"
            + ddl + FIXTURES + COST + "SET LOCAL statement_timeout = '3s';\nSELECT pg_temp.cost_step();\n"
            + COST_END.replace('@MIGMD5@', MIG_MD5).replace('@VARIANT@', mut or 'committed'))


def rollback_call(with_rows):
    """the migration, (a call-log row naming a template tool), the rollback file, then the state it left"""
    want = 'wide' if with_rows else 'narrow'
    row = ("INSERT INTO public.mcp_call_log (event, tool, outcome, ended_at) VALUES ('call', 'list_checklist_templates', 'refused', now());\n"
           if with_rows else '')
    return (HEAD + f"-- rollback ({'a call-log row names a template tool: the wide tool CHECK stays' if with_rows else 'no call-log row names a template tool: the old tool CHECK is put back'})\n"
            + "-- ---------------------------------------------------------------- migration 20261217100000 (as committed)\n"
            + MIGRATION + "-- ---------------------------------------------------------------- end of the migration text\n"
            + row
            + "-- ---------------------------------------------------------------- rollback-20261217100000.sql (as committed)\n"
            + ROLLBACK + "-- ---------------------------------------------------------------- end of the rollback text\n"
            + "DO $rb$\nDECLARE a jsonb;\nBEGIN\n"
            + "  a := jsonb_build_object('functions_left', (SELECT count(*) FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace\n"
            + "         WHERE n.nspname = 'public' AND p.proname IN ('_mcp_pick_org_from', '_mcp_pick_org', '_mcp_templates_min_notice', '_mcp_conn_templates',\n"
            + "               '_mcp_templates_org', '_mcp_templates_visible', '_mcp_r_list_templates', 'mcp_template_access', 'mcp_list_checklist_templates')),\n"
            + "    'tool_check_wide', position('attach_template' IN (SELECT pg_catalog.pg_get_constraintdef(c.oid) FROM pg_catalog.pg_constraint c\n"
            + "         WHERE c.conrelid = 'public.mcp_call_log'::regclass AND c.conname = 'mcp_call_log_tool_check')) > 0,\n"
            + "    'mcp_reader_create', has_schema_privilege('mcp_reader', 'public', 'CREATE'), 'role', current_user);\n"
            + f"  IF (a ->> 'functions_left')::int <> 0 OR (a ->> 'tool_check_wide')::boolean IS DISTINCT FROM {'true' if with_rows else 'false'} OR (a ->> 'mcp_reader_create')::boolean THEN\n"
            + "    RAISE EXCEPTION 'ROLLBACK-FAILED %', a::text;\n  END IF;\n"
            + f"  RAISE EXCEPTION 'ROLLBACK-ANSWER {want} %', a::text;\nEND\n$rb$;\n")


# cap: include_items pages of the item-heavy fixture, one top-level statement per page with statement_timeout 3s in
# force (anon's limit), each page timed; then the answer
STEP = """SELECT pg_temp.cap_step();\n"""
CAP = r"""CREATE TEMP TABLE t_cap (n int PRIMARY KEY, page jsonb) ON COMMIT DROP;
CREATE FUNCTION pg_temp.cap_step() RETURNS void LANGUAGE plpgsql AS $h$
DECLARE c text; n int; r jsonb; t0 timestamptz;
BEGIN
  SELECT count(*), (SELECT x.page ->> 'next' FROM pg_temp.t_cap x ORDER BY x.n DESC LIMIT 1) INTO n, c FROM pg_temp.t_cap;
  IF n > 0 AND c IS NULL THEN RETURN; END IF;
  t0 := clock_timestamp();
  r := pg_temp.lst('KX3', true, c);
  INSERT INTO pg_temp.t_cap VALUES (n + 1, jsonb_build_object('ms', round(extract(epoch FROM clock_timestamp() - t0) * 1000), 'ok', r ->> 'ok',
    'error', r ->> 'error', 'returned', r -> 'result' -> 'page' -> 'returned', 'bytes', octet_length(r::text),
    'next', r -> 'result' -> 'page' ->> 'next_cursor'));
END $h$;
"""
CAP_END = r"""SET LOCAL statement_timeout = '90s';
DO $cap$
DECLARE a jsonb;
BEGIN
  a := jsonb_build_object('migration_md5', '@MIGMD5@', 'statement_timeout_during_pages', '3s',
    'pages', (SELECT jsonb_agg(x.page - 'next' ORDER BY x.n) FROM pg_temp.t_cap x),
    'worst_ms', (SELECT max((x.page ->> 'ms')::int) FROM pg_temp.t_cap x),
    'all_ok', (SELECT bool_and(x.page ->> 'ok' = 'true') FROM pg_temp.t_cap x),
    'ended', (SELECT x.page ->> 'next' IS NULL FROM pg_temp.t_cap x ORDER BY x.n DESC LIMIT 1));
  IF (a ->> 'all_ok')::boolean IS NOT TRUE OR (a ->> 'ended')::boolean IS NOT TRUE THEN
    RAISE EXCEPTION 'CAP-FAILED %', a::text;
  END IF;
  RAISE EXCEPTION 'CAP-ANSWER %', a::text;
END
$cap$;
"""


def cap_call():
    return (HEAD + f"-- cap: include_items pages of the item-heavy fixture timed one statement each, statement_timeout 3s (migration md5 {MIG_MD5})\n"
            + HELPERS + "-- ---------------------------------------------------------------- migration 20261217100000 (as committed)\n"
            + MIGRATION + "-- ---------------------------------------------------------------- end of the migration text\n"
            + FIXTURES + CHECKS + IO + CAP + "SET LOCAL statement_timeout = '3s';\n" + STEP * 8 + CAP_END.replace('@MIGMD5@', MIG_MD5))


GUARD = ("  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '20261217100000') THEN\n"
         "    bad := bad || ('later version in the ledger: ' || (SELECT min(m.version) FROM supabase_migrations.schema_migrations m WHERE m.version > '20261217100000'));\n"
         "  END IF;\n")


def rollback_later_call(mutated=False):
    """the migration, a later version in the ledger, then the rollback file: its pre-check must refuse. mutated: the
    rollback's later-version guard removed (its control: the rollback then runs, and the call says so)"""
    rb = ROLLBACK
    if mutated:
        assert rb.count(GUARD) == 1, 'MUTATION MATCHED not once'
        rb = rb.replace(GUARD, '')
    return (HEAD + f"-- rollback {'with its later-version guard REMOVED (control)' if mutated else 'refused'}: a later version is in the ledger (migration md5 {MIG_MD5})\n"
            + "-- ---------------------------------------------------------------- migration 20261217100000 (as committed)\n"
            + MIGRATION + "-- ---------------------------------------------------------------- end of the migration text\n"
            + "INSERT INTO supabase_migrations.schema_migrations (version, name) VALUES ('20261217110000', 'fx4284_planted_later_version');\n"
            + "-- ---------------------------------------------------------------- rollback-20261217100000.sql (as committed)\n"
            + rb + "-- ---------------------------------------------------------------- end of the rollback text\n"
            + "DO $rb$\nBEGIN\n  RAISE EXCEPTION 'ROLLBACK-NOT-REFUSED: the rollback ran with a later version in the ledger';\nEND\n$rb$;\n")


def files():
    out = {'harness-4284-controls.sql': call('controls', []),
           'harness-4284-rollback-narrow.sql': rollback_call(False), 'harness-4284-rollback-wide.sql': rollback_call(True),
           'harness-4284-cap.sql': cap_call(), 'harness-4284-rollback-later.sql': rollback_later_call(),
           'harness-4284-rollback-later-mut.sql': rollback_later_call(mutated=True),
           'harness-4284-cost-old.sql': cost_call('M_cost_old'), 'harness-4284-cost-new.sql': cost_call(None),
           'harness-4284-cost-wrong.sql': cost_call('M_cost_wrong')}
    for k, muts in CALLS.items():
        out[f'harness-4284-{k}.sql'] = call(k, muts)
    for k, muts in EXTRA_CALLS.items():
        out[f'harness-4284-{k}.sql'] = call(k, muts, extra=True)
    for k, muts in IO_CALLS.items():
        out[f'harness-4284-{k}.sql'] = call(k, muts, io=True)
    # BACKLOG-4284 PR-2 (migration 20261217110000): its calls and footprint-pr2.txt, built by build_pr2.py
    out.update(pr2().files())
    # BACKLOG-4284 PR-5 (migration 20261217120000): the C9b call, built by build_pr5.py
    out.update(pr5().files())
    return out


def pr2():
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import build_pr2
    return build_pr2


def pr5():
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import build_pr5
    return build_pr5


if __name__ == '__main__':
    mode = sys.argv[1:2]
    if mode == ['write']:
        for n, t in files().items():
            open(os.path.join(HERE, n), 'w', encoding='utf-8', newline='').write(t)
            print('written', n, len(t))
    elif mode == ['check']:
        fs = files()
        bad = [n for n, t in fs.items() if not os.path.exists(os.path.join(HERE, n)) or open(os.path.join(HERE, n), encoding='utf-8', newline='').read() != t]
        # PR-2 calls: every UPDATE / DELETE the harness writes is keyed (the settings row, or rows of the call)
        unkeyed = [f'{n}: {p}' for n, t in fs.items() if n.startswith(('harness-4284w-', 'harness-4284p-')) for p in pr2().keyed(t)]
        # PR-2 calls: the pre-send rules (last statement an unconditional outer RAISE EXCEPTION; SET LOCAL
        # session_replication_role only; no COMMIT)
        unkeyed += [f'{n}: {p}' for n, t in fs.items() if n.startswith(('harness-4284w-', 'harness-4284p-')) for p in pr2().presend(t)]
        # the shipped calls and the PR-3 capture call: their final RAISE prints only variables (the answer is built in a guarded block before it)
        unkeyed += [f'{n}: {p}' for n, t in fs.items() if n.startswith(('harness-4284w-shipped', 'harness-4284p-')) for p in pr2().final_raise_plain(t)]
        # PR-5 call: the same two rules (its embedded migration and rollback statement arrays excluded from keyed)
        unkeyed += [f'{n}: {p}' for n, t in fs.items() if n.startswith('harness-4284c-') for p in pr5().keyed(t) + pr2().presend(t)]
        print('check: ' + ('OK' if not bad else 'differs: ' + ', '.join(bad)))
        print('keyed and pre-send rules: ' + ('OK' if not unkeyed else 'PROBLEMS: ' + '; '.join(unkeyed)))
        sys.exit(1 if bad or unkeyed else 0)
    elif mode == ['selftest']:
        sys.exit(pr2().selftest('--control-green-ok' in sys.argv))
    else:
        print(__doc__)
        sys.exit(2)
