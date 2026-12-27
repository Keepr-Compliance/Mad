"""BACKLOG-4306: the rolled-back calls for the hosted test database, and the mutations. Imported by gen.py.

One call = one transaction ending in RAISE EXCEPTION 'CONTROLS-ANSWER <json>'. Every unit runs the same body in a subtransaction that undoes itself: the
migration as committed, or with one mutated statement on top. Brokerages, people and connections are invented inside the call. A member is removed, deactivated
and reactivated with the statement the product sends, under the role it is sent with; the triggers do the rest. The helpers that connect an app and call a
tool are the ones of the 4305 kit, with this item's number in their names."""
import re

import mig4306 as M
from mig4306 import CONN, DUE, EV, FN, H, LEDGER, MEM, O, R, REL, S, TD, TR, V, W, edit, lit, md5
import harness as H5

H1, P1 = H5.H1, H5.P1
EVERY = '*/5 * * * *'      # every five minutes, written out: taken from the migration it would follow any change of it
MARK, NO_NEW_UNIT_S, STOP_MS, SITTING = 'CONTROLS-ANSWER', 20, 18000, 19
HEAD = H5.HEAD.replace('backlog-4305', 'backlog-4306').replace('4305', '4306')
arr = H5.arr
_h = lambda name: H5._text_of(H5.HELPERS, name, 'h').replace('4305', '4306')
# a cancelled statement is an answer here too: WHEN OTHERS does not catch it
CALL_AS = edit(_h('call_as'), 'EXCEPTION WHEN OTHERS THEN', 'EXCEPTION WHEN query_canceled OR OTHERS THEN')
CLONE = edit(edit(_h('clone'), 'st text, other boolean)', 'st text, other boolean, at timestamptz)'), "'status', st, ", "'status', st, 'consented_at', at, ")
HELPERS = ("CREATE TEMP TABLE t_fx (k text PRIMARY KEY, v uuid) ON COMMIT DROP;\nCREATE TEMP TABLE t_tx (k text PRIMARY KEY, v text) ON COMMIT DROP;\nCREATE TEMP SEQUENCE q_tries;\n"
           + ''.join(CALL_AS if n == 'call_as' else _h(n) for n in ('f', 's', 'put', 'tx', 'put_tx', 'j', 'pass', 'claims', 'api_claims', 'call_as', 'as_user', 'run', 'fx_check', 'ms', 'secret', 'res', 'redir', 'client', 'hx', 'dg', 'ver', 'bind',
                                     'code', 'ip', 'rg', 'c_begin', 'c_view', 'c_approve', 'c_exchange', 'chain', 'tool', 'c_refresh', 'addr'))
           + '-- a copy of connection src_k for person u, approved at the given time; an active copy also gets tokens, a pending one a code\n' + CLONE
           + ''.join(_h(n) for n in ('conns', 'outside', 'events', 'event_row', 'logged', 'run_undo', 'differs', 'told')) + r"""
-- what a removal, a deactivation and a reactivation send. Each refuses a person this call did not invent, and names one membership row
CREATE FUNCTION pg_temp.member_of(u text, o text) RETURNS uuid LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r uuid;
BEGIN
  SELECT m.id INTO r FROM public.organization_members m JOIN public.organizations g ON g.id = m.organization_id
   WHERE m.user_id = pg_temp.f(u) AND m.organization_id = pg_temp.f(o) AND g.slug LIKE 'fx4306-%' AND g.slug LIKE '%-' || left(pg_temp.s('RUN'), 12);
  RETURN r;
END $h$;
-- the portal's Remove: the admin's own DELETE under row security (removeUser.ts)
CREATE FUNCTION pg_temp.remove(by_u text, u text, o text) RETURNS text LANGUAGE sql VOLATILE AS $h$
  SELECT pg_temp.call_as(pg_temp.f(by_u), format('WITH d AS (DELETE FROM public.organization_members m WHERE m.id = %L RETURNING 1) SELECT to_jsonb(count(*)) FROM d', pg_temp.member_of(u, o)), 'authenticated')
$h$;
-- a write of the status as the service role. by_u: the portal's x-keepr-actor header; NULL: a directory, which stamps scim_synced_at instead
CREATE FUNCTION pg_temp.set_status(by_u text, u text, o text, st text) RETURNS text LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r text;
BEGIN
  PERFORM set_config('request.headers', CASE WHEN by_u IS NULL THEN '' ELSE json_build_object('x-keepr-actor', pg_temp.s(by_u))::text END, true);
  r := pg_temp.call_as(NULL, format('WITH d AS (UPDATE public.organization_members m SET license_status = %L%s WHERE m.id = %L RETURNING m.license_status) SELECT to_jsonb(min(d.license_status::text)) FROM d', st,
                                    CASE WHEN by_u IS NULL THEN ', scim_synced_at = clock_timestamp()' ELSE '' END, pg_temp.member_of(u, o)), 'service_role');
  PERFORM set_config('request.headers', '', true);
  RETURN r;
END $h$;
CREATE FUNCTION pg_temp.status(u text, o text) RETURNS text LANGUAGE sql VOLATILE AS $h$
  SELECT coalesce((SELECT coalesce(m.license_status::text, 'none') FROM public.organization_members m WHERE m.id = pg_temp.member_of(u, o)), 'gone')
$h$;
-- plpgsql from here: these name tables the migration creates later in the call
-- the due rows of this call's people: 'person brokerage by who tries error'
CREATE FUNCTION pg_temp.due() RETURNS text LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r text;
BEGIN
  SELECT coalesce(string_agg(t.k || ' ' || coalesce((SELECT z.k FROM pg_temp.t_fx z WHERE z.v = d.organization_id), '?') || ' by ' || coalesce((SELECT z.k FROM pg_temp.t_fx z WHERE z.v = d.done_by), '?') || ' ' || d.attempts || ' '
           || coalesce(d.last_error, '-'), ',' ORDER BY t.k COLLATE "C", d.attempts), '') INTO r FROM public.ai_member_disconnects_due d JOIN pg_temp.t_fx t ON t.v = d.user_id;
  RETURN r;
END $h$;
-- who the job would take next, in its order; '?' is somebody this call did not invent
CREATE FUNCTION pg_temp.next() RETURNS text LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r text;
BEGIN
  SELECT coalesce(string_agg(coalesce(t.k, '?'), ',' ORDER BY z.i), '') INTO r
    FROM (SELECT y.user_id, row_number() OVER () AS i FROM public._ai_member_disconnects_next(50) y) z LEFT JOIN pg_temp.t_fx t ON t.v = z.user_id;
  RETURN r;
END $h$;
-- the job, as the database's scheduler runs it. Refuses while it would take anybody this call did not invent
CREATE FUNCTION pg_temp.run_job() RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
BEGIN
  IF pg_temp.next() LIKE '%?%' THEN RAISE EXCEPTION 'REFUSED: the job would take a person who is not of this call'; END IF;
  PERFORM pg_temp.claims(NULL);
  RETURN public._ai_member_disconnects_run();
END $h$;
-- a due row by hand, as the trigger writes one
CREATE FUNCTION pg_temp.put_due(u text, o uuid, cut timestamptz, made timestamptz, tried timestamptz) RETURNS uuid LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r uuid;
BEGIN
  INSERT INTO public.ai_member_disconnects_due (organization_id, user_id, cut_off, created_at, tried_at) VALUES (o, pg_temp.f(u), cut, made, tried) RETURNING id INTO r;
  RETURN r;
END $h$;
-- a row that is busy: the first n inserts of an event end with that state (counted by a sequence, which an undone try does not take back)
CREATE FUNCTION pg_temp.busy() RETURNS trigger LANGUAGE plpgsql AS $h$
BEGIN
  IF pg_temp.tx('slow') IS NOT NULL THEN PERFORM pg_catalog.pg_sleep(pg_temp.tx('slow')::numeric); END IF;
  IF nextval('pg_temp.q_tries') <= pg_temp.tx('busy_n')::int THEN RAISE EXCEPTION USING ERRCODE = pg_temp.tx('busy_code'), MESSAGE = 'planted'; END IF;
  RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END $h$;
CREATE FUNCTION pg_temp.plant_busy(n int, state text, slow text) RETURNS void LANGUAGE plpgsql VOLATILE AS $h$
BEGIN
  PERFORM pg_temp.put_tx('busy_n', n::text), pg_temp.put_tx('busy_code', state), pg_temp.put_tx('slow', slow), setval('pg_temp.q_tries', 1, false);
  DROP TRIGGER IF EXISTS x4306_busy ON public.org_ai_disconnect_events;
  CREATE TRIGGER x4306_busy BEFORE INSERT ON public.org_ai_disconnect_events FOR EACH ROW EXECUTE FUNCTION pg_temp.busy();
END $h$;
CREATE FUNCTION pg_temp.free() RETURNS void LANGUAGE plpgsql VOLATILE AS $h$ BEGIN DROP TRIGGER x4306_busy ON public.org_ai_disconnect_events; END $h$;
CREATE FUNCTION pg_temp.tries() RETURNS bigint LANGUAGE plpgsql VOLATILE AS $h$ BEGIN RETURN nextval('pg_temp.q_tries') - 1; END $h$;
-- the lock limit in force when an event is written
CREATE FUNCTION pg_temp.spy() RETURNS trigger LANGUAGE plpgsql AS $h$
BEGIN PERFORM pg_temp.put_tx('limit', current_setting('lock_timeout')); RETURN NEW; END $h$;
-- events the 4305 claim says have no notice, on the whole database; asked twice, the numbers are compared
CREATE FUNCTION pg_temp.gap() RETURNS text LANGUAGE sql VOLATILE AS $h$
  SELECT pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.org_ai_disconnect_notice_claim(0)', 'service_role')) ->> 'events_without_notices'
$h$;
CREATE FUNCTION pg_temp.live(mig text[], rb text[]) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE fn record; res jsonb := '{}';
BEGIN
  FOR fn IN SELECT p.proname::text AS name, md5(p.prosrc) AS body,
                   pg_catalog.pg_get_userbyid(p.proowner)::text || CASE WHEN p.prosecdef THEN ' definer ' ELSE ' invoker ' END || p.provolatile::text || ' ' || coalesce(array_to_string(p.proconfig, ' '), '-') AS mode,
                   """ + M.M5.GRANTS("coalesce(p.proacl, pg_catalog.acldefault('f', p.proowner))", 'p.proowner') + r""" AS acl
              FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname IN (""" + M.FN_NAMES + r""") LOOP
    res := res || jsonb_build_object('body ' || fn.name, fn.body, 'mode ' || fn.name, fn.mode, 'grants ' || fn.name, fn.acl);
  END LOOP;
  RETURN res || jsonb_build_object(
    'grants of the due table', (SELECT """ + M.M5.GRANTS("coalesce(c.relacl, pg_catalog.acldefault('r', c.relowner))", 'c.relowner') + f""" FROM pg_catalog.pg_class c WHERE c.oid = pg_catalog.to_regclass('{DUE}')),
    'keys of the due table', (SELECT count(*) FROM pg_catalog.pg_index i WHERE i.indrelid = pg_catalog.to_regclass('{DUE}')),
""" + ''.join(f"    'trigger {g}', (SELECT md5({M.trig_def(g)})),\n" for g in M.TRIG) + f"""    'job', (SELECT string_agg(j.schedule || ' ' || j.command, ';' ORDER BY j.command) FROM cron.job j WHERE j.jobname = '{M.JOB}'),
    'migration text', md5(array_to_string(mig, E'\\n')), 'rollback text', md5(array_to_string(rb, E'\\n')));
END $h$;
""")

# ------------------------------------------------------------------------------------------------ people
# brokerage, person, role, licence, deactivated how many days ago. None: an invited agent nobody has claimed. OP, OJ, OS, OE: personal organizations
MEMBERS = [('OT', 'AD', 'admin', 'active', None), ('OT', 'A2', 'admin', 'active', None), ('OT', 'AG', 'agent', 'active', None), ('OT', 'BK', 'broker', 'active', None), ('OT', 'UN', 'agent', 'unassigned', None),
           ('OT', 'PP', 'agent', 'active', None), ('OT', 'SU', 'agent', 'suspended', 2), ('OT', 'SO', 'agent', 'suspended', 2), ('OT', 'SN', 'agent', 'suspended', None), ('OT', 'RE', 'agent', 'suspended', 2),
           ('OT', None, 'agent', 'pending', None), ('OX', 'XA', 'admin', 'active', None), ('OX', 'XG', 'agent', 'active', None), ('OJ', 'JO', 'admin', 'active', None), ('OS', 'PS', 'admin', 'suspended', 2), ('OE', 'RE', 'admin', 'active', None)]
PEOPLE = sorted({m[1] for m in MEMBERS if m[1]}) + ['RM']
ORGS = {'OT': None, 'OX': None, 'OJ': 'JO', 'OS': 'PS', 'OE': 'RE'}
# person: how many days ago the connection was approved. AG besides: a second app, one approved and not exchanged, one request on screen
OLD = {'AD': 0, 'BK': 5, 'UN': 5, 'SU': 5, 'SO': 1, 'SN': 5, 'RE': 1, 'XA': 5, 'XG': 5, 'JO': 5, 'PS': 5}
HOLD = {**{k: 1 for k in OLD}, 'AG': 3, 'PP': 1}
hold = lambda *gone, **other: ','.join(f'{k}:{n}' for k, n in sorted({**HOLD, **other}.items()) if k not in gone)
row = lambda m: '(' + ', '.join('NULL' if x is None else str(x) if isinstance(x, int) else lit(x) for x in m) + ')'
FIXTURES = f"""CREATE FUNCTION pg_temp.fixture() RETURNS void LANGUAGE plpgsql VOLATILE AS $fx$
DECLARE r jsonb; n0 text;
BEGIN
  PERFORM pg_temp.put('RUN', gen_random_uuid());
  PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest({arr(PEOPLE + list(ORGS))}) x;
  n0 := pg_temp.outside();
  -- DIRECT (GoTrue and the billing flows write these): users, organizations, members, plans
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  SELECT pg_temp.f(u), pg_temp.addr(u), 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000', '{{"provider":"email"}}', '{{}}', now(), now() FROM unnest({arr(PEOPLE)}) u;
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  SELECT pg_temp.f(u), pg_temp.addr(u), 'email', pg_temp.s(u), 'Fixture 4306 ' || u FROM unnest({arr(PEOPLE)}) u ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug, max_seats, personal_owner_user_id)
  SELECT pg_temp.f(w.o), 'Fixture 4306 ' || w.o, 'fx4306-' || lower(w.o) || '-' || left(pg_temp.s('RUN'), 12), 100, pg_temp.f(w.p) FROM (VALUES {', '.join(row(x) for x in ORGS.items())}) w(o, p);
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  SELECT pg_temp.f(o), (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1), CASE WHEN o = 'OT' THEN '{{"cloud_autosave_assignable": {{"enabled": true}}}}'::jsonb ELSE '{{}}' END FROM unnest(ARRAY['OT', 'OX']) o;
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status, invited_email, created_at, deactivated_at)
  SELECT gen_random_uuid(), pg_temp.f(m.o), pg_temp.f(m.u), m.rl, m.st, CASE WHEN m.u IS NULL THEN pg_temp.addr('invited') END, now() - interval '10 days', now() - m.ago * interval '1 day'
    FROM (VALUES {', '.join(row(m) for m in MEMBERS)}) m(o, u, rl, st, ago);
  SET LOCAL session_replication_role = origin;
  UPDATE public.mcp_settings SET portal_secret_prev_sha256 = sha256(convert_to(pg_temp.secret(), 'UTF8')), enabled = true, connect_requires_cloud = true WHERE id;
  r := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.mcp_register_client(%L, %L, ''Fixture app'', ARRAY[%L], %L::bytea)', pg_temp.secret(), pg_temp.client(), pg_temp.redir(), pg_temp.hx(pg_temp.ip('client'))), 'anon'));
  PERFORM pg_temp.fx_check('register client', r ->> 'ok' = 'true', r::text);
  -- Keepr Cloud for AG, and AG's connections, through the real functions: K1 connected, K2 approved and not exchanged, K3 a request on screen. K4 a second app
  r := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.assign_member_addon(%L::uuid, %L::uuid, ''cloud_autosave'', true, NULL::timestamptz)', pg_temp.s('OT'), pg_temp.s('AG')), 'service_role'));
  PERFORM pg_temp.fx_check('assign AG', r ->> 'state' = 'assigned', r::text);
  r := pg_temp.as_user('AG', format('SELECT public.set_my_cloud_autosave(%L::uuid, true, %s, NULL::uuid)', pg_temp.s('AG'), (SELECT public._cloud_autosave_current_notice_version())));
  PERFORM pg_temp.fx_check('enable AG', r ->> 'success' = 'true', r::text);
  r := pg_temp.chain('K1', 'AG', 'mcp:read');
  PERFORM pg_temp.fx_check('AG connects', r -> 'exchange_ok' = 'true'::jsonb, r::text);
  PERFORM pg_temp.c_begin('K2', 'mcp:read'), pg_temp.c_view('K2', 'AG');
  r := pg_temp.c_approve('K2', 'AG');
  PERFORM pg_temp.fx_check('AG approves', r ->> 'ok' = 'true', r::text);
  PERFORM pg_temp.put('K2', (SELECT d.connection_id FROM public.mcp_authorization_codes d WHERE d.code_sha256 = sha256(pg_temp.code('K2'))));
  PERFORM pg_temp.c_begin('K3', 'mcp:read');
  r := pg_temp.c_view('K3', 'AG');
  PERFORM pg_temp.fx_check('AG looks at a request', r ->> 'ok' = 'true', r::text);
  PERFORM pg_temp.clone('K1', 'K4', pg_temp.f('AG'), 'active', true, now());
  PERFORM pg_temp.clone('K1', 'C_' || w.u, pg_temp.f(w.u), 'active', false, now() - w.ago * interval '1 day') FROM (VALUES {', '.join(row(x) for x in OLD.items())}) w(u, ago);
  PERFORM pg_temp.clone('K2', 'C_PP', pg_temp.f('PP'), 'pending', false, now());
  PERFORM pg_temp.fx_check('{M.BEFORE} is applied, {V} is not', (SELECT max(m.version) FROM {LEDGER} m) = '{M.BEFORE}', NULL);
  PERFORM pg_temp.fx_check('the connections', pg_temp.conns() = '{hold()}', left(pg_temp.conns(), 300));
  PERFORM pg_temp.fx_check('other accounts untouched', pg_temp.outside() = n0, n0 || ' then ' || pg_temp.outside());
END
$fx$;
"""
FIXTURE_ONCE = "DO $fxrun$\nBEGIN\n  PERFORM pg_temp.fixture();\nEND\n$fxrun$;\n"

# ------------------------------------------------------------------------------------------------ the unit: check name, condition, detail
ck, part = H5.ck, H5.part
ends = lambda c, d='pg_temp.conns()': (c, d)
LEFT = lambda *gone, **other: f"pg_temp.conns() = '{hold(*gone, **other)}'"
ONE_EVENT = lambda o, what: f"cardinality(pg_temp.events('{o}')) = 1 AND pg_temp.event_row((pg_temp.events('{o}'))[1]) = '{what}'"
NO_EVENT = lambda o: f"cardinality(pg_temp.events('{o}')) = 0"
EVD = lambda o: f"coalesce(pg_temp.event_row((pg_temp.events('{o}'))[1]), 'none') || ' of ' || cardinality(pg_temp.events('{o}'))"
API = ('anon', 'authenticated', 'service_role')
BUSY = "'ERR P0001 ai_apps_busy'"
FK_USERS = f"EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.contype = 'f' AND k.conrelid = '{MEM}'::regclass AND k.confrelid = 'public.users'::regclass AND k.confdeltype = 'c')"
BODY = (
    "  o0 := pg_temp.outside();\n"
    + ck('C_needs_4305', f"pg_temp.run_undo({arr([f'DELETE FROM {LEDGER} WHERE version = ' + lit(M.BEFORE)])} || mig) LIKE 'ERR P0001 MIGRATION%REFUSED%ledger {M.BEFORE} present%'", f"'applied without {M.BEFORE}'")
    + ck('C_needs_the_last_place', f"pg_temp.run_undo(ARRAY['CREATE TRIGGER zzz_later AFTER UPDATE ON {MEM} FOR EACH ROW EXECUTE FUNCTION public.update_updated_at_column()'] || mig) LIKE 'ERR P0001 MIGRATION%REFUSED%last one after an update%'", "'applied before a later trigger'")
    + "  t := pg_temp.run(mig);\n" + ck('C_applies', "t = 'ok'", 't') + "  IF t <> 'ok' THEN RETURN res; END IF;\n"
    "  IF extra IS NOT NULL THEN t := pg_temp.run(extra); res := res || jsonb_build_object('T_applied', pg_temp.pass(t = 'ok', t)); IF t <> 'ok' THEN RETURN res; END IF; END IF;\n"
    "  res := res || jsonb_build_object('live', pg_temp.live(mig, rb));\n"
    + ck('C_second_apply_refuses', "pg_temp.run_undo(mig) LIKE 'ERR P0001 MIGRATION%REFUSED%'", "'ran twice'")
    + "  t := pg_temp.run_undo(rb);\n" + ck('C_rb_runs', "t = 'ok'", 't')
    # who may
    + part("  t := '';\n  FOREACH r IN ARRAY ARRAY['anon', 'authenticated', 'service_role'] LOOP\n"
           f"    FOREACH q IN ARRAY {arr([M.SIGS[f] for f in FN])} LOOP\n      IF has_function_privilege(r, q, 'EXECUTE') <> (r = 'service_role' AND q = '{M.SIGS[O]}') THEN t := t || r || ' ' || q || '; '; END IF;\n    END LOOP;\n"
           f"    IF has_table_privilege(r, '{DUE}', 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE') THEN t := t || r || ' the table; '; END IF;\n  END LOOP;\n"
           + ck('C_no_api_role', "t = ''", 't')
           + f"  PERFORM pg_temp.put_due('AG', pg_temp.f('OT'), now(), now() - interval '61 minutes', NULL), pg_temp.put_due('BK', pg_temp.f('OT'), now(), now() - interval '59 minutes', NULL);\n"
             f"  n := (SELECT count(*) FROM {DUE} y WHERE y.created_at < now() - interval '1 hour' AND NOT EXISTS (SELECT 1 FROM pg_temp.t_fx z WHERE z.v = y.user_id));\n"
             f"  a := pg_temp.j(pg_temp.call_as(NULL, 'SELECT to_jsonb(public.{O}())', 'service_role'));\n" + ck('C_overdue_after_an_hour', "a = to_jsonb(n + 1)", 'a::text')
           + f"  PERFORM pg_temp.api_claims(pg_temp.f('AD'), 'authenticated');\n  BEGIN PERFORM public.{O}(); t := 'answered'; EXCEPTION WHEN OTHERS THEN t := SQLSTATE; END;\n  PERFORM pg_temp.claims(NULL);\n" + ck('C_overdue_checks_caller', "t = '42501'", 't'))
    + part(f"  CREATE TEMP TABLE t_other (user_id uuid, organization_id uuid, license_status text) ON COMMIT DROP;\n  INSERT INTO pg_temp.t_other VALUES (pg_temp.f('AG'), pg_temp.f('OT'), 'active');\n"
           f"  CREATE TRIGGER x4306_a AFTER DELETE ON pg_temp.t_other FOR EACH ROW EXECUTE FUNCTION public.{TR}();\n  CREATE TRIGGER x4306_b AFTER UPDATE ON pg_temp.t_other FOR EACH ROW EXECUTE FUNCTION public.{TD}();\n"
           "  t := pg_temp.run(ARRAY['UPDATE pg_temp.t_other SET license_status = ''suspended''']) || '|' || pg_temp.run(ARRAY['DELETE FROM pg_temp.t_other']);\n"
           + ck('C_only_as_these_triggers', "t LIKE 'ERR P0001 %runs only as%|ERR P0001 %runs only as%' AND " + LEFT(), 't'))
    # an admin removes AG
    + part("  n := pg_temp.gap()::bigint;\n  t := pg_temp.remove('AD', 'AG', 'OT');\n"
           + ck('C_removed_ended', f"t = '1' AND pg_temp.status('AG', 'OT') = 'gone' AND {LEFT('AG')}", "t || ' ' || pg_temp.conns()")
           + ck('C_remover_kept', "pg_temp.conns() LIKE '%AD:1%'", 'pg_temp.conns()')
           + ck('C_colleagues_kept', LEFT('AG'), 'pg_temp.conns()')
           + ck('C_event_row', ONE_EVENT('OT', 'member_removed OT by AD 2/1 of AG'), EVD('OT'))
           + ck('C_log_event', "pg_temp.logged() = 'AG removed_from_org 3'", 'pg_temp.logged()')
           + ck('C_limit_put_back', "current_setting('lock_timeout') = '3s'", "current_setting('lock_timeout')")
           + "  a := pg_temp.c_approve('K3', 'AG');\n" + ck('C_open_request_refused', "coalesce(a ->> 'ok', '') <> 'true' AND NOT EXISTS (SELECT 1 FROM public.mcp_authorization_requests w WHERE w.claimed_by = pg_temp.f('AG'))", 'a::text')
           + "  a := pg_temp.c_refresh('K1', 'K9');\n" + ck('C_refresh_refused', "a ->> 'error' = 'invalid_grant'", 'a::text')
           + "  a := pg_temp.c_exchange('K2');\n" + ck('C_code_refused', "a ->> 'error' = 'invalid_grant'", 'a::text')
           + "  a := pg_temp.tool('mcp_get_status', 'K1', '');\n" + ck('C_next_call_not_connected', "a::text LIKE '%not_connected%'", 'a::text')
           + ck('C_nobody_told', "pg_temp.gap() = n::text AND coalesce(pg_temp.told((pg_temp.events('OT'))[1]), '') = ''", "pg_temp.gap() || ' after ' || n"))
    + part("  t := pg_temp.remove('AD', 'PP', 'OT') || pg_temp.remove('AD', 'A2', 'OT');\n"
           + ck('C_no_event_for_nothing', f"t = '11' AND {LEFT('PP')} AND {NO_EVENT('OT')} AND pg_temp.logged() = 'PP removed_from_org 1'", 'pg_temp.logged() || t'))
    + part(f"  t := pg_temp.call_as(NULL, format('WITH d AS (DELETE FROM {MEM} m WHERE m.organization_id = %L AND m.user_id IN (%L, %L) RETURNING 1) SELECT to_jsonb(count(*)) FROM d', pg_temp.f('OT'), pg_temp.f('BK'), pg_temp.f('UN')), 'service_role');\n"
           + ck('C_multi_delete', f"t = '2' AND {LEFT('BK', 'UN')} AND cardinality(pg_temp.events('OT')) = 2 AND pg_temp.logged() = 'BK removed_from_org 1,UN removed_from_org 1'", 'pg_temp.logged() || t')
           + ck('C_by_service_role', f"(SELECT bool_and(v.done_by IS NULL) FROM {EV} v WHERE v.organization_id = pg_temp.f('OT'))", EVD('OT')))
    + part(f"  t := pg_temp.run(ARRAY[format('DELETE FROM {MEM} m WHERE m.organization_id = %L AND m.user_id IS NULL', pg_temp.f('OT'))]);\n"
           + ck('C_rekey_no_effect', f"t = 'ok' AND {LEFT()} AND {NO_EVENT('OT')} AND pg_temp.logged() = ''", 't || pg_temp.logged()'))
    + part("  t := pg_temp.remove('AD', 'SO', 'OT');\n" + ck('C_removed_after_deactivation_ends', f"t = '1' AND {LEFT('SO')} AND {ONE_EVENT('OT', 'member_removed OT by AD 1/1 of SO')}", 't || pg_temp.conns()'))
    # joining a brokerage and coming back delete the row of the personal organization
    + part(f"  t := pg_temp.run(ARRAY[format('INSERT INTO {MEM} (organization_id, user_id, role, license_status) VALUES (%L, %L, ''agent'', ''active'')', pg_temp.f('OX'), pg_temp.f('JO'))]);\n"
           + ck('C_joining_keeps', f"t = 'ok' AND pg_temp.status('JO', 'OJ') = 'gone' AND pg_temp.status('JO', 'OX') = 'active' AND {LEFT()}", "t || pg_temp.status('JO', 'OJ') || pg_temp.conns()"))
    + part("  t := pg_temp.set_status('AD', 'RE', 'OT', 'active');\n"
           + ck('C_reactivation_keeps_own', f"t = '\"active\"' AND pg_temp.status('RE', 'OE') = 'gone' AND {LEFT()}", "t || pg_temp.status('RE', 'OE') || pg_temp.conns()"))
    # cascades: the account, the brokerage, the profile
    + part("  t := pg_temp.run(ARRAY[format('DELETE FROM auth.users acc WHERE acc.id = %L', pg_temp.f('AG'))]);\n"
           + ck('C_account_delete_works', f"t = 'ok' AND pg_temp.status('AG', 'OT') = 'gone' AND {LEFT('AG')} AND {NO_EVENT('OT')} AND pg_temp.logged() = ''", 't || pg_temp.logged()'))
    # the account is gone before the membership
    + part("  SET LOCAL session_replication_role = replica;\n  t := pg_temp.run(ARRAY[format('DELETE FROM auth.users acc WHERE acc.id = %L', pg_temp.f('AG'))]);\n  SET LOCAL session_replication_role = origin;\n"
           f"  t := t || pg_temp.run(ARRAY[format('DELETE FROM {MEM} m WHERE m.id = %L', pg_temp.member_of('AG', 'OT'))]);\n"
           + ck('C_account_gone_first', f"t = 'okok' AND pg_temp.status('AG', 'OT') = 'gone' AND {LEFT()} AND {NO_EVENT('OT')} AND pg_temp.logged() = ''", 't || pg_temp.logged()'))
    + part("  t := pg_temp.run(ARRAY[format('DELETE FROM public.organizations g WHERE g.id = %L', pg_temp.f('OX'))]);\n"
           + ck('C_brokerage_delete_ends', f"t = 'ok' AND pg_temp.status('XG', 'OX') = 'gone' AND {LEFT('XA', 'XG')} AND {NO_EVENT('OX')} AND pg_temp.logged() = 'XA removed_from_org 1,XG removed_from_org 1'", 't || pg_temp.conns() || pg_temp.logged()'))
    + part(f"  t := pg_temp.run(ARRAY[format('DELETE FROM public.users u WHERE u.id = %L', pg_temp.f('BK'))]);\n  r := CASE WHEN {FK_USERS} THEN 'cascade' ELSE 'no key' END;\n  res := res || jsonb_build_object('profile', r);\n"
           + ck('C_by_cascade', f"t = 'ok' AND CASE WHEN r = 'cascade' THEN {LEFT('BK')} AND {ONE_EVENT('OT', 'member_removed OT by ? 1/1 of BK')} ELSE {LEFT()} AND {NO_EVENT('OT')} END", 't || r || pg_temp.conns()'))
    # a busy row and a removal
    + part("  PERFORM pg_temp.plant_busy(2, '55P03', NULL);\n  t := pg_temp.remove('AD', 'AG', 'OT');\n" + ck('C_removal_tries_again', f"t = '1' AND pg_temp.tries() = 3 AND {LEFT('AG')} AND cardinality(pg_temp.events('OT')) = 1", 't'))
    + part("  PERFORM pg_temp.plant_busy(1, '40P01', NULL);\n  t := pg_temp.remove('AD', 'AG', 'OT');\n" + ck('C_deadlock_tries_again', f"t = '1' AND {LEFT('AG')}", 't'))
    + part("  PERFORM pg_temp.plant_busy(99, '55P03', NULL);\n  t := pg_temp.remove('AD', 'AG', 'OT');\n"
           + ck('C_busy_undoes_removal', f"t = {BUSY} AND pg_temp.status('AG', 'OT') = 'active' AND {LEFT()} AND {NO_EVENT('OT')} AND pg_temp.logged() = ''", "t || pg_temp.status('AG', 'OT')")
           + ck('C_three_tries', 'pg_temp.tries() = 3', 'pg_temp.tries()'))
    + part("  PERFORM pg_temp.plant_busy(99, '23514', NULL);\n  t := pg_temp.remove('AD', 'AG', 'OT');\n" + ck('C_other_error_is_not_busy', f"t LIKE 'ERR 23514%' AND pg_temp.status('AG', 'OT') = 'active' AND {LEFT()} AND pg_temp.tries() = 1", 't'))
    # an admin deactivates AG in the portal; a directory deactivates BK
    + part("  t := pg_temp.set_status('AD', 'AG', 'OT', 'suspended');\n"
           + ck('C_deactivated_ended', f"t = '\"suspended\"' AND {LEFT('AG')} AND pg_temp.due() = '' AND pg_temp.logged() = 'AG deactivated_in_org 3'", 't || pg_temp.conns() || pg_temp.logged() || pg_temp.due()')
           + ck('C_portal_deactivation_names_admin', ONE_EVENT('OT', 'member_deactivated OT by AD 2/1 of AG'), EVD('OT'))
           + "  a := pg_temp.c_approve('K3', 'AG');\n" + ck('C_deactivated_cannot_approve', "coalesce(a ->> 'ok', '') <> 'true'", 'a::text')
           + ck('C_deactivation_limit_put_back', "current_setting('lock_timeout') = '3s'", "current_setting('lock_timeout')")
           + "  t := pg_temp.set_status('AD', 'AG', 'OT', 'active');\n" + ck('C_nothing_comes_back', f"t = '\"active\"' AND {LEFT('AG')}", 't || pg_temp.conns()'))
    + part("  t := pg_temp.set_status(NULL, 'BK', 'OT', 'suspended');\n" + ck('C_directory_names_nobody', f"t = '\"suspended\"' AND {LEFT('BK')} AND {ONE_EVENT('OT', 'member_deactivated OT by ? 1/1 of BK')}", 't || pg_temp.conns()'))
    + part("  t := pg_temp.set_status('AD', 'UN', 'OT', 'suspended') || pg_temp.set_status('AD', 'BK', 'OT', 'expired');\n" + ck('C_unassigned_and_expired', LEFT('UN', 'BK'), 't || pg_temp.conns()'))
    + part("  t := pg_temp.set_status(NULL, 'JO', 'OJ', 'suspended');\n" + ck('C_personal_deactivation_keeps', f"t = '\"suspended\"' AND {LEFT()} AND pg_temp.due() = '' AND pg_temp.next() = 'SU'", 't || pg_temp.conns()'))
    + part("  t := pg_temp.set_status(NULL, 'XA', 'OX', 'suspended');\n" + ck('C_last_admin_kept_keeps', f"pg_temp.status('XA', 'OX') = 'active' AND {LEFT()}", "t || pg_temp.status('XA', 'OX')"))
    + part(f"  t := pg_temp.set_status('AD', 'AG', 'OT', 'unassigned') || pg_temp.run(ARRAY[format('UPDATE {MEM} m SET role = ''agent'' WHERE m.id = %L', pg_temp.member_of('BK', 'OT')), format('UPDATE {MEM} m SET license_status = ''expired'' WHERE m.id = %L', pg_temp.member_of('SO', 'OT'))]);\n"
           + ck('C_other_changes_keep', f"t = '\"unassigned\"ok' AND {LEFT()} AND pg_temp.due() = ''", 't || pg_temp.conns()'))
    # a busy row and a deactivation, then the job
    + part("  PERFORM pg_temp.clone('K1', 'C_LATE', pg_temp.f('BK'), 'active', true, clock_timestamp());\n  PERFORM pg_temp.plant_busy(99, '55P03', NULL);\n"
           "  t := pg_temp.set_status('AD', 'AG', 'OT', 'suspended') || pg_temp.set_status(NULL, 'BK', 'OT', 'suspended');\n"
           + ck('C_busy_keeps_deactivation', f"t = '\"suspended\"\"suspended\"' AND pg_temp.status('AG', 'OT') = 'suspended' AND {LEFT(BK=2)} AND {NO_EVENT('OT')} AND current_setting('lock_timeout') = '3s'", 't || pg_temp.conns()')
           + ck('C_one_try', 'pg_temp.tries() = 2', 'pg_temp.tries()')
           + ck('C_due_row', "pg_temp.due() = 'AG OT by AD 0 -,BK OT by ? 0 -'", 'pg_temp.due()')
           + "  t := pg_temp.run_undo(rb);\n" + ck('C_rb_refuses_due', "t LIKE 'ERR P0001 ROLLBACK%2 row(s) are still due%'", 't')
           + "  a := pg_temp.run_job();\n" + ck('C_failed_run_keeps_the_row', f"pg_temp.due() LIKE 'AG OT by AD 1 55P03,BK OT by ? 1 55P03%' AND {LEFT(BK=2)} AND current_setting('lock_timeout') = '3s'", 'pg_temp.due() || a::text')
           + "  PERFORM pg_temp.free();\n  a := pg_temp.run_job();\n"
           + ck('C_job_ends', f"{LEFT('AG', 'BK', 'SU')} AND pg_temp.due() = '' AND a ->> 'failed' = '0'", 'a::text || pg_temp.due() || pg_temp.conns()')
           + ck('C_cut_off_is_the_moment', "pg_temp.conns() NOT LIKE '%BK:%'", 'pg_temp.conns()')
           + ck('C_job_event_names_admin', f"EXISTS (SELECT 1 FROM unnest(pg_temp.events('OT')) x WHERE pg_temp.event_row(x) = 'member_deactivated OT by AD 2/1 of AG')", EVD('OT'))
           + ck('C_job_limit_put_back', "current_setting('lock_timeout') = '3s'", "current_setting('lock_timeout')")
           + "  n := cardinality(pg_temp.events('OT'));\n  a := pg_temp.run_job();\n" + ck('C_second_run_does_nothing', "a = '{\"done\": 0, \"failed\": 0, \"not_started\": 0}'::jsonb AND cardinality(pg_temp.events('OT')) = n", 'a::text')
           + "  t := pg_temp.run_undo(rb);\n" + ck('C_rb_after_use', "t = 'ok'", 't'))
    + part("  PERFORM pg_temp.plant_busy(99, '57014', NULL);\n  t := pg_temp.set_status('AD', 'AG', 'OT', 'suspended');\n" + ck('C_cancel_keeps_deactivation', f"t = '\"suspended\"' AND {LEFT()} AND pg_temp.due() = 'AG OT by AD 0 -'", 't || pg_temp.due()'))
    + part("  PERFORM pg_temp.plant_busy(99, '23514', NULL);\n  t := pg_temp.set_status('AD', 'AG', 'OT', 'suspended');\n" + ck('C_any_error_keeps_deactivation', f"t = '\"suspended\"' AND {LEFT()} AND pg_temp.due() = 'AG OT by AD 0 -'", 't || pg_temp.due()'))
    + part("  PERFORM pg_temp.plant_busy(99, '55P03', NULL);\n  t := pg_temp.set_status('AD', 'AG', 'OT', 'suspended') || pg_temp.set_status('AD', 'AG', 'OT', 'active') || pg_temp.set_status(NULL, 'AG', 'OT', 'suspended');\n"
           + ck('C_second_deactivation_appends', "pg_temp.due() = 'AG OT by ? 0 -,AG OT by AD 0 -' OR pg_temp.due() = 'AG OT by AD 0 -,AG OT by ? 0 -'", 'pg_temp.due()'))
    # the due row cannot be written
    + part(f"  ALTER TABLE {DUE} ADD CONSTRAINT x4306_broken CHECK (false) NOT VALID;\n  PERFORM pg_temp.plant_busy(99, '55P03', NULL);\n  t := pg_temp.set_status('AD', 'AG', 'OT', 'suspended');\n"
           + ck('C_no_record_keeps_deactivation', f"t = '\"suspended\"' AND {LEFT()} AND pg_temp.due() = ''", 't || pg_temp.due()')
           + f"  PERFORM pg_temp.free();\n  ALTER TABLE {DUE} DROP CONSTRAINT x4306_broken;\n  t := pg_temp.next();\n  a := pg_temp.run_job();\n"
           + ck('C_backstop_finds_a_lost_record', f"t = 'SU,AG' AND {LEFT('AG', 'SU')}", 't || pg_temp.conns()'))
    # reactivated before the job runs
    + part("  PERFORM pg_temp.plant_busy(99, '55P03', NULL);\n  t := pg_temp.set_status('AD', 'AG', 'OT', 'suspended') || pg_temp.set_status('AD', 'AG', 'OT', 'active');\n  PERFORM pg_temp.free();\n"
           f"  PERFORM pg_temp.clone('K1', 'C_NEW', pg_temp.f('AG'), 'active', false, (SELECT max(y.cut_off) + interval '1 second' FROM {DUE} y WHERE y.user_id = pg_temp.f('AG')));\n  a := pg_temp.run_job();\n"
           + ck('C_old_connection_ended_after_reactivation', "t = '\"suspended\"\"active\"' AND NOT EXISTS (SELECT 1 FROM public.mcp_connections w WHERE w.id IN (pg_temp.f('K1'), pg_temp.f('K2'), pg_temp.f('K4')))", 'pg_temp.conns()')
           + ck('C_new_connection_after_reactivation_kept', f"EXISTS (SELECT 1 FROM public.mcp_connections w WHERE w.id = pg_temp.f('C_NEW')) AND {LEFT('SU', AG=1)}", 'pg_temp.conns()'))
    # the job's list
    + part(ck('C_selector_exact', "pg_temp.next() = 'SU'", 'pg_temp.next()')
           + "  a := pg_temp.run_job();\n" + ck('C_backstop_ends_older_ones', f"{LEFT('SU')} AND {ONE_EVENT('OT', 'member_deactivated OT by ? 1/1 of SU')}", 'pg_temp.conns()')
           + ck('C_backstop_personal_kept', "pg_temp.conns() LIKE '%PS:1%'", 'pg_temp.conns()'))
    + part("  PERFORM pg_temp.plant_busy(99, '55P03', NULL);\n  a := pg_temp.run_job();\n"
           + ck('C_backstop_failure_becomes_due', f"pg_temp.due() = 'SU OT by ? 1 55P03' AND (SELECT y.cut_off = now() - interval '2 days' AND y.created_at >= now() FROM {DUE} y WHERE y.user_id = pg_temp.f('SU')) AND pg_temp.next() = 'SU'", 'pg_temp.due() || pg_temp.next()'))
    + part("  PERFORM pg_temp.put_due('AG', pg_temp.f('OT'), now(), now() - interval '5 days', now() - interval '1 minute'), pg_temp.put_due('BK', pg_temp.f('OT'), now(), now() - interval '1 hour', NULL), pg_temp.put_due('UN', pg_temp.f('OT'), now(), now() - interval '9 days', now() - interval '2 hours');\n"
           + ck('C_least_recently_tried_first', "pg_temp.next() = 'SU,UN,BK,AG'", 'pg_temp.next()'))
    + part("  PERFORM pg_temp.put_due('RM', pg_temp.f('OT'), now(), now() + g * interval '1 second', NULL) FROM generate_series(1, 51) g;\n"
           f"  n := (SELECT count(*) FROM public.{S}(1000));\n  a := pg_temp.run_job();\n"
           + ck('C_at_most_50', "n = 50 AND a = '{\"done\": 50, \"failed\": 0, \"not_started\": 0}'::jsonb", "n || ' ' || a::text"))
    + part(ck('C_every_five_minutes', f"(SELECT count(*) = 1 AND bool_and(y.schedule = '{EVERY}' AND y.active) FROM cron.job y WHERE y.jobname = '{M.JOB}')", f"(SELECT string_agg(y.schedule, ',' ORDER BY y.schedule) FROM cron.job y WHERE y.jobname = '{M.JOB}')"))
    + part("  PERFORM pg_temp.put_due('RM', pg_temp.f('OT'), now(), now(), NULL), pg_temp.run(ARRAY[format('DELETE FROM auth.users acc WHERE acc.id = %L', pg_temp.f('RM'))]);\n  a := pg_temp.run_job();\n"
           + ck('C_job_account_gone', f"a ->> 'failed' = '0' AND pg_temp.due() = '' AND NOT EXISTS (SELECT 1 FROM auth.users acc WHERE acc.id = pg_temp.f('RM'))", 'a::text || pg_temp.due()'))
    + part("  PERFORM pg_temp.put_due('AG', gen_random_uuid(), clock_timestamp(), now(), NULL);\n  a := pg_temp.run_job();\n"
           + ck('C_job_brokerage_gone', f"a ->> 'failed' = '0' AND pg_temp.due() = '' AND {LEFT('AG', 'SU')} AND pg_temp.logged() LIKE 'AG deactivated_in_org 3%'", 'a::text || pg_temp.due() || pg_temp.conns()'))
    # the lock limits
    + part(f"  CREATE TRIGGER x4306_spy BEFORE INSERT ON {EV} FOR EACH ROW EXECUTE FUNCTION pg_temp.spy();\n"
           "  t := pg_temp.remove('AD', 'AG', 'OT');\n  t := coalesce(pg_temp.tx('limit'), '-');\n  r := pg_temp.set_status('AD', 'BK', 'OT', 'suspended');\n  t := t || ' ' || coalesce(pg_temp.tx('limit'), '-');\n"
           "  PERFORM pg_temp.put_tx('limit', '-');\n  a := pg_temp.run_job();\n  t := t || ' ' || pg_temp.tx('limit');\n" + ck('C_lock_limits', "t = '1s 500ms 500ms'", 't')
           + f"  t := pg_temp.run(ARRAY[format('SELECT public.{H}(%L, %L, ''removed_from_org'', ''member_removed'', NULL, NULL, 1000, now() - interval ''1 hour'')', pg_temp.f('A2'), pg_temp.f('OT'))]) || ' '\n"
             f"    || pg_temp.run(ARRAY[format('SELECT public.{H}(%L, %L, ''removed_from_org'', ''member_removed'', NULL, NULL, 1000, now() - interval ''1 hour'')', pg_temp.f('UN'), pg_temp.f('OT'))]);\n"
           + ck('C_nothing_there_nothing_locked', "t LIKE 'ok ERR 55P03 out of time%'", 't'))
    + part("  t := pg_temp.run(stp) || pg_temp.run(stp);\n  r := pg_temp.remove('AD', 'AG', 'OT') || pg_temp.set_status('AD', 'BK', 'OT', 'suspended');\n"
           + ck('C_stop_file', f"t = 'okok' AND r = '1\"suspended\"' AND {LEFT()} AND pg_temp.due() = '' AND NOT EXISTS (SELECT 1 FROM cron.job y WHERE y.jobname = '{M.JOB}')", 't || r || pg_temp.conns()'))
    # the clock, in the slow units only
    + "  IF slow THEN\n" + part("  PERFORM pg_temp.plant_busy(99, '55P03', '1.6');\n  t := pg_temp.remove('AD', 'BK', 'OT');\n" + ck('C_no_try_after_3s', f"t = {BUSY} AND pg_temp.tries() = 2", "t || pg_temp.tries()"))
    + "  END IF;\n  IF slow2 THEN\n"
    + part("  PERFORM pg_temp.put_tx('busy_n', '0'), pg_temp.put_tx('slow', '2.1'), setval('pg_temp.q_tries', 1, false);\n  CREATE TRIGGER x4306_slow BEFORE DELETE ON public.mcp_authorization_requests FOR EACH ROW EXECUTE FUNCTION pg_temp.busy();\n"
           "  t := pg_temp.set_status('AD', 'AG', 'OT', 'suspended');\n" + ck('C_no_step_after_2s', f"t = '\"suspended\"' AND {LEFT()} AND pg_temp.due() = 'AG OT by AD 0 -'", 't || pg_temp.due()'))
    + "  END IF;\n  IF slow4 THEN\n"
    # AG has three requests, each delete sleeps 1.8 s
    + part("  PERFORM pg_temp.put_tx('busy_n', '0'), pg_temp.put_tx('slow', '1.8'), setval('pg_temp.q_tries', 1, false);\n  CREATE TRIGGER x4306_slow BEFORE DELETE ON public.mcp_authorization_requests FOR EACH ROW EXECUTE FUNCTION pg_temp.busy();\n"
           "  t := pg_temp.remove('AD', 'AG', 'OT');\n" + ck('C_no_step_after_5s', f"t = {BUSY} AND pg_temp.status('AG', 'OT') = 'active' AND {LEFT()} AND pg_temp.tries() = 3", "t || ' ' || pg_temp.tries()"))
    + "  END IF;\n  IF slow3 THEN\n"
    + part("  PERFORM pg_temp.put_due('BK', pg_temp.f('OT'), clock_timestamp(), now(), NULL);\n  PERFORM pg_temp.plant_busy(0, '55P03', '5.1');\n  a := pg_temp.run_job();\n"
           + ck('C_no_new_person_after_5s', f"a = '{{\"done\": 1, \"failed\": 0, \"not_started\": 1}}'::jsonb AND {LEFT('SU')}", 'a::text || pg_temp.conns()')) + "  END IF;\n"
    + ck('C_outside_same', 'pg_temp.outside() = o0', "o0 || ' then ' || pg_temp.outside()")
)
CHECKS = re.findall(r"jsonb_build_object\('(C_\w+)', pg_temp\.pass", BODY)
assert len(CHECKS) == len(set(CHECKS)), 'a check is there twice'

# ------------------------------------------------------------------------------------------------ mutations: the text put on top, and what must go red
e = lambda fn, old, new: edit(FN[fn], old, new, fn)
_time = lambda step: M.TIME(step)
_trg = lambda g, new: f'DROP TRIGGER {g} ON {MEM};\n' + new
_all = f"IN (SELECT y.user_id FROM {MEM} y WHERE y.organization_id = p_org)"
_portal_only = ''.join(f'DROP TRIGGER {g} ON {MEM};\n' for g in [M.G_DEL])
MUT = {
    # whose connections, and what ends
    'M_no_removal_trigger': (_portal_only, ['C_removed_ended']),
    'M_no_deactivation_trigger': (f'DROP TRIGGER {M.G_UPD} ON {MEM};\n', ['C_deactivated_ended']),
    'M_the_remover': (e(TR, f'public.{H}(OLD.user_id,', f'public.{H}(coalesce(auth.uid(), OLD.user_id),'), ['C_removed_ended', 'C_remover_kept']),
    'M_the_whole_brokerage': (FN[H].replace('c.user_id = p_user', f'c.user_id {_all}'), ['C_colleagues_kept']),
    'M_active_connections_only': (e(H, 'DELETE FROM public.mcp_connections c WHERE c.user_id = p_user AND', "DELETE FROM public.mcp_connections c WHERE c.user_id = p_user AND c.status = 'active' AND"), ['C_removed_ended', 'C_code_refused']),
    'M_access_tokens_only': (e(H, M.S_DEL, f"  DELETE FROM {M.TOK} t WHERE t.kind = 'access' AND t.connection_id IN ({M._mine});\n  v_ended := 0;\n"), ['C_removed_ended', 'C_refresh_refused']),
    'M_requests_left': (e(H, M.S_REQ, ''), ['C_open_request_refused']),
    # when nothing may happen
    'M_personal_not_left_out': (e(TR, M.EXIT_B('OLD', '  ', 'RETURN NULL;'), ''), ['C_joining_keeps', 'C_reactivation_keeps_own']),
    'M_account_not_asked': (e(TR, M.EXIT_A('OLD', '  ', 'RETURN NULL;'), ''), ['C_account_gone_first']),
    'M_account_asked_on_profile': (e(TR, 'FROM auth.users acc', 'FROM public.users acc'), ['C_account_gone_first']),
    'M_personal_deactivation': (e(TD, M.EXIT_B('NEW', '    ', 'RETURN NULL;'), ''), ['C_personal_deactivation_keeps']),
    'M_removal_up_to_deactivation': (e(TR, 'public._activity_actor(), NULL,', 'public._activity_actor(), OLD.deactivated_at,'), ['C_removed_after_deactivation_ends']),
    'M_brokerage_thought_there': (e(H, '  v_there := FOUND;\n', '  v_there := true;\n'), ['C_brokerage_delete_ends', 'C_job_brokerage_gone']),
    'M_nothing_when_brokerage_gone': (e(H, '  v_there := FOUND;\n', '  v_there := FOUND;\n  IF NOT v_there THEN RETURN 0; END IF;\n'), ['C_brokerage_delete_ends', 'C_job_brokerage_gone']),
    'M_every_update': (_trg(M.G_UPD, edit(M.TRIG[M.G_UPD], f'WHEN ({M.WHEN_UPD})', 'WHEN (NEW.user_id IS NOT NULL)')), ['C_other_changes_keep', 'C_last_admin_kept_keeps']),
    'M_only_from_active': (_trg(M.G_UPD, edit(M.TRIG[M.G_UPD], M.WHEN_UPD, "NEW.user_id IS NOT NULL AND NEW.license_status IN ('suspended', 'expired') AND OLD.license_status = 'active'")), ['C_unassigned_and_expired']),
    'M_only_suspended': (_trg(M.G_UPD, edit(M.TRIG[M.G_UPD], "NEW.license_status IN ('suspended', 'expired')", "NEW.license_status = 'suspended'")), ['C_unassigned_and_expired']),
    'M_column_list_and_unassigned': (_trg(M.G_UPD, edit(edit(M.TRIG[M.G_UPD], 'AFTER UPDATE ON', 'AFTER UPDATE OF license_status ON'), "NEW.license_status IN ('suspended', 'expired')", "NEW.license_status <> 'active'")), ['C_other_changes_keep']),
    'M_any_table': (e(TR, M.RUNS_AS('DELETE', TR), ''), ['C_only_as_these_triggers']),
    # what is written down
    'M_done_by_session_only': (e(TD, 'public._activity_actor()', 'auth.uid()'), ['C_portal_deactivation_names_admin', 'C_due_row']),
    'M_event_always': (e(H, 'IF v_there AND v_ended > 0 THEN', 'IF v_there THEN').replace('p_by, v_ended, 1, ARRAY[p_user]', 'p_by, v_ended, least(v_ended, 1), CASE WHEN v_ended > 0 THEN ARRAY[p_user] ELSE ARRAY[]::uuid[] END'), ['C_no_event_for_nothing']),
    'M_counts_pending': (e(H, "count(*) FILTER (WHERE g.status = 'active')", 'count(*)'), ['C_event_row', 'C_no_event_for_nothing']),
    'M_kinds_mixed_up': (e(TD, "'deactivated_in_org', 'member_deactivated'", "'removed_from_org', 'member_removed'"), ['C_deactivated_ended', 'C_portal_deactivation_names_admin']),
    'M_event_of_everyone': (e(TR, "'member_removed'", "'everyone'"), ['C_event_row', 'C_nobody_told']),
    # a removal and a busy row
    'M_busy_swallowed': (e(TR, "        RAISE EXCEPTION 'ai_apps_busy' USING", "        RETURN NULL;\n        RAISE EXCEPTION 'ai_apps_busy' USING"), ['C_busy_undoes_removal']),
    'M_one_try': (e(TR, f'v_try >= {M.RM_TRIES}', 'v_try >= 1'), ['C_removal_tries_again', 'C_deadlock_tries_again', 'C_three_tries']),
    'M_deadlock_not_caught': (e(TR, 'lock_not_available OR deadlock_detected', 'lock_not_available'), ['C_deadlock_tries_again']),
    'M_any_error_is_busy': (e(TR, 'WHEN lock_not_available OR deadlock_detected THEN', 'WHEN OTHERS THEN'), ['C_other_error_is_not_busy']),
    'M_removal_limit_stays': (e(TR, "  PERFORM set_config('lock_timeout', v_lt, true);   /*LIMIT:back*/\n", ''), ['C_limit_put_back']),
    'M_deactivation_limit_stays': (e(TD, "    PERFORM set_config('lock_timeout', v_lt, true);   /*LIMIT:back*/\n", ''), ['C_deactivation_limit_put_back']),
    'M_no_lock_limit': (e(H, "  PERFORM set_config('lock_timeout', p_lock_ms || 'ms', true);   /*LOCK:limit*/\n", ''), ['C_lock_limits']),
    'M_locks_when_nothing': (e(H, M.NOTHING, ''), ['C_nothing_there_nothing_locked']),
    # a deactivation and a busy row
    'M_deactivation_all_or_nothing': (e(TD, '  EXCEPTION WHEN query_canceled OR OTHERS THEN   /*NEVER:raise*/\n    NULL;\n', '  EXCEPTION WHEN division_by_zero THEN\n    NULL;\n'), ['C_busy_keeps_deactivation', 'C_cancel_keeps_deactivation', 'C_any_error_keeps_deactivation']),
    'M_only_busy_is_caught': (e(TD, 'WHEN query_canceled OR OTHERS THEN   /*NEVER:raise*/', 'WHEN lock_not_available OR deadlock_detected THEN'), ['C_cancel_keeps_deactivation', 'C_any_error_keeps_deactivation']),
    'M_cancel_not_caught': (e(TD, 'WHEN query_canceled OR OTHERS THEN   /*NEVER:raise*/', 'WHEN OTHERS THEN'), ['C_cancel_keeps_deactivation']),
    'M_not_recorded': (e(TD, M.D_DUE, ''), ['C_due_row', 'C_old_connection_ended_after_reactivation']),
    'M_no_record_raises': (e(TD, M.D_DUE, M.D_DUE.split('  EXCEPTION')[0] + '  END;\n'), ['C_no_record_keeps_deactivation']),
    'M_unique_key': (f'CREATE UNIQUE INDEX x4306_once ON {DUE} (organization_id, user_id);\n', ['C_second_deactivation_appends']),
    'M_cut_off_at_start': (e(TD, 'clock_timestamp(), v_by)', 'now(), v_by)'), ['C_cut_off_is_the_moment']),
    # the job
    'M_no_cut_off': (e(W, 'p_by, p_before, ', 'p_by, NULL, '), ['C_new_connection_after_reactivation_kept']),
    'M_drops_active_people': (e(W, 'IF NOT EXISTS (SELECT 1 FROM auth.users acc WHERE acc.id = p_user) THEN', f"IF EXISTS (SELECT 1 FROM {MEM} y WHERE y.user_id = p_user AND y.license_status = 'active') THEN"), ['C_old_connection_ended_after_reactivation']),
    'M_failure_forgets_the_row': (e(W, M.W_FAIL, f'    DELETE FROM {DUE} d WHERE d.id = p_due;\n'), ['C_failed_run_keeps_the_row', 'C_backstop_failure_becomes_due']),
    'M_failure_not_dated': (e(W, 'attempts = d.attempts + 1, tried_at = clock_timestamp(), last_error = v_err', 'last_error = v_err'), ['C_failed_run_keeps_the_row']),
    'M_row_stays': (e(W, f'    DELETE FROM {DUE} d WHERE d.id = p_due;   /*ONE:done*/\n', ''), ['C_job_ends', 'C_second_run_does_nothing']),
    'M_no_backstop': (e(S, '          UNION ALL\n' + M.BACK, ''), ['C_selector_exact', 'C_backstop_finds_a_lost_record']),
    'M_backstop_personal': (e(S, ' AND o.personal_owner_user_id IS NULL   /*BACK:personal*/', ''), ['C_selector_exact', 'C_backstop_personal_kept']),
    'M_backstop_any_age': (e(S, ' AND c.consented_at <= m.deactivated_at)   /*BACK:older*/', ')'), ['C_selector_exact']),
    'M_backstop_twice': (e(S, f"            AND NOT EXISTS (SELECT 1 FROM {DUE} y WHERE y.organization_id = m.organization_id AND y.user_id = m.user_id)   /*BACK:once*/\n", ''), ['C_failed_run_keeps_the_row', 'C_backstop_failure_becomes_due']),
    'M_oldest_first': (e(S, 'coalesce(d.tried_at, d.created_at)', 'd.created_at'), ['C_least_recently_tried_first']),
    'M_no_cap': (e(S, f'LIMIT least(greatest(coalesce(p_limit, 0), 0), {M.RUN_MAX})', 'LIMIT greatest(coalesce(p_limit, 0), 0)'), ['C_at_most_50']),
    'M_another_schedule': ({'mig': M.MIGRATION.replace(M.EVERY, '0 * * * *')}, ['C_every_five_minutes']),
    # who may
    'M_run_granted': (f'GRANT EXECUTE ON FUNCTION {M.SIGS[R]} TO service_role;\n', ['C_no_api_role']),
    'M_helper_granted': (f'GRANT EXECUTE ON FUNCTION {M.SIGS[H]} TO authenticated;\n', ['C_no_api_role']),
    'M_table_readable': (f'GRANT SELECT ON TABLE {DUE} TO service_role;\n', ['C_no_api_role']),
    'M_overdue_any_caller': (e(O, "auth.role() IS DISTINCT FROM 'service_role'", 'false'), ['C_overdue_checks_caller']),
    'M_overdue_all': (e(O, " WHERE d.created_at < now() - interval '1 hour'", ''), ['C_overdue_after_an_hour']),
    'M_trigger_invoker': (f'ALTER FUNCTION {M.SIGS[TR]} SECURITY INVOKER;\n', ['C_removed_ended']),
    # the files beside it
    'M_rb_ignores_due': ({'rb': edit(M.ROLLBACK, M.RB_USED, '  IF false THEN\n')}, ['C_rb_refuses_due']),
    'M_rb_leaves_the_job': ({'rb': edit(M.ROLLBACK, M.UNSCHEDULE, '')}, ['C_rb_runs']),
    'M_stop_leaves_the_triggers': ({'stop': edit(edit(M.STOP, ''.join(f'ALTER TABLE {MEM} DISABLE TRIGGER {g};\n' for g in M.TRIG), ''), M.check_block('stopped4306', M.STOP_TERMS, f'STOP {V} FAILED, nothing changed'), '')}, ['C_stop_file']),
    '4305_not_required': ({'mig': edit(M.MIGRATION, f"    ('ledger {M.BEFORE} present', EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version = '{M.BEFORE}')),\n", '')}, ['C_needs_4305']),
    'M_last_place_not_asked': ({'mig': M.MIGRATION.replace(f"    ('the deactivation trigger will be the last one after an update', {M.LAST}),\n", '')}, ['C_needs_the_last_place']),
    # the clock
    'M_tries_without_clock': (e(TR, f" OR clock_timestamp() - v_t0 >= interval '{M.RM_START} seconds'", ''), ['C_no_try_after_3s']),
    'M_steps_without_clock': (e(H, _time('codes'), '').replace(_time('tokens'), '').replace(_time('connections'), ''), ['C_no_step_after_2s']),
    'M_removal_steps_without_clock': (e(TR, f"v_t0 + interval '{M.RM_STOP} seconds'", "v_t0 + interval '500 seconds'"), ['C_no_step_after_5s']),
    'M_run_without_clock': (e(R, f"clock_timestamp() - v_t0 >= interval '{M.RUN_START} seconds'", 'false'), ['C_no_new_person_after_5s']),
}
MUT['M_4305_not_required'] = MUT.pop('4305_not_required')
SLOWS = {'M_tries_without_clock': ('slow clean', 1), 'M_steps_without_clock': ('slow2 clean', 2), 'M_run_without_clock': ('slow3 clean', 3), 'M_removal_steps_without_clock': ('slow4 clean', 4)}
SLOW_OF = {**{u: n for u, (_, n) in SLOWS.items()}, **{c: n for c, n in SLOWS.values()}}
SLOW_CHECK = {1: 'C_no_try_after_3s', 2: 'C_no_step_after_2s', 3: 'C_no_new_person_after_5s', 4: 'C_no_step_after_5s'}
try:
    from side_reds4306 import ALSO, WHY  # noqa: E402
except ImportError:
    ALSO, WHY = {}, {}
_text = lambda t: md5('\n'.join(H1.statements(t)))
_mode = lambda f: 'postgres ' + ('definer' if M.MODES[f][0] else 'invoker') + f' {M.MODES[f][1]} search_path=""'
CLEAN_LIVE = {**{f'body {f}': M.FN_MD5[f] for f in FN}, **{f'mode {f}': _mode(f) for f in FN}, **{f'grants {f}': ','.join(r + ':EXECUTE' for r in M.MODES[f][2]) for f in FN},
              'grants of the due table': '', 'keys of the due table': 1, **{f'trigger {g}': md5(M.TRIG_DEF[g]) for g in M.TRIG}, 'job': f'{EVERY} SELECT public.{R}()', 'migration text': _text(M.MIGRATION), 'rollback text': _text(M.ROLLBACK)}
_SAME = '(any other value)'
_other = {'M_no_removal_trigger': {f'trigger {M.G_DEL}': None}, 'M_no_deactivation_trigger': {f'trigger {M.G_UPD}': None}, **{u: {f'trigger {M.G_UPD}': _SAME} for u in ('M_every_update', 'M_only_from_active', 'M_only_suspended', 'M_column_list_and_unassigned')},
          'M_unique_key': {'keys of the due table': 2}, 'M_run_granted': {f'grants {R}': 'service_role:EXECUTE'}, 'M_helper_granted': {f'grants {H}': 'authenticated:EXECUTE'}, 'M_table_readable': {'grants of the due table': 'service_role:SELECT'},
          'M_trigger_invoker': {f'mode {TR}': _mode(TR).replace('definer', 'invoker')}, 'M_stop_leaves_the_triggers': {},
          'M_another_schedule': {'job': f'0 * * * * SELECT public.{R}()', 'migration text': _text(MUT['M_another_schedule'][0]['mig'])}}


def changes(u):
    """what the mutation must have changed in place: {key: value}"""
    what = MUT[u][0]
    if u in _other:
        return _other[u]
    if isinstance(what, dict):
        (k, text), = what.items()
        return {{'mig': 'migration text', 'rb': 'rollback text'}[k]: _text(text)}
    return {'body ' + re.match(r'CREATE OR REPLACE FUNCTION public\.(\w+)\(', what).group(1): md5(M.prosrc(what))}


def may_be_red(u):
    # the rollback refuses a function body the migration did not write
    return set(MUT[u][1]) | set(ALSO.get(u, [])) | ({'C_rb_runs', 'C_rb_after_use', 'C_rb_refuses_due'} if any(k.startswith('body ') for k in changes(u)) else set())


# ------------------------------------------------------------------------------------------------ calls, in sending order
PER_FILE = 4
RUNS = [f'run{i:02}' for i in range(1, 13)]
LIGHT = [u for u in MUT if u not in SLOWS]
UNITS = {'s0': ['clean', LIGHT[0]], **{f'c{n:02}': ['clean'] + LIGHT[i:i + PER_FILE] for n, i in enumerate(range(1, len(LIGHT), PER_FILE), 1)}, 'r1': RUNS[:6], 'r2': RUNS[6:], **{f'h{n}': [c, u] for u, (c, n) in SLOWS.items()}}
FNAME = {c: 'harness-4306-' + {'s0': 's0-structure', 'r1': 'repeat-1', 'r2': 'repeat-2'}.get(c, f'{"controls" if c[0] == "c" else "slow"}-{c[1:]}') + '.sql' for c in UNITS}
is_clean = lambda u: u not in MUT
checks_of = lambda u: [c for c in CHECKS if c not in SLOW_CHECK.values() or c == SLOW_CHECK.get(SLOW_OF.get(u))]
kind = lambda u: 'repeated run' if u in RUNS else 'slow unit' if u in SLOW_OF else 'clean' if u == 'clean' else 'light mutation'
FIRST_MS = {'clean': 3600, 'light mutation': 3600, 'repeated run': 2900, 'slow unit': 8900}


def needs(c, seen=None):
    top = {**FIRST_MS, **(seen or {})}
    if 'repeated run' not in (seen or {}):
        top['repeated run'] = max(top['repeated run'], 1.25 * (seen or {}).get('clean', 0))
    parts = [(sum(kind(u) == k for u in UNITS[c]), k, top[k]) for k in FIRST_MS if any(kind(u) == k for u in UNITS[c])]
    return parts, sum(n * each for n, _, each in parts)


say_needs = lambda c, seen=None: ' + '.join(f'{n} {k} x {each:.0f}' for n, k, each in needs(c, seen)[0]) + f' = {needs(c, seen)[1]:.0f} ms'
sittings = lambda: [list(UNITS)[i:i + SITTING] for i in range(0, len(UNITS), SITTING)]
assert sorted(u for us in UNITS.values() for u in us if u in MUT) == sorted(MUT)
UNIT = ("CREATE FUNCTION pg_temp.unit(mig text[], extra text[], rb text[], stp text[], slow boolean, slow2 boolean, slow3 boolean, slow4 boolean) RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
        "DECLARE res jsonb := '{}'; a jsonb; t text; r text; q text; o0 text; n bigint;\nBEGIN\n" + BODY + "  RETURN res;\nEND $h$;\n")

# the only texts that may write a table of the AI app connections or a membership, by md5: read them again before changing a pin
PINNED = {'clone': 'h', 'tool': 'h', 'member_of': 'h', 'remove': 'h', 'set_status': 'h', 'put_due': 'h', 'run_job': 'h', 'fixture': 'fx'}
PIN_MD5 = {k: md5(H5._text_of(HELPERS + FIXTURES, k, q)) for k, q in PINNED.items()}


def reach(t):
    """what a generated call could do to a membership or a connection that it did not invent; [] when nothing"""
    own, bad = H1.harness_own(t), []
    for name, q in PINNED.items():
        got = H5._text_of(own, name, q)
        if md5(got) != PIN_MD5[name]:
            bad.append(f'pg_temp.{name} is not the pinned text')
        own = own.replace(got, '', 1) if got else own
    if re.search(r"(?i)[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", re.sub(r"'00000000-0000-0000-0000-000000000000'", "''", own)):
        bad.append('a fixed id that is not of this call')
    for known in {m for m in re.findall(r"format\('[^\n]*?(?:DELETE FROM|INSERT INTO|UPDATE) [^\n]*?pg_temp\.(?:f|member_of)\('\w+'(?:, '\w+')?\)\)", BODY)} | {'%s'}:
        own = own.replace(known, '')
    own = re.sub(r'(?m)--.*$|/\*.*?\*/', '', own)
    m = re.search(r'(?i)\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM|MERGE\s+INTO|TRUNCATE|COPY|DROP\s+TABLE)\s+(TABLE\s+)?(ONLY\s+)?("?(public|auth)"?\s*\.\s*)?"?(mcp_\w+|organization_members|organizations|users|ai_member_\w+|org_ai_\w+)', own)
    if m:
        bad.append(f'writes outside the listed helpers: {re.sub(chr(10), " ", m.group(0))}')
    for x in M.SIGS.values():      # the list of signatures the privilege check reads
        own = own.replace(lit(x), '')
    for f in (R, W):
        if re.search(rf'(?i)\b{f}\b"?\s*\(', own.replace(f"'SELECT public.{R}()'", '')):
            bad.append(f'the job is called outside pg_temp.run_job: {f}')
    if re.search(r"(?i)pg_temp\.put\s*\(\s*'", own):
        bad.append('puts a key outside the fixture')
    return bad


def call_file(call):
    stmts = lambda t: H1.arr(H1.statements(t), '$m$')
    base = {'mig': M.MIGRATION, 'rb': M.ROLLBACK, 'stop': M.STOP}
    rows, keys, us = [f"('{k}', {stmts(t)})" for k, t in base.items()], {}, UNITS[call]
    for u in us:
        what = MUT[u][0] if u in MUT else None
        use = {'mig': 'mig', 'extra': None, 'rb': 'rb', 'stop': 'stop'}
        if what is not None:
            rows.append(f"('{u}', {stmts(what if isinstance(what, str) else next(iter(what.values())))})")
            use['extra' if isinstance(what, str) else next(iter(what))] = u
        keys[u] = [use[k] for k in ('mig', 'extra', 'rb', 'stop')]
    q = lambda k: 'NULL' if k is None else f"(SELECT x.v FROM pg_temp.t_sql x WHERE x.k = '{k}')"
    fresh = call in ('r1', 'r2')
    main = [f"DO $units{call}$", "DECLARE res jsonb := '{}'; um jsonb := '{}'; r jsonb; meta jsonb; clean jsonb; t0 timestamptz;", "BEGIN",
            f"  meta := jsonb_build_object('call', '{call}', 'migration_md5', '{M.MIG_MD5}', 'rollback_md5', '{md5(M.ROLLBACK)}');"]
    for u in us:
        flags = ', '.join(str(SLOW_OF.get(u) == n).lower() for n in (1, 2, 3, 4))
        main += ["  r := NULL;", "  t0 := clock_timestamp();", f"  IF t0 - now() > interval '{NO_NEW_UNIT_S} seconds' THEN r := to_jsonb('NOT RUN: {NO_NEW_UNIT_S} s used'::text);", "  ELSE", "  BEGIN"]
        main += ["    PERFORM pg_temp.fixture();"] if fresh else []
        main += [f"    r := pg_temp.unit({', '.join(q(k) for k in keys[u])}, {flags});", "    r := r || jsonb_build_object('run', pg_temp.s('RUN'));",
                 "    clean := r -> 'live';" if u not in MUT else "    r := r || jsonb_build_object('differs', pg_temp.differs(clean, r -> 'live'));", "    RAISE EXCEPTION 'undo-unit';", "  EXCEPTION WHEN OTHERS THEN",
                 "    IF SQLERRM <> 'undo-unit' THEN r := to_jsonb('ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300)); END IF;", "  END;", "  END IF;",
                 f"  um := um || jsonb_build_object('{u}', pg_temp.ms(t0, clock_timestamp()));", f"  res := res || jsonb_build_object('{u}', r);"]
    main += ["  meta := meta || jsonb_build_object('unit_ms', um, 'total_s', round(pg_temp.ms(now(), clock_timestamp()) / 1000, 3));",
             f"  RAISE EXCEPTION '{MARK} %', jsonb_build_object('meta', meta, 'units', res)::text;", f"END\n$units{call}$;\n"]
    return (HEAD + f"-- BACKLOG-4306, call {call} (README: sending order, time rule). Units: {', '.join(us)}.\n-- Read the answer with: python3 -I {REL}/gen.py judge <saved answers> {call}\n" + HELPERS
            + "CREATE TEMP TABLE t_sql (k text PRIMARY KEY, v text[]) ON COMMIT DROP;\nINSERT INTO pg_temp.t_sql (k, v) VALUES\n" + ',\n'.join(rows) + ";\n" + FIXTURES + ('' if fresh else FIXTURE_ONCE) + UNIT + '\n'.join(main))


def files():
    return {f'{REL}/{FNAME[c]}': call_file(c) for c in UNITS}
