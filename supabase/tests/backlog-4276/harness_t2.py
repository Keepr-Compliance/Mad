"""BACKLOG-4276 PR-2 (T2): the rolled-back hosted-test calls for migration 20261220160000. Imported by gen_t2.py, which
writes and checks them. WRITTEN, NOT SENT: the send list is on the tracker.

Each call is ONE transaction that ends in RAISE EXCEPTION, so nothing it does persists. Fixtures (invented
'@example.test' users, four brokerages, members, plans with overrides, the brokerage switches, submissions with
checklists, notes, one message and one attachment, one agent cloud_deals row; ids from gen_random_uuid()) are made once
per call; team connections are made through the real T1 consent chain (begin, view, approve, exchange). Then, per unit,
in a subtransaction that undoes itself: migration 20261220160000 is applied (as committed, then the unit's one named
mutation on top), and every check runs:

  C1   cross-brokerage: an explicit organization_id the caller does not qualify for is refused; another brokerage's
       submission id is not found; a member of two brokerages must choose (choose_brokerage, with the list) and reads each
       one only when named; a member of one brokerage gets it by default; no other brokerage's row in any answer
  C2   the agent's unsubmitted cloud_deals row (organization_id = the brokerage) appears in no answer; no team reader names
       a cloud_ object (catalog)
  C3   an 'uploading' submission is never shown or counted (a deal whose newest version is uploading still shows its
       previous one); an older version is never shown
  C4   checklists carry the brokerage's ticks only (an item the agent ticked and the broker did not is unchecked and
       missing); a checklist removed at review is left out; counts, never message or attachment content; notes with author
  C5   the role is checked on every call: demoted to agent, or suspended, the next call is refused, not logged against the
       brokerage and not counted
  C6   the brokerage switch off, or the plan key off: refused
  C7   a team connection approved on an approval page before version 4: reconnect_needed; a personal (mcp:read)
       connection: not_connected on team tools; a team connection: not_connected on personal tools; mcp_team_access
  C9   no API role reaches the internals or the readers; authenticated cannot call a team tool; a wrong portal secret
  C10  no row the tools read changes; the read-only setting is undone; every team reader STABLE and a reader (catalog)
  C11  50 rows a page (next_cursor), the brokerage counter (60 a minute), the 80000-byte answer bound (items left out,
       counts kept), the call log's organization_id and row count
  C13  list_team_submissions equals the Reports row function, row for row; team_report's total and by_status equal it
  rerun / rollback  a second run refuses; the rollback refuses when a body changed; it keeps the call-log list and column
       while log rows name team tools; with none, it puts back the narrower list and drops the column

The call is valid only on a database with 20261220150000 (T1) applied and 20261220160000 not applied: the fixtures stop
the call otherwise, and the migration's pre-check refuses (every unit reports T_applied red).
"""
import json
import re

import harness_t1 as H1

CALL_SIZE = 6

HEAD = H1.HEAD.replace('gen_t1.py', 'gen_t2.py')
# T1's helpers (claims, call_as, the consent chain, run, fx_check), with this lane's fixture prefix
HELPERS = H1.HELPERS.replace('p4276t1', 'p4276t2') + r"""-- T2: tool calls. clear: this call's per-minute counters (connections, users, brokerages); tt: clear, then call;
-- tt_raw: call without clearing. The answer as jsonb.
CREATE FUNCTION pg_temp.clear() RETURNS void LANGUAGE sql AS $h$
  DELETE FROM public.mcp_rate_counters
   WHERE bucket IN (SELECT p || v::text FROM pg_temp.t_fx, unnest(ARRAY['call_conn:', 'call_user:', 'call_org_team:']) p)
$h$;
CREATE FUNCTION pg_temp.tt_raw(fn text, k text, extra text) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.%I(%L, %L::bytea, %L%s)', fn, pg_temp.secret(), pg_temp.hx(pg_temp.dg(k)), pg_temp.res(),
                                                  CASE WHEN extra = '' THEN '' ELSE ', ' || extra END), 'anon'))
$h$;
CREATE FUNCTION pg_temp.tt(fn text, k text, extra text) RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  PERFORM pg_temp.clear();
  RETURN pg_temp.tt_raw(fn, k, extra);
END $h$;
CREATE FUNCTION pg_temp.q(k text) RETURNS text LANGUAGE sql STABLE AS $h$ SELECT format('%L::uuid', pg_temp.s(k)) $h$;
-- the latest call-log row of connection k (plpgsql, not sql: mcp_call_log.organization_id is added by the migration later in the call)
CREATE FUNCTION pg_temp.lastlog(k text) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE v jsonb;
BEGIN
  SELECT to_jsonb(x) INTO v FROM (SELECT l.tool, l.outcome, l.organization_id = pg_temp.f('OT') AS org_ot, l.organization_id IS NULL AS org_null,
                                         l.rows_returned FROM public.mcp_call_log l WHERE l.connection_id = pg_temp.f(k) ORDER BY l.id DESC LIMIT 1) x;
  RETURN v;
END $h$;
CREATE FUNCTION pg_temp.org_counted(o text) RETURNS boolean LANGUAGE sql VOLATILE AS $h$
  SELECT EXISTS (SELECT 1 FROM public.mcp_rate_counters c WHERE c.bucket = 'call_org_team:' || pg_temp.s(o))
$h$;
-- every row the tools read, of this call's brokerages
CREATE FUNCTION pg_temp.snap() RETURNS text LANGUAGE sql VOLATILE AS $h$
  SELECT md5(coalesce((SELECT string_agg(to_jsonb(s)::text, '|' ORDER BY s.id) FROM public.transaction_submissions s WHERE s.organization_id IN (SELECT v FROM pg_temp.t_fx)), '')
          || coalesce((SELECT string_agg(to_jsonb(h)::text, '|' ORDER BY h.id) FROM public.submission_checklists h WHERE h.submission_id IN (SELECT v FROM pg_temp.t_fx)), '')
          || coalesce((SELECT string_agg(to_jsonb(i)::text, '|' ORDER BY i.id) FROM public.submission_checklist_items i WHERE i.submission_id IN (SELECT v FROM pg_temp.t_fx)), '')
          || coalesce((SELECT string_agg(to_jsonb(k)::text, '|' ORDER BY k.id) FROM public.submission_comments k WHERE k.submission_id IN (SELECT v FROM pg_temp.t_fx)), '')
          || coalesce((SELECT string_agg(to_jsonb(d)::text, '|' ORDER BY d.id) FROM public.cloud_deals d WHERE d.id = pg_temp.f('CD')), ''))
$h$;
-- the Reports row function as user u: {ids, total} for p_org o, statuses st (NULL: all), the first page of 50
CREATE FUNCTION pg_temp.rows_multi(u text, o text, st text) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.as_user(u, format('SELECT jsonb_build_object(''ids'', coalesce(jsonb_agg(to_jsonb(x.id) ORDER BY x.rk), ''[]''::jsonb), ''total'', coalesce(max(x.total_count), 0)) '
                                   'FROM public.broker_report_submissions_rows_multi(%L::uuid, NULL::uuid, %s, NULL::uuid[], NULL::timestamptz, NULL::timestamptz, ''newest'', 50, 0) '
                                   'WITH ORDINALITY x(id, a, b, c, d, e, f, g, h, i, j, total_count, rk)',
                                   pg_temp.s(o), CASE WHEN st IS NULL THEN 'NULL::text[]' ELSE format('ARRAY[%L]::text[]', st) END))
$h$;
"""

# users and memberships: role@org (license status). Keepr Cloud: BC only (a personal mcp:read connection).
USERS = ['AD', 'BK', 'IT', 'MB', 'BC', 'AG', 'AG2', 'AX', 'BX', 'NS', 'NP']
ORGS = ['OT', 'OX', 'ON', 'OQ']
MEMBERS = [('OT', 'AD', 'admin'), ('OT', 'BK', 'broker'), ('OT', 'IT', 'it_admin'), ('OT', 'MB', 'broker'), ('OT', 'BC', 'broker'),
           ('OT', 'AG', 'agent'), ('OT', 'AG2', 'agent'), ('OX', 'BX', 'broker'), ('OX', 'MB', 'broker'), ('OX', 'AX', 'agent'),
           ('ON', 'NS', 'broker'), ('OQ', 'NP', 'broker')]
SUBS = ['S1', 'S1B', 'S2', 'S3', 'S4', 'S4U', 'S5', 'SBIG', 'H1', 'H2', 'HB', 'I1', 'I2', 'I3', 'I4', 'CD']
VISIBLE_OT = 56  # S1B, S2, S4, SBIG and 52 bulk submissions

FIXTURES = r"""DO $fx$
DECLARE r jsonb; ua text;
BEGIN
  PERFORM pg_temp.put('RUN', gen_random_uuid());
  PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY[{{KEYS}}]) x;
  PERFORM pg_temp.fx_check('20261220150000 applied, 20261220160000 not',
    EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261220150000')
    AND NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261220160000'), NULL);
  -- DIRECT (GoTrue, the billing flows and the desktop's submit path write these): users, organizations, members, plans,
  -- submissions and their copies; triggers off while they are written
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  SELECT pg_temp.f(u), 'fx4276t2-' || left(pg_temp.s('RUN'), 8) || '-' || lower(u) || '@example.test', 'authenticated', 'authenticated',
         '00000000-0000-0000-0000-000000000000', '{"provider":"email"}', '{}', now(), now()
    FROM unnest(ARRAY[{{USERS}}]) u;
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  SELECT pg_temp.f(u), 'fx4276t2-' || left(pg_temp.s('RUN'), 8) || '-' || lower(u) || '@example.test', 'email', pg_temp.s(u), 'Fixture 4276 ' || u
    FROM unnest(ARRAY[{{USERS}}]) u ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug)
  SELECT pg_temp.f(o), 'Fixture 4276 ' || o, 'fx4276t2-' || lower(o) || '-' || left(pg_temp.s('RUN'), 12)
    FROM unnest(ARRAY[{{ORGS}}]) o;
  -- the highest plan tier (no override is above it); team tools, the broker portal and Reports on by override, except
  -- ai_team_tools in OQ; Keepr Cloud assignable in OT
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  SELECT pg_temp.f(o), (SELECT p.id FROM public.plans p ORDER BY public.tier_rank(p.tier) DESC, p.sort_order, p.name LIMIT 1),
         jsonb_build_object('ai_team_tools', jsonb_build_object('enabled', o <> 'OQ'), 'broker_portal_access', jsonb_build_object('enabled', true),
                            'broker_reports', jsonb_build_object('enabled', true), 'cloud_autosave_assignable', jsonb_build_object('enabled', true))
    FROM unnest(ARRAY[{{ORGS}}]) o;
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status, created_at)
  SELECT gen_random_uuid(), pg_temp.f(m[1]), pg_temp.f(m[2]), m[3], 'active', now() - interval '10 days'
    FROM (VALUES {{MEMBERS}}) x(m);
  -- submissions: OT by AG (D1 v1 then v2; D2 approved; D3 uploading; D4 v1 needs_changes then v2 uploading; a large one),
  -- OT by AG2 (52), OX by AX (one)
  INSERT INTO public.transaction_submissions (id, organization_id, submitted_by, local_transaction_id, property_address, property_city,
         property_state, transaction_type, listing_price, sale_price, status, version, parent_submission_id, reviewed_at, created_at)
  VALUES (pg_temp.f('S1'), pg_temp.f('OT'), pg_temp.f('AG'), 'fx-d1', 'OLDVERSION-MARKER 1 Fixture Lane', 'Fixture City', 'CA', 'purchase', 400000, NULL, 'submitted', 1, NULL, NULL, now() - interval '10 days'),
         (pg_temp.f('S1B'), pg_temp.f('OT'), pg_temp.f('AG'), 'fx-d1', 'Fx 1 Visible Lane', 'Fixture City', 'CA', 'purchase', 400000, NULL, 'under_review', 2, pg_temp.f('S1'), NULL, now() - interval '5 days'),
         (pg_temp.f('S2'), pg_temp.f('OT'), pg_temp.f('AG'), 'fx-d2', 'Fx 2 Approved Lane', 'Fixture City', 'CA', 'sale', 500000, 510000, 'approved', 1, NULL, now() - interval '1 day', now() - interval '8 days'),
         (pg_temp.f('S3'), pg_temp.f('OT'), pg_temp.f('AG'), 'fx-d3', 'UPLOADING-MARKER 3 Fixture Lane', 'Fixture City', 'CA', 'purchase', 300000, NULL, 'uploading', 1, NULL, NULL, now() - interval '2 days'),
         (pg_temp.f('S4'), pg_temp.f('OT'), pg_temp.f('AG'), 'fx-d4', 'Fx 4 Needs Changes Lane', 'Fixture City', 'CA', 'purchase', 350000, NULL, 'needs_changes', 1, NULL, NULL, now() - interval '6 days'),
         (pg_temp.f('S4U'), pg_temp.f('OT'), pg_temp.f('AG'), 'fx-d4', 'UPLOADING-MARKER 4 Fixture Lane', 'Fixture City', 'CA', 'purchase', 350000, NULL, 'uploading', 2, pg_temp.f('S4'), NULL, now() - interval '1 day'),
         (pg_temp.f('SBIG'), pg_temp.f('OT'), pg_temp.f('AG'), 'fx-big', 'Fx Big Lane', 'Fixture City', 'CA', 'purchase', 900000, NULL, 'submitted', 1, NULL, NULL, now() - interval '3 days'),
         (pg_temp.f('S5'), pg_temp.f('OX'), pg_temp.f('AX'), 'fx-d5', 'OX-MARKER 5 Fixture Lane', 'Fixture City', 'CA', 'purchase', 200000, NULL, 'submitted', 1, NULL, NULL, now() - interval '4 days');
  INSERT INTO public.transaction_submissions (id, organization_id, submitted_by, local_transaction_id, property_address, property_city,
         property_state, transaction_type, listing_price, status, version, created_at)
  SELECT gen_random_uuid(), pg_temp.f('OT'), pg_temp.f('AG2'), 'fx-bulk-' || n, 'Fx bulk ' || n || ' Lane', 'Fixture City', 'CA', 'purchase',
         100000 + n, 'submitted', 1, now() - make_interval(mins => n)
    FROM generate_series(1, 52) n;
  -- S1B checklists: H1 live (I1 agent-ticked only, I2 broker-ticked only, I3 optional); H2 removed at review (I4)
  INSERT INTO public.submission_checklists (id, submission_id, template_name, sort_order, removed_at_review_by, removed_at_review_at)
  VALUES (pg_temp.f('H1'), pg_temp.f('S1B'), 'Fx Purchase', 0, NULL, NULL),
         (pg_temp.f('H2'), pg_temp.f('S1B'), 'Fx Removed', 1, pg_temp.f('AD'), now()),
         (pg_temp.f('HB'), pg_temp.f('SBIG'), 'Fx Big', 0, NULL, NULL);
  INSERT INTO public.submission_checklist_items (id, submission_id, submission_checklist_id, title, is_required, is_checked, sort_order,
         reviewer_checked, reviewer_checked_by, reviewer_checked_at)
  VALUES (pg_temp.f('I1'), pg_temp.f('S1B'), pg_temp.f('H1'), 'Fx item agent-ticked', true, true, 0, false, NULL, NULL),
         (pg_temp.f('I2'), pg_temp.f('S1B'), pg_temp.f('H1'), 'Fx item broker-ticked', true, false, 1, true, pg_temp.f('BK'), now()),
         (pg_temp.f('I3'), pg_temp.f('S1B'), pg_temp.f('H1'), 'Fx item optional', false, false, 2, false, NULL, NULL),
         (pg_temp.f('I4'), pg_temp.f('S1B'), pg_temp.f('H2'), 'Fx removed item', true, false, 0, false, NULL, NULL);
  -- SBIG: 250 required items of about 300 characters, 30 notes of 1000 characters (over 80000 bytes with items)
  INSERT INTO public.submission_checklist_items (id, submission_id, submission_checklist_id, title, is_required, is_checked, sort_order, reviewer_checked)
  SELECT gen_random_uuid(), pg_temp.f('SBIG'), pg_temp.f('HB'), 'Fx big item ' || n || ' ' || repeat('t', 290), true, false, n, false
    FROM generate_series(1, 250) n;
  INSERT INTO public.submission_comments (submission_id, user_id, content, is_internal, created_at)
  SELECT pg_temp.f('SBIG'), pg_temp.f('BK'), 'Fx big note ' || n || ' ' || repeat('n', 990), true, now() - make_interval(mins => n)
    FROM generate_series(1, 30) n;
  INSERT INTO public.submission_comments (submission_id, user_id, content, is_internal, created_at)
  VALUES (pg_temp.f('S1B'), pg_temp.f('BK'), 'NOTE-BK fixture review note', true, now());
  INSERT INTO public.submission_messages (submission_id, channel, direction, subject, body_text, sent_at)
  VALUES (pg_temp.f('S1B'), 'email', 'inbound', 'MSG-SUBJECT-MARKER', 'MSG-CONTENT-MARKER fixture body', now());
  INSERT INTO public.submission_attachments (submission_id, filename, mime_type, storage_path)
  VALUES (pg_temp.f('S1B'), 'ATT-MARKER.pdf', 'application/pdf', 'fx4276t2/ATT-MARKER.pdf');
  -- notes and counts bound to the submission read: S2 (same brokerage) and S5 (OX) have their own note, message and
  -- attachment; their notes are dated just before NOTE-BK, so they would be among the 30 newest if notes were not bound
  INSERT INTO public.submission_comments (submission_id, user_id, content, is_internal, created_at)
  VALUES (pg_temp.f('S2'), pg_temp.f('BK'), 'NOTE-S2-MARKER other submission note', true, now() - interval '10 seconds'),
         (pg_temp.f('S5'), pg_temp.f('BX'), 'OX-NOTE-MARKER other brokerage note', true, now() - interval '20 seconds');
  INSERT INTO public.submission_messages (submission_id, channel, direction, subject, body_text, sent_at)
  VALUES (pg_temp.f('S2'), 'email', 'inbound', 'Fx S2 subject', 'Fx S2 body', now()),
         (pg_temp.f('S5'), 'email', 'inbound', 'Fx S5 subject', 'Fx S5 body', now());
  INSERT INTO public.submission_attachments (submission_id, filename, mime_type, storage_path)
  VALUES (pg_temp.f('S2'), 'fx-s2.pdf', 'application/pdf', 'fx4276t2/fx-s2.pdf'),
         (pg_temp.f('S5'), 'fx-s5.pdf', 'application/pdf', 'fx4276t2/fx-s5.pdf');
  -- C2: the agent's own, unsubmitted deal in Keepr Cloud, tagged with the brokerage
  INSERT INTO public.cloud_deals (id, owner_user_id, source_install_id, local_transaction_id, organization_id, property_address, content_hash)
  VALUES (pg_temp.f('CD'), pg_temp.f('AG'), gen_random_uuid(), 'fx-cloud-1', pg_temp.f('OT'), 'CLOUD-MARKER 9 Fixture Lane', md5('fx4276t2a') || md5('fx4276t2b'));
  SET LOCAL session_replication_role = origin;
  -- the switches (T1 table): on in OT, OX, OQ; off in ON
  INSERT INTO public.org_ai_settings (organization_id, team_tools_enabled)
  SELECT pg_temp.f(o), o <> 'ON' FROM unnest(ARRAY[{{ORGS}}]) o;
  -- MCP settings for this call only (the portal secret; Keepr Cloud required to connect, as production)
  UPDATE public.mcp_settings SET portal_secret_prev_sha256 = sha256(convert_to(pg_temp.secret(), 'UTF8')), enabled = true,
         connect_requires_cloud = true WHERE id;
  PERFORM set_config('fx.secret', pg_temp.secret(), true);
  PERFORM set_config('fx.client', pg_temp.client(), true);
  PERFORM set_config('fx.ip', encode(sha256(convert_to('fx4276t2-client-ip', 'UTF8')), 'hex'), true);
  r := pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.mcp_register_client(current_setting(''fx.secret''), current_setting(''fx.client''), ''Fixture app'', ARRAY[''https://claude.ai/api/mcp/auth_callback''], decode(current_setting(''fx.ip''), ''hex''))', 'anon'));
  PERFORM pg_temp.fx_check('register client', r ->> 'ok' = 'true', r::text);
  -- Keepr Cloud for BC (a personal mcp:read connection)
  PERFORM set_config('fx.O', pg_temp.s('OT'), true);
  PERFORM set_config('fx.u', pg_temp.s('BC'), true);
  r := pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.assign_member_addon(current_setting(''fx.O'')::uuid, current_setting(''fx.u'')::uuid, ''cloud_autosave'', true, NULL::timestamptz)', 'service_role'));
  PERFORM pg_temp.fx_check('assign BC', r ->> 'state' = 'assigned', r::text);
  r := pg_temp.as_user('BC', format('SELECT public.set_my_cloud_autosave(%L::uuid, true, %s, NULL::uuid)', pg_temp.s('BC'),
                       (SELECT public._cloud_autosave_current_notice_version())));
  PERFORM pg_temp.fx_check('enable BC', r ->> 'success' = 'true', r::text);
  -- connections through the real consent chain. IT first, on today's approval page (3): an old approval for team tools
  PERFORM pg_temp.fx_check('approval page below 4 before the team page', (SELECT s.notice_version FROM public.mcp_settings s WHERE s.id) < 4, NULL);
  r := pg_temp.chain('K_IT', 'IT', 'mcp:team');
  PERFORM pg_temp.fx_check('IT team connection (page 3)', r ->> 'exchange_scope' = 'mcp:team', r::text);
  -- the team approval page is published as version 4 for the rest of this call
  UPDATE public.mcp_settings SET notice_version = 4 WHERE id;
  FOREACH ua IN ARRAY ARRAY['BK', 'MB', 'BX', 'AD'] LOOP
    r := pg_temp.chain('K_' || ua, ua, 'mcp:team');
    PERFORM pg_temp.fx_check(ua || ' team connection', r ->> 'exchange_scope' = 'mcp:team', r::text);
  END LOOP;
  r := pg_temp.chain('K_BC', 'BC', 'mcp:read');
  PERFORM pg_temp.fx_check('BC read connection', r ->> 'exchange_scope' = 'mcp:read', r::text);
  -- the fixture is what the Reports page sees: BK reviews OT, report scope all, 56 rows; MB reviews OX
  r := pg_temp.as_user('BK', format('SELECT jsonb_build_object(''review'', public.can_review_submission(%L::uuid), ''scope'', public.org_report_scope(%L::uuid))', pg_temp.s('OT'), pg_temp.s('OT')));
  PERFORM pg_temp.fx_check('BK reviews OT', r = '{"review": true, "scope": "all"}'::jsonb, r::text);
  r := pg_temp.rows_multi('BK', 'OT', NULL);
  PERFORM pg_temp.fx_check('OT rows', (r ->> 'total')::int = {{VISIBLE_OT}}, r::text);
  r := pg_temp.rows_multi('MB', 'OX', NULL);
  PERFORM pg_temp.fx_check('OX rows for MB', (r ->> 'total')::int = 1, r::text);
  -- the other submissions' rows are readable by the person (RLS), so an unbound reader would show them
  r := pg_temp.as_user('BK', format('SELECT jsonb_build_object(''n'', (SELECT count(*) FROM public.submission_comments k WHERE k.submission_id = %1$L::uuid), '
                                    '''m'', (SELECT count(*) FROM public.submission_messages x WHERE x.submission_id = %1$L::uuid), '
                                    '''a'', (SELECT count(*) FROM public.submission_attachments x WHERE x.submission_id = %1$L::uuid))', pg_temp.s('S2')));
  PERFORM pg_temp.fx_check('BK reads the S2 note, message and attachment', r = '{"a": 1, "m": 1, "n": 1}'::jsonb, r::text);
  r := pg_temp.as_user('MB', format('SELECT jsonb_build_object(''n'', (SELECT count(*) FROM public.submission_comments k WHERE k.submission_id = %1$L::uuid), '
                                    '''m'', (SELECT count(*) FROM public.submission_messages x WHERE x.submission_id = %1$L::uuid), '
                                    '''a'', (SELECT count(*) FROM public.submission_attachments x WHERE x.submission_id = %1$L::uuid))', pg_temp.s('S5')));
  PERFORM pg_temp.fx_check('MB reads the S5 note, message and attachment', r = '{"a": 1, "m": 1, "n": 1}'::jsonb, r::text);
END
$fx$;
"""
FIXTURES = (FIXTURES.replace('{{KEYS}}', ', '.join(f"'{k}'" for k in USERS + ORGS + SUBS))
            .replace('{{USERS}}', ', '.join(f"'{u}'" for u in USERS)).replace('{{ORGS}}', ', '.join(f"'{o}'" for o in ORGS))
            .replace('{{MEMBERS}}', ', '.join(f"(ARRAY['{o}', '{u}', '{r}'])" for o, u, r in MEMBERS))
            .replace('{{VISIBLE_OT}}', str(VISIBLE_OT)))


def P(name, cond, detail):
    return f"  res := res || jsonb_build_object('{name}', pg_temp.pass({cond}, left(({detail})::text, 900)));\n"


LIST7 = "', NULL, NULL, NULL, NULL, NULL, NULL'"  # the six list arguments after organization_id
ERR = lambda v, e: f"{v} ->> 'error' = '{e}'"


def check_body(g):
    reader_catalog = ("(SELECT bool_and(p.provolatile = 's' AND public._mcp_reader_ok(p.oid::regprocedure)) AND count(*) = 5 "
                      "FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname LIKE '\\_mcp\\_r\\_team\\_%')")
    no_cloud_catalog = ("NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace "
                        "AND p.proname LIKE '\\_mcp\\_r\\_team\\_%' AND p.prosrc ~* 'cloud_')")
    before = g.checkdef(g.TOOLS_BEFORE).replace("'", "''")
    return (
        "  -- the migration (as committed, then this unit's mutation)\n"
        "  applied := pg_temp.run({{MIG}});\n"
        + P('T_applied', "applied = 'ok'", "applied")
        + "  IF applied <> 'ok' THEN RETURN res; END IF;\n"
        "  s0 := pg_temp.snap();\n"
        "  -- BK (broker of OT only): every tool, explicit and default brokerage\n"
        f"  l1 := pg_temp.tt('mcp_team_list_submissions', 'K_BK', pg_temp.q('OT') || {LIST7});\n"
        "  lg := pg_temp.lastlog('K_BK');\n"
        f"  l2 := pg_temp.tt('mcp_team_list_submissions', 'K_BK', pg_temp.q('OT') || ', NULL, NULL, NULL, NULL, NULL, ''50''');\n"
        "  gt := pg_temp.tt('mcp_team_get_submission', 'K_BK', pg_temp.q('OT') || ', ' || pg_temp.q('S1B'));\n"
        "  mi := pg_temp.tt('mcp_team_list_missing_items', 'K_BK', pg_temp.q('OT') || ', NULL, NULL');\n"
        "  rp := pg_temp.tt('mcp_team_report', 'K_BK', pg_temp.q('OT') || ', NULL, NULL');\n"
        "  br := pg_temp.tt('mcp_team_list_brokerages', 'K_BK', '');\n"
        f"  df := pg_temp.tt('mcp_team_list_submissions', 'K_BK', 'NULL::uuid' || {LIST7});\n"
        "  al := l1::text || l2::text || gt::text || mi::text || rp::text || br::text || df::text;\n"
        "  -- C1\n"
        f"  a := pg_temp.tt('mcp_team_list_submissions', 'K_BK', pg_temp.q('OX') || {LIST7});\n"
        + P('C1_explicit_other_org_refused', ERR('a', 'not_entitled'), "a")
        + "  -- MB reviews both OT and OX (RLS lets MB read S5): only the brokerage binding keeps S5 out of an OT call\n"
          "  b := pg_temp.tt('mcp_team_get_submission', 'K_MB', pg_temp.q('OT') || ', ' || pg_temp.q('S5'));\n"
        + P('C1_other_org_submission_not_found', ERR('b', 'not_found'), "b")
        + f"  a := pg_temp.tt('mcp_team_list_submissions', 'K_MB', 'NULL::uuid' || {LIST7});\n"
        + P('C1_choose_brokerage', ERR('a', 'choose_brokerage') + " AND jsonb_array_length(a -> 'brokerages') = 2", "a")
        + f"  b := pg_temp.tt('mcp_team_list_submissions', 'K_MB', pg_temp.q('OX') || {LIST7});\n"
          f"  c := pg_temp.tt('mcp_team_list_submissions', 'K_MB', pg_temp.q('OT') || {LIST7});\n"
        + P('C1_member_of_both_reads_each_when_named',
            f"b #>> '{{result,total}}' = '1' AND b::text LIKE '%OX-MARKER%' AND b::text NOT LIKE '%Fx 1 Visible%' AND c #>> '{{result,total}}' = '{VISIBLE_OT}' AND c::text NOT LIKE '%OX-MARKER%'",
            "jsonb_build_object('ox', left(b::text, 300), 'ot', left(c::text, 300))")
        + P('C1_default_single_org', f"df ->> 'ok' = 'true' AND df #>> '{{result,organization_id}}' = pg_temp.s('OT') AND br #>> '{{result,brokerages,0,organization_id}}' = pg_temp.s('OT') AND jsonb_array_length(br #> '{{result,brokerages}}') = 1",
            "jsonb_build_object('df', left(df::text, 200), 'br', br)")
        + P('C1_no_other_org_rows', "al NOT LIKE '%OX-MARKER%'", "left(al, 200)")
        + "  -- C2\n"
        + P('C2_cloud_never_shown', f"al NOT LIKE '%CLOUD-MARKER%' AND c::text NOT LIKE '%CLOUD-MARKER%' AND {no_cloud_catalog}",
            f"jsonb_build_object('in_answer', al LIKE '%CLOUD-MARKER%', 'catalog', {no_cloud_catalog})")
        + "  -- C3\n"
        + "  a := pg_temp.tt('mcp_team_get_submission', 'K_BK', pg_temp.q('OT') || ', ' || pg_temp.q('S3'));\n"
          "  b := pg_temp.tt('mcp_team_get_submission', 'K_BK', pg_temp.q('OT') || ', ' || pg_temp.q('S4'));\n"
        + P('C3_uploading_hidden', f"al NOT LIKE '%UPLOADING-MARKER%' AND {ERR('a', 'not_found')} AND b ->> 'ok' = 'true' AND (rp #>> '{{result,by_status,uploading}}') IS NULL",
            "jsonb_build_object('s3', a, 's4', left(b::text, 200), 'by_status', rp #> '{result,by_status}')")
        + "  a := pg_temp.tt('mcp_team_get_submission', 'K_BK', pg_temp.q('OT') || ', ' || pg_temp.q('S1'));\n"
        + P('C3_latest_version_only', f"al NOT LIKE '%OLDVERSION-MARKER%' AND {ERR('a', 'not_found')} AND l1 #>> '{{result,total}}' = '{VISIBLE_OT}' AND rp #>> '{{result,total}}' = '{VISIBLE_OT}'",
            "jsonb_build_object('s1', a, 'list_total', l1 #> '{result,total}', 'report_total', rp #> '{result,total}')")
        + "  -- C4\n"
        + "  d := (SELECT x FROM jsonb_array_elements(mi #> '{result,submissions}') x WHERE x ->> 'submission_id' = pg_temp.s('S1B'));\n"
        + P('C4_broker_ticks_only',
            "jsonb_array_length(gt #> '{result,checklists}') = 1 AND gt #>> '{result,checklists,0,name}' = 'Fx Purchase'"
            " AND gt #> '{result,checklists,0,items}' @> '[{\"title\": \"Fx item agent-ticked\", \"broker_checked\": false}, {\"title\": \"Fx item broker-ticked\", \"broker_checked\": true}]'::jsonb"
            " AND gt #>> '{result,checklists,0,summary}' = '1 of 2 required items checked by the brokerage'"
            " AND al NOT LIKE '%is_checked%' AND al NOT LIKE '%Fx removed item%'"
            " AND d ->> 'missing_required' = '1' AND d -> 'items' = '[\"Fx item agent-ticked\"]'::jsonb",
            "jsonb_build_object('checklists', gt #> '{result,checklists}', 'missing', d)")
        + P('C4_counts_not_content',
            "gt #>> '{result,message_count}' = '1' AND gt #>> '{result,attachment_count}' = '1'"
            " AND gt #>> '{result,notes,0,author}' = 'Fixture 4276 BK (broker)' AND gt #>> '{result,notes,0,text}' = 'NOTE-BK fixture review note'"
            " AND al NOT LIKE '%MSG-CONTENT-MARKER%' AND al NOT LIKE '%MSG-SUBJECT-MARKER%' AND al NOT LIKE '%ATT-MARKER%'",
            "left(gt::text, 600)")
        + "  -- notes and counts are those of the submission read (S2 in OT and S5 in OX have their own); MB is in both brokerages\n"
          "  b := pg_temp.tt('mcp_team_get_submission', 'K_MB', pg_temp.q('OT') || ', ' || pg_temp.q('S1B'));\n"
        + P('C4_notes_bound',
            "jsonb_array_length(gt #> '{result,notes}') = 1 AND gt #>> '{result,notes_total}' = '1' AND gt::text NOT LIKE '%NOTE-S2-MARKER%'"
            " AND b ->> 'ok' = 'true' AND jsonb_array_length(b #> '{result,notes}') = 1 AND b #>> '{result,notes_total}' = '1'"
            " AND b::text NOT LIKE '%OX-NOTE-MARKER%' AND b::text NOT LIKE '%NOTE-S2-MARKER%'",
            "jsonb_build_object('bk', gt #> '{result,notes}', 'mb', left((b #> '{result,notes}')::text, 300))")
        + P('C4_counts_bound',
            "gt #>> '{result,message_count}' = '1' AND gt #>> '{result,attachment_count}' = '1'"
            " AND b #>> '{result,message_count}' = '1' AND b #>> '{result,attachment_count}' = '1'",
            "jsonb_build_object('bk', jsonb_build_array(gt #> '{result,message_count}', gt #> '{result,attachment_count}'), "
            "'mb', jsonb_build_array(b #> '{result,message_count}', b #> '{result,attachment_count}'))")
        + "  -- C5: the role on every call (demoted, suspended): refused, not logged against the brokerage, not counted\n"
        + "  SET LOCAL session_replication_role = replica;\n  UPDATE public.organization_members SET role = 'agent' WHERE user_id = pg_temp.f('BK') AND organization_id = pg_temp.f('OT');\n"
        + f"  a := pg_temp.tt('mcp_team_list_submissions', 'K_BK', pg_temp.q('OT') || {LIST7});\n"
          "  b := pg_temp.lastlog('K_BK');\n"
          "  t := pg_temp.org_counted('OT')::text;\n"
          "  UPDATE public.organization_members SET role = 'broker' WHERE user_id = pg_temp.f('BK') AND organization_id = pg_temp.f('OT');\n  SET LOCAL session_replication_role = origin;\n"
          f"  c := pg_temp.tt('mcp_team_list_submissions', 'K_BK', pg_temp.q('OT') || {LIST7});\n"
        + P('C5_role_rechecked', f"{ERR('a', 'not_entitled')} AND b ->> 'outcome' = 'not_entitled' AND b ->> 'org_null' = 'true' AND t = 'false' AND c ->> 'ok' = 'true'",
            "jsonb_build_object('a', a, 'log', b, 'counted', t, 'restored', left(c::text, 120))")
        + "  SET LOCAL session_replication_role = replica;\n  UPDATE public.organization_members SET license_status = 'suspended' WHERE user_id = pg_temp.f('BK') AND organization_id = pg_temp.f('OT');\n"
        + f"  a := pg_temp.tt('mcp_team_report', 'K_BK', pg_temp.q('OT') || ', NULL, NULL');\n"
          "  UPDATE public.organization_members SET license_status = 'active' WHERE user_id = pg_temp.f('BK') AND organization_id = pg_temp.f('OT');\n  SET LOCAL session_replication_role = origin;\n"
        + P('C5_suspended_refused', ERR('a', 'not_entitled'), "a")
        + "  -- C6: the brokerage switch, the plan key\n"
        + "  UPDATE public.org_ai_settings SET team_tools_enabled = false WHERE organization_id = pg_temp.f('OT');\n"
        + f"  a := pg_temp.tt('mcp_team_get_submission', 'K_BK', pg_temp.q('OT') || ', ' || pg_temp.q('S1B'));\n"
          "  UPDATE public.org_ai_settings SET team_tools_enabled = true WHERE organization_id = pg_temp.f('OT');\n"
        + P('C6_switch_off_refused', ERR('a', 'not_entitled'), "a")
        + "  UPDATE public.organization_plans SET feature_overrides = feature_overrides || '{\"ai_team_tools\": {\"enabled\": false}}'::jsonb WHERE organization_id = pg_temp.f('OT');\n"
        + f"  a := pg_temp.tt('mcp_team_list_missing_items', 'K_BK', pg_temp.q('OT') || ', NULL, NULL');\n"
          "  UPDATE public.organization_plans SET feature_overrides = feature_overrides || '{\"ai_team_tools\": {\"enabled\": true}}'::jsonb WHERE organization_id = pg_temp.f('OT');\n"
        + P('C6_plan_off_refused', ERR('a', 'not_entitled'), "a")
        + "  -- C7\n"
        + f"  a := pg_temp.tt('mcp_team_list_submissions', 'K_IT', pg_temp.q('OT') || {LIST7});\n"
          "  b := pg_temp.lastlog('K_IT');\n"
        + P('C7_old_approval_reconnect', f"{ERR('a', 'reconnect_needed')} AND b ->> 'outcome' = 'refused'", "jsonb_build_object('a', a, 'log', b)")
        + f"  a := pg_temp.tt('mcp_team_list_submissions', 'K_BC', pg_temp.q('OT') || {LIST7});\n"
        + P('C7_personal_connection_refused', ERR('a', 'not_connected'), "a")
        + "  a := pg_temp.tt('mcp_list_deals', 'K_BK', 'NULL, NULL, 10, NULL');\n"
        + P('C7_team_connection_personal_refused', ERR('a', 'not_connected'), "a")
        + "  a := pg_temp.tt('mcp_team_access', 'K_BK', '');\n"
          "  b := pg_temp.tt('mcp_team_access', 'K_IT', '');\n"
          "  c := pg_temp.tt('mcp_team_access', 'K_BC', '');\n"
        + P('C7_team_access', "a = '{\"ok\": true, \"team\": true}'::jsonb AND b = '{\"ok\": true, \"team\": false}'::jsonb AND c = '{\"ok\": true, \"team\": false}'::jsonb",
            "jsonb_build_object('bk', a, 'it', b, 'bc', c)")
        + "  -- C9: no API role reaches the internals or the readers; authenticated cannot call a tool; a wrong secret\n"
        + "  a := jsonb_build_object(\n"
          "    'org', pg_temp.call_as(NULL, 'SELECT public._mcp_team_org(NULL::uuid, NULL::uuid)', 'anon'),\n"
          "    'org_auth', pg_temp.call_as(pg_temp.f('BK'), format('SELECT public._mcp_team_org(%L::uuid, %L::uuid)', pg_temp.s('BK'), pg_temp.s('OT')), 'authenticated'),\n"
          "    'reader', pg_temp.call_as(NULL, 'SELECT public._mcp_r_team_submissions(NULL::uuid, ''{}''::jsonb)', 'anon'),\n"
          "    'reader_auth', pg_temp.call_as(pg_temp.f('BK'), format('SELECT public._mcp_r_team_report(%L::uuid, ''{}''::jsonb)', pg_temp.s('OT')), 'authenticated'),\n"
          "    'visible', pg_temp.call_as(NULL, 'SELECT to_jsonb(count(*)) FROM public._mcp_team_visible(NULL::uuid)', 'anon'),\n"
          "    'gate', pg_temp.call_as(NULL, 'SELECT public._mcp_team_gate(NULL, NULL::uuid, NULL::timestamptz)', 'anon'),\n"
          "    'run', pg_temp.call_as(pg_temp.f('BK'), 'SELECT public._mcp_team_run(NULL, NULL::uuid, NULL::text, NULL::jsonb, NULL::timestamptz)', 'authenticated'),\n"
          "    'tool_auth', pg_temp.call_as(pg_temp.f('BK'), format('SELECT public.mcp_team_list_submissions(%L, NULL::bytea, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL)', pg_temp.secret()), 'authenticated'));\n"
          "  PERFORM pg_temp.clear();\n"
          "  b := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.mcp_team_list_submissions(%L, %L::bytea, %L, %s, NULL, NULL, NULL, NULL, NULL, NULL)', 'wrong-secret',\n"
          "         pg_temp.hx(pg_temp.dg('K_BK')), pg_temp.res(), pg_temp.q('OT')), 'anon'));\n"
        + P('C9_direct_calls_refused', "NOT EXISTS (SELECT 1 FROM jsonb_each_text(a) e WHERE e.value NOT LIKE 'ERR 42501%') AND " + ERR('b', 'not_connected'),
            "jsonb_build_object('calls', a, 'wrong_secret', b)")
        + "  -- C10\n"
        + P('C10_read_only', f"pg_temp.snap() = s0 AND current_setting('transaction_read_only') = 'off' AND {reader_catalog} AND l1 ->> 'ok' = 'true' AND rp ->> 'ok' = 'true' AND gt ->> 'ok' = 'true' AND mi ->> 'ok' = 'true'",
            f"jsonb_build_object('same', pg_temp.snap() = s0, 'ro', current_setting('transaction_read_only'), 'catalog', {reader_catalog}, 'l1', left(l1::text, 100), 'rp', left(rp::text, 100))")
        + "  -- C11\n"
        + P('C11_page_50', f"l1 #>> '{{result,page,returned}}' = '50' AND l1 #>> '{{result,page,next_cursor}}' = '50' AND l2 #>> '{{result,page,returned}}' = '{VISIBLE_OT - 50}' AND l2 #> '{{result,page,next_cursor}}' = 'null'::jsonb",
            "jsonb_build_object('p1', l1 #> '{result,page}', 'p2', l2 #> '{result,page}')")
        + "  PERFORM pg_temp.clear();\n"
          "  INSERT INTO public.mcp_rate_counters (bucket, window_start, count)\n"
          "  SELECT 'call_org_team:' || pg_temp.s('OT'), w, 60 FROM unnest(ARRAY[public._mcp_window(interval '1 minute'), public._mcp_window(interval '1 minute') + interval '1 minute']) w;\n"
          f"  a := pg_temp.tt_raw('mcp_team_list_submissions', 'K_BK', pg_temp.q('OT') || {LIST7});\n"
          "  b := pg_temp.lastlog('K_BK');\n"
        + P('C11_org_rate_limit', f"{ERR('a', 'rate_limited')} AND b ->> 'outcome' = 'rate_limited' AND b ->> 'org_ot' = 'true'", "jsonb_build_object('a', a, 'log', b)")
        + "  a := pg_temp.tt('mcp_team_get_submission', 'K_BK', pg_temp.q('OT') || ', ' || pg_temp.q('SBIG'));\n"
        + P('C11_size_bound', "a ->> 'ok' = 'true' AND octet_length(a::text) <= 90000 AND a #>> '{result,checklists,0,items_omitted}' = 'true' AND a #>> '{result,checklists,0,items_total}' = '250' AND jsonb_array_length(a #> '{result,notes}') = 30 AND a #>> '{result,notes_total}' = '30'",
            "jsonb_build_object('bytes', octet_length(a::text), 'head', left(a::text, 300))")
        + P('C11_log_org_rows', "lg ->> 'tool' = 'list_team_submissions' AND lg ->> 'outcome' = 'ok' AND lg ->> 'org_ot' = 'true' AND lg ->> 'rows_returned' = '50'", "lg")
        + "  -- C13: parity with the Reports row function, as the same broker\n"
        + "  a := pg_temp.rows_multi('BK', 'OT', NULL);\n"
        + P('C13_parity_list', "(SELECT jsonb_agg(x -> 'submission_id') FROM jsonb_array_elements(l1 #> '{result,submissions}') x) = a -> 'ids' AND l1 #> '{result,total}' = a -> 'total'",
            "jsonb_build_object('rows_multi', a -> 'total', 'tool', l1 #> '{result,total}')")
        + "  -- rows_multi reads 'submitted' as submitted + resubmitted; its filter for the one status is 'new'\n"
          "  b := (SELECT jsonb_object_agg(st, n) FROM (SELECT st, (pg_temp.rows_multi('BK', 'OT', CASE st WHEN 'submitted' THEN 'new' ELSE st END) ->> 'total')::int AS n\n"
          "         FROM unnest(ARRAY['submitted', 'resubmitted', 'under_review', 'needs_changes', 'approved', 'rejected']) st) x WHERE n > 0);\n"
        + P('C13_parity_report', "rp #> '{result,by_status}' = b AND rp #> '{result,total}' = a -> 'total'",
            "jsonb_build_object('report', rp #> '{result,by_status}', 'rows_multi', b, 'total', a -> 'total')")
        + "  -- a second run refuses\n"
        + "  t := pg_temp.run({{MIG}});\n"
        + P('T_rerun_refuses', "t LIKE 'ERR P0001 MIGRATION 20261220160000 REFUSED%'", "t")
        + "  -- the rollback while call-log rows name team tools: the wider list and the column stay (undone right after)\n"
        + "  BEGIN\n"
          "    t := pg_temp.run({{RB}});\n"
          "    b := jsonb_build_object('t', t,\n"
          "      'enter', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public._mcp_enter(bytea,text,text)')),\n"
          "      'gone', pg_catalog.to_regprocedure('public.mcp_team_access(text,bytea,text)') IS NULL AND pg_catalog.to_regprocedure('public._mcp_team_org(uuid,uuid)') IS NULL,\n"
          "      'col', EXISTS (SELECT 1 FROM pg_catalog.pg_attribute x WHERE x.attrelid = 'public.mcp_call_log'::regclass AND x.attname = 'organization_id' AND NOT x.attisdropped),\n"
          "      'wide', (SELECT pg_catalog.pg_get_constraintdef(k.oid) FROM pg_catalog.pg_constraint k WHERE k.conrelid = 'public.mcp_call_log'::regclass AND k.conname = 'mcp_call_log_tool_check') LIKE '%list_team_submissions%');\n"
          "    RAISE EXCEPTION 'undo-rb';\n"
          "  EXCEPTION WHEN OTHERS THEN\n"
          "    IF SQLERRM <> 'undo-rb' THEN b := jsonb_build_object('err', SQLERRM); END IF;\n"
          "  END;\n"
        + P('T_rollback_keeps_log', f"b ->> 't' = 'ok' AND b ->> 'enter' = '{g.ENTER_PRE_PIN}' AND b ->> 'gone' = 'true' AND b ->> 'col' = 'true' AND b ->> 'wide' = 'true'", "b")
        + "  -- a changed body: the rollback refuses; then the committed body back\n"
        + "  t := pg_temp.run({{CHANGED}});\n"
          "  c := to_jsonb(pg_temp.run({{RB}}));\n"
          "  t := t || '/' || pg_temp.run({{ACCESS}});\n"
        + P('T_rollback_refuses_changed', "t = 'ok/ok' AND c #>> '{}' LIKE 'ERR P0001 ROLLBACK 20261220160000 REFUSED%mcp_team_access%'", "jsonb_build_object('t', t, 'rb', c)")
        + "  -- no call-log row names a team tool any more: the narrower list back, the column dropped\n"
        + "  DELETE FROM public.mcp_call_log WHERE connection_id IN (SELECT v FROM pg_temp.t_fx);\n"
          "  t := pg_temp.run({{RB}});\n"
          "  b := jsonb_build_object('t', t,\n"
          "      'enter', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public._mcp_enter(bytea,text,text)')),\n"
          "      'col', EXISTS (SELECT 1 FROM pg_catalog.pg_attribute x WHERE x.attrelid = 'public.mcp_call_log'::regclass AND x.attname = 'organization_id' AND NOT x.attisdropped),\n"
          "      'chk', (SELECT pg_catalog.pg_get_constraintdef(k.oid) FROM pg_catalog.pg_constraint k WHERE k.conrelid = 'public.mcp_call_log'::regclass AND k.conname = 'mcp_call_log_tool_check'));\n"
        + P('T_rollback_full', f"b ->> 't' = 'ok' AND b ->> 'enter' = '{g.ENTER_PRE_PIN}' AND b ->> 'col' = 'false' AND b ->> 'chk' = '{before}'", "b")
        + "  RETURN res;\n")


def check_names(g):
    return re.findall(r"jsonb_build_object\('([A-Z][A-Za-z0-9_]+)', pg_temp\.pass", check_body(g))


statements = H1.statements
arr = H1.arr


def mutations(g):
    """name -> (extra statements on top of the committed migration, or a rollback text; checks that must go red)"""
    E = g.edit
    # a reader is replaced as its owner, with CREATE on public for the replace only (the committed migration revoked it)
    RD = lambda fn, old, new, name: {fn: READER_WRAP[0] + E(g.READERS[fn], old, new, name) + READER_WRAP[1]}
    S = lambda fn, old, new, name: {fn: E(g.NEW_STMT[fn], old, new, name)}
    ls = g.TOOL_DEFS['list_team_submissions'][0]
    out = {
        # C2: the likely wrong build, a reader that joins the agent's cloud_deals by organization_id
        'M_cloud_join': (RD('_mcp_r_team_submissions', "               'closed_at', r.closed_at) AS j\n",
                            "               'closed_at', r.closed_at,\n"
                            "               'cloud_status', (SELECT d.status FROM public.cloud_deals d WHERE d.organization_id = p_org LIMIT 1)) AS j\n",
                            'M_cloud_join'), ['C2_cloud_never_shown']),
        'M_uploading_visible': (S('_mcp_team_visible', "     AND s.status <> 'uploading'                                                                   /*VIS:not_uploading*/",
                                  "     AND true                                                                   /*VIS:not_uploading*/", 'M_uploading_visible'),
                                ['C3_uploading_hidden', 'C13_parity_report']),
        'M_older_versions': (S('_mcp_team_visible', "WHERE c.parent_submission_id = s.id AND", "WHERE false AND c.parent_submission_id = s.id AND", 'M_older_versions'),
                             ['C3_latest_version_only', 'C13_parity_report']),
        'M_get_unbound': ({'_mcp_r_team_submission': READER_WRAP[0] + E(E(g.READERS['_mcp_r_team_submission'],
                              "NOT EXISTS (SELECT 1 FROM public._mcp_team_visible(p_org) v WHERE v.submission_id = v_id)",
                              "NOT EXISTS (SELECT 1 FROM public.transaction_submissions x WHERE x.id = v_id)", 'M_get_unbound a'),
                              "   WHERE s.id = v_id AND s.id IN (SELECT v.submission_id FROM public._mcp_team_visible(p_org) v);",
                              "   WHERE s.id = v_id;", 'M_get_unbound b') + READER_WRAP[1]},
                          ['C1_other_org_submission_not_found', 'C3_uploading_hidden', 'C3_latest_version_only']),
        'M_agent_ticks': (RD('_mcp_r_team_submission', "'broker_checked', i.reviewer_checked,", "'broker_checked', i.is_checked,", 'M_agent_ticks'),
                          ['C4_broker_ticks_only']),
        'M_missing_agent_ticks': (RD('_mcp_r_team_missing', "AND i.is_required AND NOT i.reviewer_checked) x", "AND i.is_required AND NOT i.is_checked) x", 'M_missing_agent_ticks'),
                                  ['C4_broker_ticks_only']),
        # C5: the likely wrong build, the role checked at consent only (the connection is trusted afterwards)
        'M_role_consent_only': (S('_mcp_team_gate', "    v_o := public._mcp_team_org(g.user_id, p_org);",
                                  "    v_o := jsonb_build_object('organization_id', p_org, 'brokerages', '[]'::jsonb);", 'M_role_consent_only'),
                                ['C5_role_rechecked', 'C1_default_single_org']),
        'M_org_check_dropped': (S('_mcp_team_org', "  p AS (SELECT q.org FROM q WHERE q.org = p_org)", "  p AS (SELECT q.org FROM q WHERE true)", 'M_org_check_dropped'),
                                ['C1_explicit_other_org_refused']),
        'M_team_no_switch': (S('_mcp_team_org', "       AND s.team_tools_enabled ", "       AND true ", 'M_team_no_switch'), ['C6_switch_off_refused']),
        'M_team_no_plan': (S('_mcp_team_org', "       AND coalesce(public._org_feature_allowed(m.organization_id, 'ai_team_tools'), false) ",
                             "       AND true ", 'M_team_no_plan'), ['C6_plan_off_refused']),
        'M_no_version_gate': (S(ls, "  IF public._mcp_conn_team(g.connection_id) IS NOT TRUE THEN", "  IF false THEN", 'M_no_version_gate'),
                              ['C7_old_approval_reconnect']),
        'M_enter_any_scope': ({'_mcp_enter': E(g.ENTER_NEW, "THEN c.scope = 'mcp:team' ", "THEN c.scope IN ('mcp:read', 'mcp:todos', 'mcp:team') ", 'M_enter_any_scope')},
                              ['C7_personal_connection_refused']),
        'M_enter_team_personal': ({'_mcp_enter': E(g.ENTER_NEW, "ELSE (c.scope IN ('mcp:read', 'mcp:todos') OR p_tool = 'get_status') END;", "ELSE true END;", 'M_enter_team_personal')},
                                  ['C7_team_connection_personal_refused']),
        'M_reader_grant_anon': (RD('_mcp_r_team_submissions', "GRANT EXECUTE ON FUNCTION public._mcp_r_team_submissions(uuid, jsonb) TO postgres;\n",
                                   "GRANT EXECUTE ON FUNCTION public._mcp_r_team_submissions(uuid, jsonb) TO postgres, anon;\n", 'M_reader_grant_anon'),
                                ['C9_direct_calls_refused']),
        'M_tool_grant_authenticated': (S(ls, f"GRANT EXECUTE ON FUNCTION {g.tool_sig('list_team_submissions', True)} TO anon;",
                                         f"GRANT EXECUTE ON FUNCTION {g.tool_sig('list_team_submissions', True)} TO anon, authenticated;", 'M_tool_grant_authenticated'),
                                       ['C9_direct_calls_refused']),
        'M_no_secret': (S(ls, "  IF public._mcp_secret_ok(p_secret) IS NOT TRUE THEN", "  IF false THEN", 'M_no_secret'), ['C9_direct_calls_refused']),
        'M_reader_volatile': (RD('_mcp_r_team_report', "RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER", "RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER", 'M_reader_volatile'),
                              ['C10_read_only']),
        'M_no_page_bound': (RD('_mcp_r_team_submissions', "coalesce(p_args ->> 'sort', 'newest'), 50, v_off)", "coalesce(p_args ->> 'sort', 'newest'), 200, v_off)", 'M_no_page_bound'),
                            ['C11_page_50', 'C13_parity_list']),
        'M_no_org_bump': (S('_mcp_team_gate', "  v_b := public._mcp_bump('call_org_team:' || v_org::text, interval '1 minute', 60);", "  v_b := 'ok';", 'M_no_org_bump'),
                          ['C11_org_rate_limit']),
        'M_no_byte_bound': (RD('_mcp_r_team_submission', "    EXIT WHEN octet_length(v_out::text) <= 80000;", "    EXIT;", 'M_no_byte_bound'), ['C11_size_bound']),
        'M_no_log_org': (S('_mcp_team_gate', "  UPDATE public.mcp_call_log SET organization_id = v_org WHERE id = g.call_id;", "  PERFORM 1;", 'M_no_log_org'),
                         ['C11_log_org_rows', 'C11_org_rate_limit']),
        'M_report_own_set': (RD('_mcp_r_team_report', "       WHERE t.id IN (SELECT v.submission_id FROM public._mcp_team_visible(p_org) v)               /*VIS:set*/",
                                "       WHERE t.organization_id = p_org               /*VIS:set*/", 'M_report_own_set'),
                             ['C13_parity_report']),
        # notes and counts not bound to the submission read
        'M_notes_unbound': (RD('_mcp_r_team_submission', "                WHERE k.submission_id = s.id\n", "                WHERE k.submission_id IS NOT NULL\n", 'M_notes_unbound'),
                            ['C4_notes_bound']),
        'M_counts_unbound': (RD('_mcp_r_team_submission', "FROM public.submission_messages m WHERE m.submission_id = s.id)",
                                "FROM public.submission_messages m WHERE m.submission_id IS NOT NULL)", 'M_counts_unbound'),
                             ['C4_counts_bound', 'C4_counts_not_content']),
        'M_rb_no_refusal': ('rollback', ['T_rollback_refuses_changed']),
        'M_rb_drop_log_always': ('rollback', ['T_rollback_keeps_log']),
    }
    RB_EDITS = {
        'M_rb_no_refusal': ("      bad := bad || (r.fn || ' is ' || coalesce(v, 'missing') || ', expected ' || r.want);              /*RB:bodies*/\n",
                            "      NULL;              /*RB:bodies*/\n"),
        'M_rb_drop_log_always': ("  IF EXISTS (SELECT 1 FROM public.mcp_call_log l WHERE l.tool IN", "  IF false AND EXISTS (SELECT 1 FROM public.mcp_call_log l WHERE l.tool IN"),
    }
    res = {}
    for name, (variant, red) in out.items():
        if variant == 'rollback':
            res[name] = ('', E(g.ROLLBACK, *RB_EDITS[name], name), red)
        else:
            for fn, s in variant.items():
                base = g.ENTER_NEW if fn == '_mcp_enter' else g.NEW_STMT[fn]
                assert base not in s or s != base, (name, 'the mutated statement equals the committed one')
            res[name] = (''.join(variant.values()), g.ROLLBACK, red)
    return res


READER_WRAP = ('GRANT CREATE ON SCHEMA public TO mcp_reader;\nSET ROLE mcp_reader;\n', 'RESET ROLE;\nREVOKE CREATE ON SCHEMA public FROM mcp_reader;\n')
MIG_REF = "(SELECT v FROM pg_temp.t_sql WHERE k = 'mig')"


def changed_access(g):
    return g.edit(g.ACCESS, "  v_conn uuid;\nBEGIN\n", "  v_conn uuid;\nBEGIN\n  -- changed by the harness\n", 'changed access')


def unit_fn(g, fname, rbkey, extra=''):
    m = MIG_REF + (' || ' + arr(statements(extra), '$m$') if extra else '')
    r = f"(SELECT v FROM pg_temp.t_sql WHERE k = '{rbkey}')"
    body = (check_body(g).replace('{{MIG}}', m).replace('{{RB}}', r)
            .replace('{{CHANGED}}', "(SELECT v FROM pg_temp.t_sql WHERE k = 'changed')")
            .replace('{{ACCESS}}', "(SELECT v FROM pg_temp.t_sql WHERE k = 'access')"))
    return (f"CREATE FUNCTION pg_temp.{fname}() RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
            "DECLARE res jsonb := '{}'; a jsonb; b jsonb; c jsonb; d jsonb; l1 jsonb; l2 jsonb; gt jsonb; mi jsonb; rp jsonb; br jsonb; df jsonb;\n"
            "  lg jsonb; al text; s0 text; applied text; t text;\n"
            "BEGIN\n" + body + "END $h$;\n")


def sql_store(g, rbs):
    rows = ([f"('mig', {arr(statements(g.MIGRATION), '$m$')})", f"('changed', {arr(statements(changed_access(g)), '$m$')})",
             f"('access', {arr(statements(g.ACCESS), '$m$')})"]
            + [f"('{k}', {arr(statements(v), '$r$')})" for k, v in rbs.items()])
    return ("CREATE TEMP TABLE t_sql (k text PRIMARY KEY, v text[]) ON COMMIT DROP;\n"
            "INSERT INTO pg_temp.t_sql (k, v) VALUES\n" + ',\n'.join(rows) + ";\n")


def units_block(g, names, tag):
    return H1.units_block(g, names, tag)


def calls(g):
    muts = mutations(g)
    names = list(muts)
    groups = [names[i:i + CALL_SIZE] for i in range(0, len(names), CALL_SIZE)]
    out = {}
    for n, grp in enumerate(groups, 1):
        units = ['clean'] + grp
        rbs = {'rb': g.ROLLBACK}
        fns = unit_fn(g, 'u_clean', 'rb')
        for u in grp:
            extra, rb, _ = muts[u]
            key = 'rb' if rb == g.ROLLBACK else 'rb:' + u
            rbs[key] = rb
            fns += unit_fn(g, 'u_' + u.lower(), key, extra)
        out[f'{g.REL}/harness-4276t2-controls-{n}.sql'] = (
            HEAD + f"-- T2 controls call {n} of {len(groups)}: fixtures, then per unit migration {g.V} (md5 {g.MIG_MD5}) as committed and\n"
            f"-- the unit's one named mutation on top, and its rollback. Units: {', '.join(units)}.\n"
            f"-- Needs: 20261220150000 applied (committed), 20261220160000 not applied.\n"
            + HELPERS + sql_store(g, rbs) + FIXTURES + fns + units_block(g, units, str(n)))
    return out


def files(g):
    return calls(g)


TABLE = H1.TABLE
harness_own = H1.harness_own


def static_problems(files_, g):
    bad = []
    hs = {p: t for p, t in files_.items() if '/harness-4276t2-' in p}
    names = check_names(g)
    muts = mutations(g)
    for p, t in hs.items():
        own = harness_own(t)
        for m in re.finditer(r'\b(UPDATE|DELETE FROM)\s+' + TABLE + r'([^;]*);', own):
            w = re.search(r'\bWHERE\b(.*)$', m.group(3), re.S)
            cond = w.group(1) if w else ''
            if not (re.fullmatch(r'\s*id\s*', cond) or 'pg_temp.' in cond):
                bad.append(f'{p}: not keyed to the settings row or to rows of this call: {m.group(0)[:120]!r}')
        if 'COMMIT' in re.sub(r'ON COMMIT DROP|COMMITTED', '', own):
            bad.append(f'{p}: COMMIT in the harness')
        if not own.rstrip().endswith('$;') or "RAISE EXCEPTION 'CONTROLS-ANSWER" not in own:
            bad.append(f'{p}: does not end in the answer RAISE')
        if t.count(f"('mig', {arr(statements(g.MIGRATION), '$m$')})") != 1:
            bad.append(f'{p}: the stored migration is not the committed one')
        if t.count('applied := pg_temp.run(' + MIG_REF) != t.count('CREATE FUNCTION pg_temp.u_'):
            bad.append(f'{p}: a unit does not apply the committed migration first')
    for u, (extra, _, _) in muts.items():
        if 'FUNCTION public._mcp_r_team_' in extra and not (extra.startswith(READER_WRAP[0]) and extra.endswith(READER_WRAP[1])):
            bad.append(f'{u}: a reader mutation is not replaced as mcp_reader with CREATE on public for the replace only')
    for u, (_, _, red) in muts.items():
        for c in red:
            if c not in names:
                bad.append(f'{u}: names a check that does not exist: {c}')
    if len(set(names)) != len(names):
        bad.append('duplicate check names')
    return bad


def footprint(g):
    fs = files(g)
    own = harness_own('\n'.join(fs.values()))
    ins = sorted({m.group(1) for m in re.finditer(r'\bINSERT\s+INTO\s+' + TABLE, own)})
    upd = sorted({m.group(1) for m in re.finditer(r'(?<!DO )\bUPDATE\s+' + TABLE, own)})
    dele = sorted({m.group(1) for m in re.finditer(r'\bDELETE\s+FROM\s+' + TABLE, own)})
    fns = sorted(set(re.findall(r"public\.(mcp_[a-z_]+|assign_member_addon|set_my_cloud_autosave|broker_report_submissions_rows_multi|can_review_submission|org_report_scope)\(", own))
                 | set(re.findall(r"pg_temp\.tt(?:_raw)?\('(mcp_[a-z_]+)'", own)) | {'mcp_authorize_begin', 'mcp_authorize_view', 'mcp_authorize_approve', 'mcp_exchange_code'})
    return '\n'.join([
        f'calls: {len(fs)} ({", ".join(sorted(p.rsplit("/", 1)[1] for p in fs))}); each ends in RAISE (rolled back)',
        'harness writes directly (INSERT): ' + ', '.join(ins),
        'harness writes directly (UPDATE): ' + ', '.join(upd),
        'harness writes directly (DELETE): ' + ', '.join(dele),
        'product functions called (they write through themselves): ' + ', '.join(fns),
        'the migration under test (per unit, rolled back): ' + str(len(g.NEW_STMT)) + ' new functions, _mcp_enter replaced; '
        'ALTER TABLE public.mcp_call_log (tool CHECK swap, ADD COLUMN organization_id); GRANT/REVOKE CREATE ON SCHEMA public to mcp_reader',
        'the rollback under test: DROP of the new functions, _mcp_enter put back, ALTER TABLE public.mcp_call_log (CHECK, DROP COLUMN), '
        'supabase_migrations.schema_migrations (0 rows)',
        'locks held until each call rolls back: ACCESS EXCLUSIVE on public.mcp_call_log (migration and rollback); row locks on the '
        'fixture rows; statement_timeout 120 s, lock_timeout 3 s',
    ])


def judge(answer, g):
    return _judge(answer, g, check_names(g), mutations(g))


def _judge(answer, g, names, muts):
    bad = []
    found = re.findall(r'CONTROLS-ANSWER (\{.*?\})\s*(?:$|\n)', answer, re.S) or re.findall(r'CONTROLS-ANSWER (\{.*\})', answer, re.S)
    if not found:
        return ['no CONTROLS-ANSWER in the answer']
    seen = {}
    for blob in found:
        try:
            a = json.loads(blob)
        except ValueError as e:
            bad.append(f'unreadable answer: {e}')
            continue
        if a.get('meta', {}).get('migration_md5') != g.MIG_MD5:
            bad.append(f"migration md5 {a.get('meta', {}).get('migration_md5')} is not {g.MIG_MD5}")
        for u, v in a.get('units', {}).items():
            if u == 'clean' and 'clean' in seen and seen['clean'] != v:
                bad.append('clean differs between calls')
            seen[u] = v
    for u in ['clean'] + list(muts):
        got = seen.get(u)
        if not isinstance(got, dict):
            bad.append(f'{u}: {str(got)[:200]}')
            continue
        if u == 'clean':
            bad += [f'clean: {c} missing' for c in names if c not in got]
            bad += [f'clean: {c} {got[c][:200]}' for c in names if c in got and got[c] != 'PASS']
        else:
            for c in muts[u][2]:
                if got.get(c) == 'PASS':
                    bad.append(f'{u}: {c} stayed green (not a control)')
                elif c not in got:
                    bad.append(f'{u}: {c} missing')
    return bad


def selftest(g):
    names = check_names(g)
    muts = mutations(g)
    good = {'clean': {c: 'PASS' for c in names}}
    for u, (_, _, red) in muts.items():
        good[u] = {c: ('FAIL: x' if c in red else 'PASS') for c in names}
    wrap = lambda units, m=g.MIG_MD5: 'ERROR: P0001: CONTROLS-ANSWER ' + json.dumps({'meta': {'migration_md5': m}, 'units': units})
    first = next(iter(muts))
    cases = [('a good answer', wrap(good), False),
             ('another migration md5', wrap(good, '0' * 32), True),
             ('a clean check red', wrap({**good, 'clean': {**good['clean'], 'C2_cloud_never_shown': 'FAIL: ok'}}), True),
             ('a mutation that stays green', wrap({**good, first: {c: 'PASS' for c in names}}), True),
             ('a unit errored', wrap({**good, first: 'ERROR 42601 x'}), True),
             ('a check missing', wrap({**good, 'clean': {k: v for k, v in good['clean'].items() if k != 'T_rollback_full'}}), True),
             ('no answer', 'kt-sql: HTTP 200', True)]
    wrong = 0
    for what, text, expect_bad in cases:
        got = bool(judge(text, g))
        ok = got == expect_bad
        wrong += 0 if ok else 1
        print(('ok  ' if ok else 'BAD ') + what + (' (problems found)' if got else ' (clean)'))
    # every named check of every mutant, one at a time: the answer where ONLY that check stays green
    # must be called bad (SR 4276 PR 3788 S1: a judge that read only the first named check passed the selftest)
    one = [(u, c) for u, m in muts.items() for c in m[2]]
    missed = [f'{u}: only {c} stays green' for u, c in one
              if not judge(wrap({**good, u: {**good[u], c: 'PASS'}}), g)]
    wrong += len(missed)
    print(f'ok  each named check alone staying green is caught ({len(one)} plants)' if not missed else 'BAD ' + '; '.join(missed))
    for u, (extra, rb, red) in muts.items():
        changed = (extra != '') + (rb != g.ROLLBACK)
        if changed != 1 or not red:
            wrong += 1
            print(f'BAD {u}: {changed} parts changed')
            continue
        if rb != g.ROLLBACK:
            base = g.ROLLBACK.split('\n')
        else:  # the committed statements of the functions the mutation replaces
            fns = re.findall(r'CREATE OR REPLACE FUNCTION public\.(\w+)\(', extra)
            base = ''.join(g.ENTER_NEW if f == '_mcp_enter' else g.NEW_STMT[f] for f in fns).split('\n')
        diff = [l for l in (rb if rb != g.ROLLBACK else extra).split('\n')
                if l.strip() and l not in base and l + '\n' not in READER_WRAP[0] + READER_WRAP[1]]
        if not diff:
            wrong += 1
            print(f'BAD {u}: no line differs from the committed text')
        else:
            print(f'MUTATION APPLIED {u}: {diff[0].strip()[:110]}')
    # every static rule fires on its own planted text (gen_t2 static_problems)
    wrong += g_static_selftest(g)
    print(f'checks per unit: {len(names)}; mutation units: {len(muts)}')
    print('selftest: ' + ('OK' if not wrong else f'{wrong} misjudged'))
    return 1 if wrong else 0


def g_static_selftest(g):
    """the offline controls: each mutation of the generated migration below must turn the static rules red"""
    files = dict(g.FILES)
    files.update(files_cache(g))
    base = g.static_problems(files)
    wrong = 0
    if base:
        print('BAD static rules red on the committed files: ' + '; '.join(base[:3]))
        return 1
    for name, (old, new) in static_mutations(g).items():
        mig = files[g.MIG]
        if mig.count(old) != 1:
            print(f'BAD {name}: the planted text matches {mig.count(old)} times')
            wrong += 1
            continue
        f2 = dict(files)
        f2[g.MIG] = mig.replace(old, new)
        probs = g.static_problems(f2)
        print(('STATIC RED ' if probs else 'BAD STATIC GREEN ') + f'{name}: ' + (probs[0][:110] if probs else 'no rule fired'))
        wrong += 0 if probs else 1
    probs = g.tripwire_problems(files[g.MIG], {'broker-portal/lib/mcp/tools/teamPlanted.ts': "rpc('cloud_list_deals')"})
    print(('STATIC RED ' if probs else 'BAD STATIC GREEN ') + 'portal team tool naming cloud_: ' + (probs[0][:110] if probs else 'no rule fired'))
    wrong += 0 if probs else 1
    return wrong


_CACHE = {}


def files_cache(g):
    if 'f' not in _CACHE:
        _CACHE['f'] = files(g)
    return _CACHE['f']


def static_mutations(g):
    """the five required offline controls (and two more), as exact edits of the generated migration"""
    return {
        'reader joins cloud_deals': ("               'closed_at', r.closed_at) AS j\n",
                                     "               'closed_at', r.closed_at,\n               'cloud', (SELECT d.status FROM public.cloud_deals d WHERE d.organization_id = p_org LIMIT 1)) AS j\n"),
        "'uploading' filter removed": ("     AND s.status <> 'uploading'                                                                   /*VIS:not_uploading*/\n", ""),
        'is_checked added': ("                 'broker_checked', i.reviewer_checked,                                             /*TICK:broker*/\n",
                             "                 'broker_checked', i.reviewer_checked,                                             /*TICK:broker*/\n"
                             "                 'agent_checked', i.is_checked,\n"),
        'role check moved to consent only': (g.GATE_ORG_LINE, "    v_o := jsonb_build_object('organization_id', p_org, 'brokerages', '[]'::jsonb);"),
        'org check dropped': ("  p AS (SELECT q.org FROM q WHERE q.org = p_org)", "  p AS (SELECT q.org FROM q WHERE true)"),
        'role conjunct OR-leak': ("       AND m.role IN ('broker', 'admin', 'it_admin')                                               /*TEAMORG:role*/\n",
                                  "       AND m.role IN ('broker', 'admin', 'it_admin') OR m.role = 'agent'                           /*TEAMORG:role*/\n"),
        'reader column that does not exist': ("'broker_checked_at', i.reviewer_checked_at)", "'broker_checked_at', i.reviewer_ticked_at)"),
        # SR review 5098632f: MA, MB, MC, MD
        'MA gate falls back to the asked brokerage': ("  v_org := (v_o ->> 'organization_id')::uuid;\n  IF v_org IS NULL THEN\n",
                                                      "  v_org := coalesce((v_o ->> 'organization_id')::uuid, p_org);\n  IF v_org IS NULL THEN\n"),
        'MB notes not bound to the submission': ("                WHERE k.submission_id = s.id\n                ORDER BY k.created_at DESC, k.id\n",
                                                 "                WHERE k.submission_id IS NOT NULL\n                ORDER BY k.created_at DESC, k.id\n"),
        'MC message count not bound': ("FROM public.submission_messages m WHERE m.submission_id = s.id),",
                                       "FROM public.submission_messages m WHERE m.submission_id IS NOT NULL),"),
        'MD team version gate lowered by one': ("AND c.notice_version >= public._mcp_team_min_notice())     ",
                                                "AND c.notice_version >= public._mcp_team_min_notice() - 1)     "),
    }
