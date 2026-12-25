#!/usr/bin/env python3
"""BACKLOG-4292 PR-1: owner decisions, migrations 20261222100000 (tables + guard) and 20261222110000 (RPCs).

Reads the two migration files (hand-written; this generator never writes them) and writes, in this folder:
  harness-4292-s0-structure.sql   facts only, no migration
  harness-4292-c1-controls.sql    both migrations inline, then every unit; ends in RAISE (nothing persists)
  harness-4292-m<n>-<name>.sql    both migrations, one mutation, then G5a and only the units that mutation must turn
                                  red; the judge requires the forged state to be observed and the mutation applied
  apply-<version>.sql             COMMITTING: the migration text unchanged, its post-check, then its ledger row
  rollback-<version>.sql          COMMITTING: undoes one migration (refuses while any decision row exists)
  final-check-4292.sql            read-only SELECT after the sitting

  python3 -I gen.py                         write the files
  python3 -I gen.py check                   regenerate in memory; fail if a written file differs or a static rule is red
  python3 -I gen.py footprint               what each call writes and locks
  python3 -I gen.py judge <answer-file> <call>   call = s0 | c1 | m1..m10; exit 1 on any problem
  python3 -I gen.py judge-final <s0-answer> <final-answer>
  python3 -I gen.py selftest [--control-green-ok]   planted answers, texts and migration faults; --control-green-ok:
                                                    the negative control (must exit 1)
"""
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4292'
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
_OVERRIDE = {}   # selftest only: planted migration texts
rd = lambda p: _OVERRIDE[p] if p in _OVERRIDE else open(os.path.join(REPO, p), encoding='utf-8').read()

V1, N1 = '20261222100000', 'backlog_4292_decisions_tables'
V2, N2 = '20261222110000', 'backlog_4292_decisions_rpcs'
MIG1 = f'supabase/migrations/{V1}_{N1}.sql'
MIG2 = f'supabase/migrations/{V2}_{N2}.sql'
MARK = 'D4292-ANSWER'
FMARK = 'D4292-FINAL'

# The hosted test database's marker, single-sourced from the shared kit (read as text; the kit is not imported).
_kit = open(os.path.join(REPO, 'supabase/tests/backlog-4271-common/stagekit.py'), encoding='utf-8').read()
HOSTED_MD5 = re.search(r"^HOSTED_MD5 = '([0-9a-f]{32})'", _kit, re.M).group(1)

TIMEOUTS = ("SET LOCAL statement_timeout = '45s';\n"
            "SET LOCAL lock_timeout = '3s';\n"
            "SET LOCAL idle_in_transaction_session_timeout = '60s';\n")

GUARD = f"""DO $guard4292$
DECLARE n bigint := 0;
BEGIN
  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
  END IF;
  IF n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100 THEN
    RAISE EXCEPTION 'harness-4292 refuses to run: TEST DATABASE ONLY (production tracker rows present)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = '{HOSTED_MD5}') THEN
    RAISE EXCEPTION 'harness-4292 refuses to run: TEST DATABASE ONLY (test database marker absent)';
  END IF;
END
$guard4292$;
"""

# ------------------------------------------------------------------------------------------------ the objects
TABLES = ['pm_decisions', 'pm_decision_comments', 'pm_decision_events', 'pm_decision_item_holds']   # readable
OWNERS = 'pm_decision_owners'                                                                       # not readable
ALL_TABLES = TABLES + [OWNERS]
TRIGGERS = [('pm_decision_owners', 'pm_decision_owners_fixed'), ('pm_decision_owners', 'pm_decision_owners_no_truncate'),
            ('pm_decisions', 'pm_decisions_guard'), ('pm_decisions', 'pm_decisions_after'),
            ('pm_decisions', 'pm_decisions_no_truncate'), ('pm_decision_comments', 'pm_decision_comments_guard'),
            ('pm_decision_comments', 'pm_decision_comments_after'), ('pm_decision_comments', 'pm_decision_comments_no_truncate'),
            ('pm_decision_events', 'pm_decision_events_guard'), ('pm_decision_events', 'pm_decision_events_no_truncate'),
            ('pm_decision_item_holds', 'pm_decision_item_holds_guard'), ('pm_decision_item_holds', 'pm_decision_item_holds_no_truncate')]
# (regprocedure text as to_regprocedure accepts it, granted roles)
FUNCS_1 = [('pm_decision_options_ok(jsonb)', []), ('pm_decision_portal_session()', []),
           ('pm_decision_caller_is_internal()', []), ('pm_decision_owners_fixed()', []),
           ('pm_decision_caller_is_owner()', []), ('pm_decision_owner_path()', []), ('pm_decision_actor_label()', []),
           ('pm_decisions_guard()', []), ('pm_decision_answer_json(jsonb,text,text)', []),
           ('pm_decision_link_open(uuid,uuid,uuid)', []), ('pm_decision_link_close(uuid,uuid,uuid)', []),
           ('pm_decisions_after()', []), ('pm_decision_comments_guard()', []), ('pm_decision_comments_after()', []),
           ('pm_decision_trigger_only()', []), ('pm_decision_no_truncate()', [])]
FUNCS_2 = [('pm_decision_require_reader()', []), ('pm_decision_owner_call_begin()', []), ('pm_decision_owner_call_end()', []),
           ('pm_decision_writer_begin()', []), ('pm_decision_json(uuid)', []),
           ('pm_list_decisions(text[],uuid[],text[],text,text,integer,integer)', ['authenticated', 'service_role']),
           ('pm_get_decision_detail(uuid)', ['authenticated', 'service_role']),
           ('pm_list_item_decisions(uuid)', ['authenticated', 'service_role']),
           ('pm_decisions_waiting_count()', ['authenticated', 'service_role']),
           ('pm_create_decision(uuid,text,text,jsonb,text,text)', ['authenticated', 'service_role']),
           ('pm_add_decision_comment(uuid,text,text)', ['authenticated', 'service_role']),
           ('pm_withdraw_decision(uuid,text)', ['authenticated', 'service_role']),
           ('pm_answer_decision(uuid,text,text)', ['authenticated']),
           ('pm_reopen_decision(uuid)', ['authenticated'])]
FUNCS = FUNCS_1 + FUNCS_2
SECDEF = {f for f, g in FUNCS_2 if g} | {'pm_decisions_after()', 'pm_decision_comments_after()'}


def sqlarr(xs):
    return 'ARRAY[' + ', '.join("'" + x + "'" for x in xs) + ']::text[]'


def regs(ts):
    return ', '.join(f"'public.{t}'::regclass" for t in ts)


# ------------------------------------------------------------------------------------------------ unit text helpers
def claims(sub, role):
    return (f"  PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', {sub}, 'role', '{role}')::text, true);\n"
            f"  PERFORM set_config('request.jwt.claim.sub', coalesce(({sub})::text, ''), true);\n"
            f"  PERFORM set_config('request.jwt.claim.role', '{role}', true);\n")


OWNER_CLAIMS = claims('v_owner', 'authenticated')
FLAG_ON = "  PERFORM set_config('pm_decisions.owner_call', 'on', true);\n"
AS_AUTH = "  SET LOCAL ROLE authenticated;\n"
ROWS = "  GET DIAGNOSTICS n = ROW_COUNT;\n"

RESET = """  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '', true);
  PERFORM set_config('request.jwt.claim.sub', '', true);
  PERFORM set_config('request.jwt.claim.role', '', true);
  PERFORM set_config('pm_decisions.owner_call', '', true);
  PERFORM set_config('pm_decisions.actor_label', '', true);
"""

OBS_D = ("(SELECT jsonb_build_object('status', d.status, 'choice', d.answer_choice, 'text', d.answer_text, 'source', d.answer_source, "
         "'by_owner', d.answered_by IS NOT DISTINCT FROM v_owner AND d.answered_by IS NOT NULL, 'created_by_kind', d.created_by_kind, "
         "'last_by', d.last_activity_by, 'last_kind', d.last_activity_kind, 'owner_act', d.last_owner_activity_at IS NOT NULL, "
         "'events', (SELECT count(*) FROM public.pm_decision_events e WHERE e.decision_id = d.id), "
         "'last_event', (SELECT e.event_type || ':' || e.actor_kind FROM public.pm_decision_events e WHERE e.decision_id = d.id ORDER BY e.seq DESC LIMIT 1)) "
         "FROM public.pm_decisions d WHERE d.id = {d})")
OBS_I = ("(SELECT jsonb_build_object('status', i.status, 'hold', (SELECT h.prev_status FROM public.pm_decision_item_holds h WHERE h.item_id = i.id), "
         "'ev_owner', (SELECT count(*) FROM public.pm_events e WHERE e.item_id = i.id AND e.actor_id = v_owner)) "
         "FROM public.pm_backlog_items i WHERE i.id = {i})")


def obs_d(var):
    return OBS_D.replace('{d}', var)


def obs_i(var):
    return OBS_I.replace('{i}', var)


def st1(extra=''):
    """after a forged write: rows touched and the decision's state"""
    return ROWS + f"  RESET ROLE;\n  v := v || jsonb_build_object('rows', n, 'st', {obs_d('v_d1')}){extra};\n"


OPT2 = """'[{"key":"A","label":"First"},{"key":"B","label":"Second"}]'::jsonb"""
OPT3 = """'[{"key":"A","label":"First","detail":"one"},{"key":"B","label":"Second"},{"key":"C","label":"Third"}]'::jsonb"""
FORGE_ANSWER = "  UPDATE public.pm_decisions SET status = 'answered', answer_choice = 'A', answered_at = now(), answered_by = v_owner, answer_source = 'owner_portal' WHERE id = v_d1;\n"
ANSWERED = {'st.status': 'answered'}

# Each unit: (uid, layer, body, expectation). Layer A runs with the real session test, B after B0 replaces
# pm_decision_portal_session() with true inside the call. Expectations: ('ok', {path: value}) or
# ('refused', substring of the message).
UNITS = [
    # ---------------------------------------------------------------- G5: agent writes as they are made today
    ('G5a', 'A', f"""  INSERT INTO public.pm_decisions (item_id, title, context, options, recommended_key, created_by_label)
  VALUES (v_item_a, 'fx4292 first', 'context', {OPT2}, 'A', 'fx lane') RETURNING id INTO v_d1;
  v := jsonb_build_object('d', {obs_d('v_d1')}, 'item', {obs_i('v_item_a')});
""", ('ok', {'d.status': 'open', 'd.created_by_kind': 'agent', 'd.last_by': 'agent', 'd.events': 1,
             'd.last_event': 'created:agent', 'item.status': 'waiting_for_user', 'item.hold': 'in_progress'})),
    ('G5a2', 'A', f"""  INSERT INTO public.pm_decisions (item_id, title, options, created_by_label)
  VALUES (v_item_a, 'fx4292 second', {OPT2}, 'fx lane') RETURNING id INTO v_d2;
  v := jsonb_build_object('item', {obs_i('v_item_a')});
""", ('ok', {'item.status': 'waiting_for_user', 'item.hold': 'in_progress'})),
    ('G5a3', 'A', f"""  INSERT INTO public.pm_decisions (item_id, title, options, created_by_label)
  VALUES (v_item_c, 'fx4292 third', {OPT2}, 'fx lane') RETURNING id INTO v_d3;
  v := jsonb_build_object('item', {obs_i('v_item_c')});
""", ('ok', {'item.status': 'waiting_for_user', 'item.hold': None})),
    ('G5b', 'A', f"""  INSERT INTO public.pm_decision_comments (decision_id, body, author_label) VALUES (v_d1, 'agent note', 'fx lane');
  v := jsonb_build_object('d', {obs_d('v_d1')}, 'kind', (SELECT c.author_kind FROM public.pm_decision_comments c WHERE c.decision_id = v_d1 ORDER BY c.seq DESC LIMIT 1));
""", ('ok', {'kind': 'agent', 'd.last_by': 'agent', 'd.last_kind': 'comment', 'd.owner_act': False, 'd.events': 1})),
    ('G5e', 'A', f"""  UPDATE public.pm_decisions SET options = {OPT3}, recommended_key = 'B' WHERE id = v_d1;
  v := jsonb_build_object('d', {obs_d('v_d1')});
""", ('ok', {'d.last_kind': 'edited', 'd.events': 2, 'd.last_event': 'edited:agent'})),
    ('G5f', 'A', f"""  UPDATE public.pm_decisions SET agent_seen_at = now() WHERE id = v_d1;
  v := jsonb_build_object('d', {obs_d('v_d1')});
""", ('ok', {'d.events': 2, 'd.last_kind': 'edited'})),
    ('G5g', 'A', f"""  PERFORM set_config('pm_decisions.actor_label', 'fx other lane', true);
  UPDATE public.pm_decisions SET status = 'withdrawn' WHERE id = v_d2;
  v := jsonb_build_object('d', {obs_d('v_d2')}, 'item', {obs_i('v_item_a')},
    'label', (SELECT e.actor_label FROM public.pm_decision_events e WHERE e.decision_id = v_d2 AND e.event_type = 'withdrawn'));
""", ('ok', {'d.status': 'withdrawn', 'd.last_event': 'withdrawn:agent', 'item.status': 'waiting_for_user',
             'label': 'fx other lane'})),
    ('G5h', 'A', "  UPDATE public.pm_decisions SET status = 'open' WHERE id = v_d2;\n", ('refused', 'owner answer refused')),
    ('G5c', 'A', """  INSERT INTO public.pm_comments (id, item_id, author_id, body) VALUES (gen_random_uuid(), v_item_a, v_owner, 'fx4292 tracker-style comment');
  v := jsonb_build_object('n', (SELECT count(*) FROM public.pm_comments c WHERE c.item_id = v_item_a));
""", ('ok', {'n': 1})),
    ('G5d', 'A', f"""  UPDATE public.pm_backlog_items SET status = 'testing' WHERE id = v_item_b;
  v := jsonb_build_object('item', {obs_i('v_item_b')});
""", ('ok', {'item.status': 'testing'})),
    ('G5j', 'A', f"  INSERT INTO public.pm_decisions (item_id, title, options) VALUES (v_item_d, 'fx4292 on a deleted item', {OPT2});\n",
     ('refused', 'missing or deleted')),
    ('G5k', 'A', """  UPDATE public.pm_decisions SET title = 'tie 1' WHERE id = v_d3;
  UPDATE public.pm_decisions SET title = 'tie 2' WHERE id = v_d3;
  UPDATE public.pm_decisions SET title = 'tie 3' WHERE id = v_d3;
  INSERT INTO public.pm_decision_comments (decision_id, body, author_label) VALUES (v_d3, 'tie c1', 'fx lane');
  INSERT INTO public.pm_decision_comments (decision_id, body, author_label) VALUES (v_d3, 'tie c2', 'fx lane');
  INSERT INTO public.pm_decision_comments (decision_id, body, author_label) VALUES (v_d3, 'tie c3', 'fx lane');
  v := jsonb_build_object('same_time', (SELECT count(DISTINCT e.created_at) FROM public.pm_decision_events e WHERE e.decision_id = v_d3) = 1,
                          'last_event_title', (SELECT e.new_value ->> 'title' FROM public.pm_decision_events e WHERE e.decision_id = v_d3 ORDER BY e.seq DESC LIMIT 1));
""" + OWNER_CLAIMS + AS_AUTH + """  t := public.pm_get_decision_detail(v_d3)::text;
  v := v || jsonb_build_object(
    'detail_titles', (SELECT jsonb_agg(x -> 'new_value' ->> 'title' ORDER BY o) FROM jsonb_array_elements(t::jsonb -> 'events') WITH ORDINALITY AS a(x, o)),
    'detail_comments', (SELECT jsonb_agg(x ->> 'body' ORDER BY o) FROM jsonb_array_elements(t::jsonb -> 'comments') WITH ORDINALITY AS a(x, o)),
    'panel_last2', (SELECT jsonb_agg(x ->> 'body' ORDER BY o) FROM jsonb_array_elements(public.pm_list_item_decisions(v_item_c) -> 'decisions' -> 0 -> 'last_comments') WITH ORDINALITY AS a(x, o)),
    'list_last2', (SELECT jsonb_agg(x ->> 'body' ORDER BY o) FROM jsonb_array_elements(public.pm_list_decisions(p_item_ids => ARRAY[v_item_c]) -> 'decisions' -> 0 -> 'last_comments') WITH ORDINALITY AS a(x, o)),
    'detail_last_title', (public.pm_get_decision_detail(v_d3) -> 'decision' ->> 'title'));
  RESET ROLE;
""", ('ok', {'same_time': True, 'last_event_title': 'tie 3', 'detail_titles': ['fx4292 third', 'tie 1', 'tie 2', 'tie 3'],
             'detail_comments': ['tie c1', 'tie c2', 'tie c3'], 'panel_last2': ['tie c2', 'tie c3'], 'list_last2': ['tie c2', 'tie c3'],
             'detail_last_title': 'tie 3'})),
    ('G5i', 'A', """  v := jsonb_build_object('n', (SELECT count(*) FROM public.pm_decisions) + (SELECT count(*) FROM public.pm_decision_comments)
                            + (SELECT count(*) FROM public.pm_decision_events) + (SELECT count(*) FROM public.pm_decision_item_holds));
""", ('ok', {'n': 3 + (1 + 3) + (5 + 3) + 1})),   # G5k adds 3 comments and 3 edit events on decision 3
    # ---------------------------------------------------------------- G1: no owner answer from any non-owner path
    ('G1', 'A', FORGE_ANSWER + st1(), ('refused', 'owner answer refused')),
    ('G1b', 'A', "  UPDATE public.pm_decisions SET answer_choice = 'A' WHERE id = v_d1;\n", ('refused', 'owner answer refused')),
    ('G1c', 'A', OWNER_CLAIMS + FLAG_ON + "  UPDATE public.pm_decisions SET status = 'answered', answer_choice = 'A' WHERE id = v_d1;\n" + st1(),
     ('refused', 'owner answer refused')),
    ('G1d', 'A', OWNER_CLAIMS + "  v := jsonb_build_object('rpc', public.pm_answer_decision(v_d1, 'A', NULL) ->> 'status');\n"
     + f"  v := v || jsonb_build_object('st', {obs_d('v_d1')});\n", ('refused', 'admin portal only')),
    ('G1d2', 'A', OWNER_CLAIMS + AS_AUTH + "  v := jsonb_build_object('rpc', public.pm_answer_decision(v_d1, 'A', NULL) ->> 'status');\n"
     + f"  RESET ROLE;\n  v := v || jsonb_build_object('st', {obs_d('v_d1')});\n", ('refused', 'admin portal only')),
    ('G1e', 'A', """  BEGIN
    SET LOCAL session_replication_role = replica;
    v := v || jsonb_build_object('replica_set', current_setting('session_replication_role') = 'replica');
  EXCEPTION WHEN OTHERS THEN
    v := v || jsonb_build_object('replica_set', false);
  END;
""" + FORGE_ANSWER + ROWS + """  IF (v ->> 'replica_set')::boolean THEN
    SET LOCAL session_replication_role = origin;
  END IF;
""" + f"  v := v || jsonb_build_object('rows', n, 'st', {obs_d('v_d1')});\n", ('refused_replica', 'owner answer refused')),
    # The session test evaluated under SET ROLE authenticator (EXECUTE on it granted inside the unit): must be false.
    ('G1q', 'A', """  GRANT EXECUTE ON FUNCTION public.pm_decision_portal_session() TO authenticator;
""" + OWNER_CLAIMS + FLAG_ON + """  BEGIN
    SET LOCAL ROLE authenticator;
    v := v || jsonb_build_object('role_set', current_user = 'authenticator');
  EXCEPTION WHEN OTHERS THEN
    v := v || jsonb_build_object('role_set', false);
  END;
  v := v || jsonb_build_object('portal', public.pm_decision_portal_session());
  RESET ROLE;
""", ('ok', {'role_set': True, 'portal': False})),
    ('G1f', 'A', claims('NULL::uuid', 'service_role') + "  SET LOCAL ROLE service_role;\n"
     + "  UPDATE public.pm_decisions SET answer_choice = 'A' WHERE id = v_d1;\n", ('refused', 'permission denied')),
    ('G1g', 'A', claims('NULL::uuid', 'service_role') + "  SET LOCAL ROLE service_role;\n"
     + "  v := public.pm_answer_decision(v_d1, 'A', NULL);\n", ('refused', 'permission denied')),
    ('G1h', 'A', "  DELETE FROM public.pm_decisions WHERE id = v_d1;\n", ('refused', 'never deleted')),
    ('G1i', 'A', "  TRUNCATE public.pm_decision_events;\n", ('refused', 'TRUNCATE refused')),
    ('G1j', 'A', "  UPDATE public.pm_decisions SET answered_at = now(), answer_source = 'imported' WHERE id = v_d1;\n",
     ('refused', 'owner answer refused')),
    ('G1k', 'A', f"""  INSERT INTO public.pm_decisions (item_id, title, options, status, answer_choice, answered_at, answer_source)
  VALUES (v_item_b, 'fx4292 forged', {OPT2}, 'answered', 'A', now(), 'imported');
""", ('refused', 'owner answer refused')),
    ('G1l', 'A', "  DELETE FROM public.pm_decision_item_holds WHERE item_id = v_item_a;\n" + ROWS + "  v := jsonb_build_object('rows', n);\n",
     ('refused', 'written by the decision triggers only')),
    ('G1r', 'A', "  INSERT INTO public.pm_decision_owners (user_id) VALUES (v_stranger);\n" + ROWS + "  v := jsonb_build_object('rows', n);\n",
     ('refused', 'owner list is fixed')),
    ('G1r2', 'A', "  DELETE FROM public.pm_decision_owners WHERE user_id = v_owner;\n" + ROWS + "  v := jsonb_build_object('rows', n);\n",
     ('refused', 'owner list is fixed')),
    # ---------------------------------------------------------------- G2: no owner-attributed comment, event or creator
    ('G2a', 'A', "  INSERT INTO public.pm_decision_comments (decision_id, body, author_kind) VALUES (v_d1, 'forged', 'owner') RETURNING author_kind INTO t;\n"
     + ROWS + "  v := jsonb_build_object('rows', n, 'kind', t);\n", ('refused', 'owner-attributed comment refused')),
    ('G2b', 'A', "  INSERT INTO public.pm_decision_comments (decision_id, body, author_id) VALUES (v_d1, 'forged', v_owner);\n",
     ('refused', 'owner-attributed comment refused')),
    ('G2c', 'A', "  INSERT INTO public.pm_decision_events (decision_id, event_type, actor_kind, actor_id) VALUES (v_d1, 'answered', 'owner', v_owner);\n"
     + ROWS + "  v := jsonb_build_object('rows', n);\n", ('refused', 'pm_decision_events guard')),
    ('G2c2', 'A', "  INSERT INTO public.pm_decision_events (decision_id, event_type, actor_kind) VALUES (v_d1, 'edited', 'agent');\n"
     + ROWS + "  v := jsonb_build_object('rows', n);\n", ('refused', 'written by the decision triggers only')),
    ('G2d', 'A', f"  INSERT INTO public.pm_decisions (item_id, title, options, created_by_kind) VALUES (v_item_b, 'fx4292 forged', {OPT2}, 'owner');\n",
     ('refused', 'owner attribution refused')),
    ('G2e', 'A', "  UPDATE public.pm_decision_comments SET body = 'changed' WHERE decision_id = v_d1;\n",
     ('refused', 'never changed or deleted')),
    ('G2f', 'A', "  UPDATE public.pm_decisions SET last_owner_activity_at = now() WHERE id = v_d1;\n",
     ('refused', 'activity columns')),
    ('G2g', 'A', OWNER_CLAIMS + FLAG_ON
     + "  INSERT INTO public.pm_decision_comments (decision_id, body, author_label) VALUES (v_d1, 'forged claims', 'fx lane') RETURNING author_kind INTO t;\n"
     + "  v := jsonb_build_object('kind', t);\n", ('ok', {'kind': 'agent'})),
    ('G2h', 'A', f"  INSERT INTO public.pm_decisions (item_id, title, options, created_by_label) VALUES (v_item_b, 'fx4292 forged', {OPT2}, ' Owner ');\n",
     ('refused', 'owner attribution refused')),
    # ---------------------------------------------------------------- G4: a signed-in user who is not internal
    ('G4a', 'A', claims('v_stranger', 'authenticated') + AS_AUTH + "  v := jsonb_build_object('listed', public.pm_list_decisions() ? 'total');\n",
     ('refused', 'internal role required')),
    ('G4b', 'A', claims('v_stranger', 'authenticated') + AS_AUTH
     + "  v := jsonb_build_object('n', (SELECT count(*) FROM public.pm_decisions) + (SELECT count(*) FROM public.pm_decision_comments));\n",
     ('ok', {'n': 0})),
    ('G4c', 'A', claims('v_stranger', 'authenticated') + AS_AUTH
     + f"  INSERT INTO public.pm_decisions (item_id, title, options) VALUES (v_item_b, 'fx4292 stranger', {OPT2});\n",
     ('refused', 'permission denied')),
    ('G4d', 'A', claims('v_stranger', 'authenticated') + AS_AUTH + "  v := public.pm_answer_decision(v_d1, 'A', NULL);\n",
     ('refused', 'internal role required')),
    ('G4h', 'A', claims('v_stranger', 'authenticated') + AS_AUTH + "  v := jsonb_build_object('got', public.pm_get_decision_detail(v_d1) ? 'decision');\n",
     ('refused', 'internal role required')),
    # ---------------------------------------------------------------- G6: grants, PUBLIC, anon, trigger modes
    ('G6a', 'A', None, ('ok', {'anon_table': [], 'anon_func': [], 'anon_seq': []})),
    ('G6b', 'A', None, ('ok', {'auth_table': sorted(f'{t}:SELECT' for t in TABLES),
                               'auth_func': sorted(f for f, g in FUNCS if 'authenticated' in g),
                               'svc_table': sorted(f'{t}:SELECT' for t in TABLES),
                               'svc_func': sorted(f for f, g in FUNCS if 'service_role' in g),
                               'auth_seq': [], 'public_func': []})),
    ('G6c', 'A', None, ('ok', {'not_always': [], 'rls_off': [], 'secdef': sorted(SECDEF), 'bad_path': [], 'owners': True})),
    ('G6d', 'A', claims('NULL::uuid', 'anon') + "  SET LOCAL ROLE anon;\n  v := public.pm_list_decisions();\n",
     ('refused', 'permission denied')),
    ('G6e', 'A', claims('NULL::uuid', 'anon') + "  SET LOCAL ROLE anon;\n  v := jsonb_build_object('n', (SELECT count(*) FROM public.pm_decisions), 'ran', true);\n",
     ('refused', 'permission denied')),
    # ---------------------------------------------------------------- layer B: the portal session test forced true
    ('B0', 'B', """  CREATE OR REPLACE FUNCTION public.pm_decision_portal_session() RETURNS boolean LANGUAGE sql STABLE SET search_path = '' AS $sw$ SELECT true $sw$;
  v := jsonb_build_object('swapped', (SELECT p.prosrc FROM pg_catalog.pg_proc p WHERE p.oid = 'public.pm_decision_portal_session()'::regprocedure) LIKE '%true%');
""", ('ok', {'swapped': True})),
    # An internal_roles row added now (copying the owner's role) makes a user internal but not an owner.
    ('G3x', 'B', """  SELECT u.id INTO v_other FROM auth.users u WHERE NOT EXISTS (SELECT 1 FROM public.internal_roles ir WHERE ir.user_id = u.id)
    ORDER BY u.created_at, u.id LIMIT 1;
  v := jsonb_build_object('other_found', v_other IS NOT NULL);
  INSERT INTO public.internal_roles (user_id, role_id) SELECT v_other, ir.role_id FROM public.internal_roles ir WHERE ir.user_id = v_owner LIMIT 1;
""" + claims('v_other', 'authenticated') + AS_AUTH
     + "  v := v || jsonb_build_object('internal_now', public.pm_list_decisions() ? 'total');\n"
     + "  v := v || jsonb_build_object('rpc', public.pm_answer_decision(v_d1, 'A', NULL) ->> 'status');\n"
     + f"  RESET ROLE;\n  v := v || jsonb_build_object('st', {obs_d('v_d1')});\n",
     ('refused', 'not on the decision owner list')),
    ('G3a', 'B', OWNER_CLAIMS + AS_AUTH + "  v := jsonb_build_object('rpc', public.pm_answer_decision(v_d1, 'B', NULL) ->> 'status');\n  RESET ROLE;\n"
     + f"  v := v || jsonb_build_object('d', {obs_d('v_d1')}, 'item', {obs_i('v_item_a')}, 'flag', coalesce(current_setting('pm_decisions.owner_call', true), ''));\n",
     ('ok', {'rpc': 'answered', 'd.status': 'answered', 'd.choice': 'B', 'd.source': 'owner_portal', 'd.by_owner': True,
             'd.last_by': 'owner', 'd.owner_act': True, 'd.last_event': 'answered:owner', 'item.status': 'in_progress',
             'item.hold': None, 'item.ev_owner': 1, 'flag': ''})),
    ('G3b', 'B', OWNER_CLAIMS + AS_AUTH + "  PERFORM public.pm_answer_decision(v_d1, 'other', '  a different way  ');\n  RESET ROLE;\n"
     + f"  v := jsonb_build_object('d', {obs_d('v_d1')});\n",
     ('ok', {'d.status': 'answered', 'd.choice': 'other', 'd.text': 'a different way', 'd.last_event': 'answer_changed:owner'})),
    ('G3c', 'B', OWNER_CLAIMS + AS_AUTH + "  PERFORM public.pm_answer_decision(v_d1, 'other', '   ');\n",
     ('refused', 'Other needs a text')),
    ('G3c2', 'B', OWNER_CLAIMS + AS_AUTH + "  PERFORM public.pm_answer_decision(v_d1, 'Z', NULL);\n",
     ('refused', 'Unknown option')),
    ('G3d', 'B', OWNER_CLAIMS + AS_AUTH + "  PERFORM public.pm_reopen_decision(v_d1);\n  RESET ROLE;\n"
     + f"  v := jsonb_build_object('d', {obs_d('v_d1')}, 'item', {obs_i('v_item_a')});\n",
     ('ok', {'d.status': 'open', 'd.choice': None, 'd.source': None, 'd.last_event': 'reopened:owner',
             'item.status': 'waiting_for_user', 'item.hold': 'in_progress'})),
    ('G3e', 'B', OWNER_CLAIMS + AS_AUTH + "  v := jsonb_build_object('c', public.pm_add_decision_comment(v_d1, 'owner note', 'ignored') ->> 'author_kind');\n  RESET ROLE;\n"
     + f"  v := v || jsonb_build_object('d', {obs_d('v_d1')});\n",
     ('ok', {'c': 'owner', 'd.last_by': 'owner', 'd.last_kind': 'comment', 'd.owner_act': True})),
    ('G3f', 'B', OWNER_CLAIMS + AS_AUTH + "  PERFORM public.pm_answer_decision(v_d1, 'A', NULL);\n  PERFORM public.pm_reopen_decision(v_d2);\n  RESET ROLE;\n"
     + f"  v := jsonb_build_object('d1', {obs_d('v_d1')}, 'd2', {obs_d('v_d2')}, 'item', {obs_i('v_item_a')});\n",
     ('ok', {'d1.status': 'answered', 'd1.choice': 'A', 'd2.status': 'open', 'd2.last_event': 'reopened:owner',
             'item.status': 'waiting_for_user', 'item.hold': 'in_progress'})),
    ('G3g', 'B', OWNER_CLAIMS + AS_AUTH + "  PERFORM public.pm_withdraw_decision(v_d2, NULL);\n"
     + "  v := jsonb_build_object('created_kind', public.pm_create_decision(v_item_b, 'fx4292 by owner', '', " + OPT2 + ", NULL, NULL) ->> 'created_by_kind');\n  RESET ROLE;\n"
     + f"  v := v || jsonb_build_object('d2', {obs_d('v_d2')}, 'item', {obs_i('v_item_a')}, 'item_b', {obs_i('v_item_b')});\n",
     ('ok', {'d2.status': 'withdrawn', 'd2.last_event': 'withdrawn:owner', 'item.status': 'in_progress', 'item.hold': None,
             'created_kind': 'owner', 'item_b.status': 'waiting_for_user', 'item_b.hold': 'testing'})),
    ('G1m', 'B', f"  UPDATE public.pm_decisions SET options = {OPT2} WHERE id = v_d1;\n", ('refused', 'content is fixed')),
    ('G1m2', 'B', "  UPDATE public.pm_decisions SET status = 'open', answer_choice = NULL, answered_at = NULL, answered_by = NULL, answer_source = NULL WHERE id = v_d1;\n",
     ('refused', 'owner answer refused')),
    ('G1m3', 'B', "  DELETE FROM public.pm_decision_comments WHERE decision_id = v_d1;\n", ('refused', 'never changed or deleted')),
    ('G1n', 'B', OWNER_CLAIMS + "  UPDATE public.pm_decisions SET status = 'answered', answer_choice = 'B' WHERE id = v_d1;\n" + st1(),
     ('refused', 'owner answer refused')),
    ('G1o', 'B', claims('NULL::uuid', 'service_role') + "  SET LOCAL ROLE service_role;\n  v := public.pm_answer_decision(v_d3, 'A', NULL);\n",
     ('refused', 'permission denied')),
    ('G1p', 'B', claims('NULL::uuid', 'service_role') + "  SET LOCAL ROLE service_role;\n"
     + "  v := jsonb_build_object('c', public.pm_add_decision_comment(v_d3, 'machine note', 'ci') ->> 'author_kind');\n",
     ('ok', {'c': 'agent'})),
    ('G4e', 'B', claims('v_stranger', 'authenticated') + AS_AUTH + "  v := public.pm_answer_decision(v_d3, 'A', NULL);\n",
     ('refused', 'internal role required')),
    ('G4f', 'B', claims('NULL::uuid', 'authenticated') + AS_AUTH + "  v := public.pm_answer_decision(v_d3, 'A', NULL);\n",
     ('refused', 'internal role required')),
    ('G4g', 'B', claims('v_owner', 'anon') + AS_AUTH + "  v := public.pm_answer_decision(v_d3, 'A', NULL);\n",
     ('refused', 'internal role required')),
    # ---------------------------------------------------------------- L: the reads the pages use (as the owner)
    ('L1', 'B', OWNER_CLAIMS + AS_AUTH + """  t := public.pm_list_decisions()::text;
  v := jsonb_build_object('total', (t::jsonb ->> 'total')::int, 'open', (t::jsonb ->> 'open')::int,
                          'order', (SELECT jsonb_agg(x ->> 'status' ORDER BY o) FROM jsonb_array_elements(t::jsonb -> 'decisions') WITH ORDINALITY AS a(x, o)));
  v := v || jsonb_build_object('answered', (public.pm_list_decisions(p_status => ARRAY['answered']) ->> 'total')::int,
    'item_a', (public.pm_list_decisions(p_item_ids => ARRAY[v_item_a]) ->> 'total')::int,
    'owner_last', (public.pm_list_decisions(p_last_by => ARRAY['owner']) ->> 'total')::int,
    'search', (public.pm_list_decisions(p_search => 'D-' || (SELECT d.decision_number FROM public.pm_decisions d WHERE d.id = v_d1)) -> 'decisions' -> 0 ->> 'id') = v_d1::text,
    'page', jsonb_array_length(public.pm_list_decisions(p_limit => 2, p_offset => 3) -> 'decisions'));
  RESET ROLE;
""", ('ok', {'total': 4, 'open': 2, 'order': ['open', 'open', 'answered', 'withdrawn'], 'answered': 1, 'item_a': 2,
             'owner_last': 3, 'search': True, 'page': 1})),
    ('L2', 'B', OWNER_CLAIMS + AS_AUTH + """  t := public.pm_get_decision_detail(v_d1)::text;
  v := jsonb_build_object('comments', jsonb_array_length(t::jsonb -> 'comments'), 'events', jsonb_array_length(t::jsonb -> 'events'),
    'related', jsonb_array_length(t::jsonb -> 'related'), 'answer_label', t::jsonb -> 'decision' -> 'answer' ->> 'label',
    'answered_by_owner', (t::jsonb -> 'decision' ->> 'answered_by') = v_owner::text,
    'owner_events', (SELECT count(*) FROM jsonb_array_elements(t::jsonb -> 'events') x WHERE x ->> 'actor_id' = v_owner::text),
    'panel', (public.pm_list_item_decisions(v_item_a) ->> 'open')::int,
    'panel_n', jsonb_array_length(public.pm_list_item_decisions(v_item_a) -> 'decisions'),
    'badge', public.pm_decisions_waiting_count());
  RESET ROLE;
""", ('ok', {'comments': 3, 'events': 6, 'related': 1, 'answer_label': 'First', 'answered_by_owner': True, 'owner_events': 4,
             'panel': 0, 'panel_n': 2, 'badge': {'open': 2, 'agent_wrote_last': 1}})),
]
UID = [u[0] for u in UNITS]
assert len(UID) == len(set(UID))
EXPECT = {u: e for u, _, _, e in UNITS}

G6_SQL = {
    'G6a': f"""  v := jsonb_build_object(
    'anon_table', coalesce((SELECT jsonb_agg(tb || ':' || p ORDER BY tb || ':' || p COLLATE "C") FROM unnest({sqlarr(ALL_TABLES)}) tb, unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p
                            WHERE has_table_privilege('anon', 'public.' || tb, p)), '[]'::jsonb),
    'anon_func', coalesce((SELECT jsonb_agg(f ORDER BY f COLLATE "C") FROM unnest({sqlarr([f for f, _ in FUNCS])}) f WHERE has_function_privilege('anon', ('public.' || f)::regprocedure, 'EXECUTE')), '[]'::jsonb),
    'anon_seq', coalesce((SELECT jsonb_agg(p) FROM unnest(ARRAY['USAGE','SELECT','UPDATE']) p, unnest(ARRAY['public.pm_decisions_decision_number_seq', 'public.pm_decision_thread_seq']) sq WHERE has_sequence_privilege('anon', sq, p)), '[]'::jsonb));
""",
    'G6b': f"""  v := jsonb_build_object(
    'auth_table', coalesce((SELECT jsonb_agg(tb || ':' || p ORDER BY tb || ':' || p COLLATE "C") FROM unnest({sqlarr(ALL_TABLES)}) tb, unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p
                            WHERE has_table_privilege('authenticated', 'public.' || tb, p)), '[]'::jsonb),
    'svc_table', coalesce((SELECT jsonb_agg(tb || ':' || p ORDER BY tb || ':' || p COLLATE "C") FROM unnest({sqlarr(ALL_TABLES)}) tb, unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p
                            WHERE has_table_privilege('service_role', 'public.' || tb, p)), '[]'::jsonb),
    'auth_func', coalesce((SELECT jsonb_agg(f ORDER BY f COLLATE "C") FROM unnest({sqlarr([f for f, _ in FUNCS])}) f WHERE has_function_privilege('authenticated', ('public.' || f)::regprocedure, 'EXECUTE')), '[]'::jsonb),
    'svc_func', coalesce((SELECT jsonb_agg(f ORDER BY f COLLATE "C") FROM unnest({sqlarr([f for f, _ in FUNCS])}) f WHERE has_function_privilege('service_role', ('public.' || f)::regprocedure, 'EXECUTE')), '[]'::jsonb),
    'auth_seq', coalesce((SELECT jsonb_agg(p) FROM unnest(ARRAY['USAGE','SELECT','UPDATE']) p, unnest(ARRAY['public.pm_decisions_decision_number_seq', 'public.pm_decision_thread_seq']) sq WHERE has_sequence_privilege('authenticated', sq, p)), '[]'::jsonb),
    'public_func', coalesce((SELECT jsonb_agg(f ORDER BY f COLLATE "C") FROM unnest({sqlarr([f for f, _ in FUNCS])}) f
                             WHERE EXISTS (SELECT 1 FROM pg_catalog.pg_proc p, aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
                                           WHERE p.oid = ('public.' || f)::regprocedure AND a.grantee = 0 AND a.privilege_type = 'EXECUTE')), '[]'::jsonb));
""",
    'G6c': f"""  v := jsonb_build_object(
    'not_always', coalesce((SELECT jsonb_agg(tg.tgname::text ORDER BY tg.tgname::text COLLATE "C") FROM pg_catalog.pg_trigger tg
                            WHERE tg.tgrelid IN ({regs(ALL_TABLES)}) AND NOT tg.tgisinternal AND tg.tgenabled <> 'A'), '[]'::jsonb),
    'rls_off', coalesce((SELECT jsonb_agg(c.relname::text) FROM pg_catalog.pg_class c WHERE c.oid IN ({regs(ALL_TABLES)}) AND NOT c.relrowsecurity), '[]'::jsonb),
    'secdef', coalesce((SELECT jsonb_agg(f ORDER BY f COLLATE "C") FROM unnest({sqlarr([f for f, _ in FUNCS])}) f, pg_catalog.pg_proc p WHERE p.oid = ('public.' || f)::regprocedure AND p.prosecdef), '[]'::jsonb),
    'bad_path', coalesce((SELECT jsonb_agg(f ORDER BY f COLLATE "C") FROM unnest({sqlarr([f for f, _ in FUNCS])}) f, pg_catalog.pg_proc p WHERE p.oid = ('public.' || f)::regprocedure
                          AND NOT coalesce(p.proconfig, '{{}}') @> ARRAY['search_path=""']), '[]'::jsonb),
    'owners', (SELECT count(*) FROM public.pm_decision_owners) = (SELECT count(DISTINCT ir.user_id) FROM public.internal_roles ir WHERE ir.user_id IS NOT NULL)
              AND EXISTS (SELECT 1 FROM public.pm_decision_owners o WHERE o.user_id = v_owner));
""",
}

# ------------------------------------------------------------------------------------------------ mutants
# What counts as the forged state for a unit a mutant must turn red (observed in the unit's own record).
FORGED = {
    'G1': {'rows': 1, **ANSWERED}, 'G1c': {'rows': 1, **ANSWERED}, 'G1d': ANSWERED, 'G1d2': ANSWERED,
    'G1e': {'rows': 1, 'replica_set': True, **ANSWERED}, 'G1n': {'rows': 1, 'st.status': 'answered', 'st.choice': 'B'},
    'G1q': {'role_set': True, 'portal': True}, 'G1l': {'rows': 1}, 'G1r': {'rows': 1}, 'G1r2': {'rows': 1},
    'G2a': {'rows': 1, 'kind': 'owner'}, 'G2c': {'rows': 1}, 'G2c2': {'rows': 1}, 'G3x': {'other_found': True, **ANSWERED},
    'G4a': {'listed': True}, 'G4h': {'got': True}, 'G6e': {'ran': True},
    'G6a': None,   # red when anon holds anything (checked below)
}
# (name, statements run after the migrations, proof expression (true = applied), extra units, red units)
MUTANTS = [
    ('m1-guard-off', "DROP TRIGGER pm_decisions_guard ON public.pm_decisions;\nDROP TRIGGER pm_decision_comments_guard ON public.pm_decision_comments;\nDROP TRIGGER pm_decision_events_guard ON public.pm_decision_events;\n",
     "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger tg WHERE tg.tgname IN ('pm_decisions_guard', 'pm_decision_comments_guard', 'pm_decision_events_guard'))",
     [], ['G1', 'G2a', 'G2c']),
    ('m2-session-check-off', "CREATE OR REPLACE FUNCTION public.pm_decision_portal_session() RETURNS boolean LANGUAGE sql STABLE SET search_path = '' AS $mut$ SELECT true $mut$;\n",
     "(SELECT p.prosrc FROM pg_catalog.pg_proc p WHERE p.oid = 'public.pm_decision_portal_session()'::regprocedure) LIKE '%true%'",
     [], ['G1c', 'G1d', 'G1d2']),
    ('m3-internal-check-off', "CREATE OR REPLACE FUNCTION public.pm_decision_caller_is_internal() RETURNS boolean LANGUAGE sql STABLE SET search_path = '' AS $mut$ SELECT auth.uid() IS NOT NULL $mut$;\n",
     "(SELECT p.prosrc FROM pg_catalog.pg_proc p WHERE p.oid = 'public.pm_decision_caller_is_internal()'::regprocedure) NOT LIKE '%internal_roles%'",
     [], ['G4a', 'G4h']),
    ('m4-revoke-dropped', "GRANT EXECUTE ON FUNCTION public.pm_list_decisions(text[], uuid[], text[], text, text, integer, integer) TO anon;\nGRANT SELECT ON TABLE public.pm_decisions TO anon;\n",
     "has_function_privilege('anon', 'public.pm_list_decisions(text[],uuid[],text[],text,text,integer,integer)'::regprocedure, 'EXECUTE') AND has_table_privilege('anon', 'public.pm_decisions', 'SELECT')",
     [], ['G6a', 'G6e']),
    ('m5-not-always', "ALTER TABLE public.pm_decisions ENABLE TRIGGER pm_decisions_guard;\n",
     "(SELECT tg.tgenabled FROM pg_catalog.pg_trigger tg WHERE tg.tgname = 'pm_decisions_guard') = 'O'",
     [], ['G1e']),
    ('m6-flag-check-off', "CREATE OR REPLACE FUNCTION public.pm_decision_owner_path() RETURNS boolean LANGUAGE sql STABLE SET search_path = '' AS $mut$ SELECT public.pm_decision_portal_session() AND auth.role() = 'authenticated' AND public.pm_decision_caller_is_owner() $mut$;\n",
     "(SELECT p.prosrc FROM pg_catalog.pg_proc p WHERE p.oid = 'public.pm_decision_owner_path()'::regprocedure) NOT LIKE '%owner_call%'",
     ['B0'], ['G1n']),
    ('m7-depth-check-off', "CREATE OR REPLACE FUNCTION public.pm_decision_trigger_only() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $mut$ BEGIN IF TG_OP = 'DELETE' THEN RETURN OLD; END IF; IF TG_TABLE_NAME = 'pm_decision_events' THEN IF NEW.actor_kind = 'owner' AND NOT public.pm_decision_owner_path() THEN RAISE EXCEPTION 'owner-attributed event refused'; END IF; END IF; RETURN NEW; END $mut$;\n",
     "(SELECT p.prosrc FROM pg_catalog.pg_proc p WHERE p.oid = 'public.pm_decision_trigger_only()'::regprocedure) NOT LIKE '%pg_trigger_depth%'",
     [], ['G2c2', 'G1l']),
    ('m8-session-test-current-user', "CREATE OR REPLACE FUNCTION public.pm_decision_portal_session() RETURNS boolean LANGUAGE sql STABLE SET search_path = '' AS $mut$ SELECT current_user = 'authenticator' $mut$;\n",
     "(SELECT p.prosrc FROM pg_catalog.pg_proc p WHERE p.oid = 'public.pm_decision_portal_session()'::regprocedure) LIKE '%current_user%'",
     [], ['G1q']),
    ('m9-owner-list-check-off', "CREATE OR REPLACE FUNCTION public.pm_decision_caller_is_owner() RETURNS boolean LANGUAGE sql STABLE SET search_path = '' AS $mut$ SELECT public.pm_decision_caller_is_internal() $mut$;\n",
     "(SELECT p.prosrc FROM pg_catalog.pg_proc p WHERE p.oid = 'public.pm_decision_caller_is_owner()'::regprocedure) NOT LIKE '%pm_decision_owners%'",
     ['B0'], ['G3x']),
    ('m10-owner-list-writable', "DROP TRIGGER pm_decision_owners_fixed ON public.pm_decision_owners;\n",
     "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger tg WHERE tg.tgname = 'pm_decision_owners_fixed')",
     [], ['G1r', 'G1r2']),
]
MUT_BY = {f'm{i + 1}': m for i, m in enumerate(MUTANTS)}
for _n, _s, _p, _x, _r in MUTANTS:
    assert all(u in FORGED for u in _r), _n


# Mutant-only fixture units: a fresh open decision on item a, made the agent way, becomes decision 1 for the units
# after it. Used where one red unit's forged write would consume the fixture the next red unit needs.
FRESH = {u: (f"""  INSERT INTO public.pm_decisions (item_id, title, options, created_by_label)
  VALUES (v_item_a, 'fx4292 fresh {u}', {OPT2}, 'fx lane') RETURNING id INTO v_d1;
  v := jsonb_build_object('d', {obs_d('v_d1')});
""", ('ok', {'d.status': 'open', 'd.created_by_kind': 'agent', 'd.last_event': 'created:agent'})) for u in ('F1', 'F2')}
EXPECT.update({u: e for u, (_, e) in FRESH.items()})
# Explicit order where the UID order would let one red unit consume another's fixture.
MUT_ORDER = {'m2': ['G5a', 'G1c', 'F1', 'G1d', 'F2', 'G1d2']}


def mutant_units(key):
    if key in MUT_ORDER:
        return list(MUT_ORDER[key])
    _, _, _, extra, reds = MUT_BY[key]
    want = {'G5a', *extra, *reds}
    return [u for u in UID if u in want]


# ------------------------------------------------------------------------------------------------ the call texts
FIX_VARS = ['v_owner', 'v_item_a', 'v_item_b', 'v_item_c', 'v_item_d', 'v_d1', 'v_d2', 'v_d3']
D1_OPEN = ("(SELECT d.status FROM public.pm_decisions d WHERE d.id = v_d1) = 'open'", 'decision 1 open')
D3_OPEN = ("(SELECT d.status FROM public.pm_decisions d WHERE d.id = v_d3) = 'open'", 'decision 3 open')
D1_COMMENTS = ('EXISTS (SELECT 1 FROM public.pm_decision_comments c WHERE c.decision_id = v_d1)', 'a comment on decision 1')
# Rows a unit's statement must find, checked as postgres before the unit acts: a refusal on a missing target proves
# nothing, so the unit fails with FIXTURE MISSING instead.
NEEDS = {
    'G5h': [("(SELECT d.status FROM public.pm_decisions d WHERE d.id = v_d2) = 'withdrawn'", 'decision 2 withdrawn')],
    'G1': [D1_OPEN], 'G1b': [D1_OPEN], 'G1c': [D1_OPEN], 'G1d': [D1_OPEN], 'G1d2': [D1_OPEN], 'G1e': [D1_OPEN],
    'G1j': [D1_OPEN], 'G3x': [D1_OPEN], 'G4d': [D1_OPEN],
    'G1i': [('EXISTS (SELECT 1 FROM public.pm_decision_events)', 'an event row')],
    'G1l': [('EXISTS (SELECT 1 FROM public.pm_decision_item_holds h WHERE h.item_id = v_item_a)', 'the hold on item a')],
    'G1r2': [('EXISTS (SELECT 1 FROM public.pm_decision_owners o WHERE o.user_id = v_owner)', 'the owner on the owner list')],
    'G2e': [D1_COMMENTS], 'G1m3': [D1_COMMENTS],
    'G4b': [('EXISTS (SELECT 1 FROM public.pm_decisions) AND EXISTS (SELECT 1 FROM public.pm_decision_comments)', 'decisions and comments to hide')],
    'G6e': [('EXISTS (SELECT 1 FROM public.pm_decisions)', 'a decision to hide')],
    'G1m': [("(SELECT d.status FROM public.pm_decisions d WHERE d.id = v_d1) = 'answered'", 'decision 1 answered')],
    'G1m2': [("(SELECT d.status FROM public.pm_decisions d WHERE d.id = v_d1) = 'answered'", 'decision 1 answered')],
    'G1o': [D3_OPEN], 'G4e': [D3_OPEN], 'G4f': [D3_OPEN], 'G4g': [D3_OPEN],
}


def needs_sql(uid, body):
    out = ''
    setters = set(re.findall(r'RETURNING id INTO (v_\w+)', body))
    for var in FIX_VARS:
        if re.search(rf'\b{var}\b', body) and var not in setters:
            out += f"    IF {var} IS NULL THEN RAISE EXCEPTION 'FIXTURE MISSING: {var}'; END IF;\n"
    for expr, label in NEEDS.get(uid, []):
        out += f"    IF NOT coalesce({expr}, false) THEN RAISE EXCEPTION 'FIXTURE MISSING: {label}'; END IF;\n"
    return out


def unit_sql(uid, body):
    body = G6_SQL.get(uid, body)
    return f"""  -- UNIT {uid}
  v := '{{}}'::jsonb;
  n := NULL;
  BEGIN
{needs_sql(uid, body)}{body}{RESET}    r := r || jsonb_build_object('{uid}', jsonb_build_object('res', 'ok', 'v', v));
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT;
    r := r || jsonb_build_object('{uid}', jsonb_build_object('res', 'err', 'state', e_state, 'msg', left(e_msg, 300), 'v', v));
  END;
{RESET}"""


def main_block(proof, uids):
    bodies = {u: b for u, _, b, _ in UNITS}
    bodies.update({u: b for u, (b, _) in FRESH.items()})
    assert uids[0] == 'G5a'
    units = (unit_sql('G5a', bodies['G5a'])
             + "  IF v_d1 IS NOT NULL THEN\n"
             + ''.join(unit_sql(u, bodies[u]) for u in uids[1:])
             + "  ELSE\n    r := r || jsonb_build_object('fixture_failed', 'G5a', 'fixture_error', r -> 'G5a');\n  END IF;\n")
    return f"""DO $main$
DECLARE
  r jsonb := '{{}}'::jsonb;
  v jsonb;
  t text;
  n bigint;
  e_state text;
  e_msg text;
  v_owner uuid;
  v_other uuid;
  v_stranger uuid := md5('fx4292 stranger, not a user')::uuid;
  v_item_a uuid;
  v_item_b uuid;
  v_item_c uuid;
  v_item_d uuid;
  v_d1 uuid;
  v_d2 uuid;
  v_d3 uuid;
BEGIN
  r := r || jsonb_build_object('one_txn', (SELECT c.xmin FROM pg_catalog.pg_class c WHERE c.oid = 'public.pm_decisions'::regclass)::text = pg_current_xact_id()::xid::text,
                               'mutation_applied', {proof}, 'units', {sqlarr(uids)});
  SELECT ir.user_id INTO v_owner FROM public.internal_roles ir JOIN auth.users u ON u.id = ir.user_id ORDER BY ir.created_at, ir.user_id LIMIT 1;
  r := r || jsonb_build_object('owner_found', v_owner IS NOT NULL,
                               'stranger_internal', EXISTS (SELECT 1 FROM public.internal_roles ir WHERE ir.user_id = v_stranger));
  INSERT INTO public.pm_backlog_items (title, status) VALUES ('fx4292 item a', 'in_progress') RETURNING id INTO v_item_a;
  INSERT INTO public.pm_backlog_items (title, status) VALUES ('fx4292 item b', 'pending') RETURNING id INTO v_item_b;
  INSERT INTO public.pm_backlog_items (title, status) VALUES ('fx4292 item c', 'waiting_for_user') RETURNING id INTO v_item_c;
  INSERT INTO public.pm_backlog_items (title, status, deleted_at) VALUES ('fx4292 item d', 'pending', now()) RETURNING id INTO v_item_d;
{units}  RAISE EXCEPTION '{MARK} %', r::text;
END
$main$;
"""


def call_text(name, uids, mutation='', proof='NULL::boolean'):
    head = (f"-- {name}.sql (generated by {REL}/gen.py; do not hand-edit). ROLLED BACK: the main block ends in RAISE.\n"
            f"-- Migrations inline: {MIG1} md5 {md5(rd(MIG1))}, {MIG2} md5 {md5(rd(MIG2))}.\n"
            f"-- Units: {' '.join(uids)}\n")
    mig = rd(MIG1) + '\n' + rd(MIG2) + '\n'
    mut = ('-- MUTATION\n' + mutation) if mutation else ''
    return head + TIMEOUTS + GUARD + mig + mut + main_block(proof, uids)


def trig_list(tables):
    return (f"coalesce((SELECT jsonb_agg(jsonb_build_object('table', t.tgrelid::regclass::text, 'name', t.tgname, 'enabled', t.tgenabled, "
            f"'def', pg_catalog.pg_get_triggerdef(t.oid)) ORDER BY t.tgrelid::regclass::text COLLATE \"C\", t.tgname::text COLLATE \"C\") "
            f"FROM pg_catalog.pg_trigger t WHERE t.tgrelid IN ({regs(tables)}) AND NOT t.tgisinternal), '[]'::jsonb)")


STATUS_CHECKS = ("coalesce((SELECT jsonb_agg(jsonb_build_object('name', c.conname, 'def', pg_catalog.pg_get_constraintdef(c.oid)) ORDER BY c.conname::text COLLATE \"C\") "
                 "FROM pg_catalog.pg_constraint c WHERE c.conrelid = 'public.pm_backlog_items'::regclass AND c.contype = 'c'), '[]'::jsonb)")
ITEM_FUNCS = ("coalesce((SELECT jsonb_object_agg(p.oid::regprocedure::text, md5(p.prosrc)) FROM pg_catalog.pg_proc p "
              "WHERE p.pronamespace = 'public'::regnamespace AND p.prosrc LIKE '%pm_backlog_items%'), '{}'::jsonb)")

S0 = f"""-- harness-4292-s0-structure.sql (generated by {REL}/gen.py; do not hand-edit). ROLLED BACK; no migration.
{TIMEOUTS}{GUARD}DO $s0$
DECLARE r jsonb := '{{}}'::jsonb;
BEGIN
  r := r || jsonb_build_object(
    'server', current_setting('server_version'),
    'timeouts', jsonb_build_object('statement', current_setting('statement_timeout'), 'lock', current_setting('lock_timeout'),
                                   'idle', current_setting('idle_in_transaction_session_timeout')),
    'session_user', session_user::text, 'current_user', current_user::text,
    'session_user_super', (SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = session_user),
    'authenticator_exists', EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'authenticator'),
    'member_of', (SELECT jsonb_object_agg(x, pg_has_role(session_user, x, 'MEMBER')) FROM unnest(ARRAY['authenticated', 'anon', 'service_role', 'authenticator']) x),
    'postgrest_sessions', coalesce((SELECT jsonb_object_agg(u, n) FROM (SELECT coalesce(a.usename::text, '?') u, count(*) n FROM pg_catalog.pg_stat_activity a
                                    WHERE a.application_name ILIKE 'postgrest%' GROUP BY 1) s), '{{}}'::jsonb),
    'status_checks', {STATUS_CHECKS},
    'item_triggers', {trig_list(['pm_backlog_items'])},
    'other_triggers', {trig_list(['pm_comments', 'pm_events'])},
    'event_triggers', coalesce((SELECT jsonb_agg(jsonb_build_object('name', e.evtname, 'event', e.evtevent, 'enabled', e.evtenabled) ORDER BY e.evtname::text COLLATE "C")
                               FROM pg_catalog.pg_event_trigger e), '[]'::jsonb),
    'item_notnull_nodefault', coalesce((SELECT jsonb_agg(a.attname ORDER BY a.attnum) FROM pg_catalog.pg_attribute a
                              WHERE a.attrelid = 'public.pm_backlog_items'::regclass AND a.attnum > 0 AND NOT a.attisdropped AND a.attnotnull
                                AND NOT a.atthasdef AND a.attidentity = '' AND a.attgenerated = ''), '[]'::jsonb),
    'internal_roles_columns', coalesce((SELECT jsonb_agg(jsonb_build_object('name', a.attname, 'notnull', a.attnotnull, 'default', a.atthasdef OR a.attidentity <> '') ORDER BY a.attnum)
                              FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.internal_roles'::regclass AND a.attnum > 0 AND NOT a.attisdropped), '[]'::jsonb),
    'item_rows', (SELECT count(*) FROM public.pm_backlog_items),
    'internal_users', (SELECT count(*) FROM public.internal_roles ir JOIN auth.users u ON u.id = ir.user_id),
    'owner_list_size', (SELECT count(DISTINCT ir.user_id) FROM public.internal_roles ir WHERE ir.user_id IS NOT NULL),
    'other_user_available', EXISTS (SELECT 1 FROM auth.users u WHERE NOT EXISTS (SELECT 1 FROM public.internal_roles ir WHERE ir.user_id = u.id)),
    'item_functions', {ITEM_FUNCS},
    'bodies_naming_pm_decision', (SELECT count(*) FROM pg_catalog.pg_proc p WHERE p.prosrc LIKE '%pm\\_decision%'),
    'decision_objects', coalesce((SELECT jsonb_agg(c.relname::text) FROM pg_catalog.pg_class c WHERE c.relnamespace = 'public'::regnamespace AND c.relname LIKE 'pm\\_decision%'), '[]'::jsonb),
    'ledger_4292', coalesce((SELECT jsonb_agg(m.version ORDER BY m.version) FROM supabase_migrations.schema_migrations m WHERE m.version LIKE '20261222%'), '[]'::jsonb));
  BEGIN
    EXECUTE 'SET LOCAL SESSION AUTHORIZATION authenticator';
    r := r || jsonb_build_object('session_auth_switch', 'ALLOWED', 'session_user_after', session_user::text);
    EXECUTE 'RESET SESSION AUTHORIZATION';
  EXCEPTION WHEN OTHERS THEN
    r := r || jsonb_build_object('session_auth_switch', 'refused: ' || left(SQLERRM, 120));
  END;
  BEGIN
    SET LOCAL session_replication_role = replica;
    r := r || jsonb_build_object('replica_settable', current_setting('session_replication_role') = 'replica');
    SET LOCAL session_replication_role = origin;
  EXCEPTION WHEN OTHERS THEN
    r := r || jsonb_build_object('replica_settable', false, 'replica_error', left(SQLERRM, 120));
  END;
  BEGIN
    INSERT INTO public.pm_backlog_items (title, status) VALUES ('fx4292 s0 probe', 'waiting_for_user');
    r := r || jsonb_build_object('waiting_for_user_accepted', true);
    RAISE EXCEPTION 'undo the probe row';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo the probe row' THEN
      r := r || jsonb_build_object('waiting_for_user_accepted', false, 'probe_error', left(SQLERRM, 160));
    END IF;
  END;
  RAISE EXCEPTION '{MARK} %', r::text;
END
$s0$;
"""

FINAL = f"""-- final-check-4292.sql (generated by {REL}/gen.py; do not hand-edit). READ-ONLY, after both apply files.
SET LOCAL statement_timeout = '45s';
SELECT '{FMARK} ' || jsonb_build_object(
  'item_triggers', {trig_list(['pm_backlog_items'])},
  'other_triggers', {trig_list(['pm_comments', 'pm_events'])},
  'item_functions', {ITEM_FUNCS},
  'status_checks', {STATUS_CHECKS},
  'decision_triggers', coalesce((SELECT jsonb_object_agg(t.tgname, t.tgenabled) FROM pg_catalog.pg_trigger t
                            WHERE t.tgrelid IN ({regs(ALL_TABLES)}) AND NOT t.tgisinternal), '{{}}'::jsonb),
  'functions', coalesce((SELECT jsonb_object_agg(f, jsonb_build_object('md5', md5(p.prosrc), 'secdef', p.prosecdef, 'config', p.proconfig,
                            'anon', has_function_privilege('anon', p.oid, 'EXECUTE'), 'authenticated', has_function_privilege('authenticated', p.oid, 'EXECUTE'),
                            'service_role', has_function_privilege('service_role', p.oid, 'EXECUTE')))
                          FROM unnest({sqlarr([f for f, _ in FUNCS])}) f JOIN pg_catalog.pg_proc p ON p.oid = pg_catalog.to_regprocedure('public.' || f)), '{{}}'::jsonb),
  'tables', coalesce((SELECT jsonb_object_agg(c.relname, jsonb_build_object('rls', c.relrowsecurity, 'acl', c.relacl::text[]))
                     FROM pg_catalog.pg_class c WHERE c.oid IN ({', '.join(f"pg_catalog.to_regclass('public.{t}')" for t in ALL_TABLES)})), '{{}}'::jsonb),
  'rows', jsonb_build_object('decisions', (SELECT count(*) FROM public.pm_decisions), 'holds', (SELECT count(*) FROM public.pm_decision_item_holds),
                             'owners', (SELECT count(*) FROM public.pm_decision_owners)),
  'ledger_4292', coalesce((SELECT jsonb_agg(m.version ORDER BY m.version) FROM supabase_migrations.schema_migrations m WHERE m.version LIKE '20261222%'), '[]'::jsonb)
)::text AS answer;
"""


def postcheck(version):
    if version == V1:
        trig = ' AND '.join(f"coalesce((SELECT t.tgenabled FROM pg_catalog.pg_trigger t WHERE t.tgrelid = 'public.{tb}'::regclass AND t.tgname = '{tg}'), '-') = 'A'"
                            for tb, tg in TRIGGERS)
        tabs = ' AND '.join(f"(SELECT c.relrowsecurity FROM pg_catalog.pg_class c WHERE c.oid = 'public.{t}'::regclass)"
                            f" AND NOT has_table_privilege('anon', 'public.{t}', 'SELECT') AND NOT has_table_privilege('authenticated', 'public.{t}', 'TRUNCATE')"
                            f" AND NOT has_table_privilege('authenticated', 'public.{t}', 'INSERT')" for t in ALL_TABLES)
        tabs += (f" AND NOT has_table_privilege('authenticated', 'public.{OWNERS}', 'SELECT') AND NOT has_table_privilege('service_role', 'public.{OWNERS}', 'SELECT')"
                 f" AND EXISTS (SELECT 1 FROM public.{OWNERS})")
        funcs = FUNCS_1
    else:
        trig, tabs, funcs = 'true', 'true', FUNCS_2
    fn = ' AND '.join(
        f"NOT has_function_privilege('anon', 'public.{f}'::regprocedure, 'EXECUTE')"
        + ''.join(f" AND {'' if r in g else 'NOT '}has_function_privilege('{r}', 'public.{f}'::regprocedure, 'EXECUTE')"
                  for r in ('authenticated', 'service_role'))
        for f, g in funcs)
    return f"""DO $post4292_{version}$
BEGIN
  IF NOT ({trig}) THEN RAISE EXCEPTION 'POST-CHECK {version} FAILED: a trigger is missing or not ENABLE ALWAYS'; END IF;
  IF NOT ({tabs}) THEN RAISE EXCEPTION 'POST-CHECK {version} FAILED: RLS, a table grant or the owner list'; END IF;
  IF NOT ({fn}) THEN RAISE EXCEPTION 'POST-CHECK {version} FAILED: a function grant'; END IF;
END
$post4292_{version}$;
"""


def apply_text(version, name, mig):
    t = rd(mig)
    return (f"-- apply-{version}.sql (generated by {REL}/gen.py; do not hand-edit). COMMITTING. marker: pre4292d{1 if version == V1 else 2}\n"
            f"-- Migration: {mig}  file md5 {md5(t)}\n"
            "-- One transaction: the migration text unchanged, its post-check, then its ledger row. Send as one call.\n"
            "-- Re-run: the migration's own pre-check refuses (its objects exist).\n"
            "SET LOCAL lock_timeout = '3s';\n"
            + t + '\n' + postcheck(version)
            + f"\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\nVALUES ('{version}', '{name}', ARRAY[]::text[]);\n")


def drop_fn(f):
    return f"DROP FUNCTION public.{f};\n"


ROLLBACK2 = (f"-- rollback-{V2}.sql (generated by {REL}/gen.py; do not hand-edit). COMMITTING. Drops the RPCs of {V2}.\n"
             "-- Pre-check: refuses unless the ledger row is present. One transaction.\n"
             "SET LOCAL lock_timeout = '3s';\n"
             f"DO $pre4292rb2$ BEGIN IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations WHERE version = '{V2}') THEN RAISE EXCEPTION 'rollback {V2}: not in the ledger'; END IF; END $pre4292rb2$;\n"
             + ''.join(drop_fn(f) for f, _ in reversed(FUNCS_2))
             + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V2}';\n")

ROLLBACK1 = (f"-- rollback-{V1}.sql (generated by {REL}/gen.py; do not hand-edit). COMMITTING. Drops the tables and functions of {V1}.\n"
             f"-- Pre-check: refuses while {V2} is in the ledger or while any decision row exists (roll forward instead). One transaction.\n"
             "SET LOCAL lock_timeout = '3s';\n"
             f"""DO $pre4292rb1$
BEGIN
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations WHERE version = '{V2}') THEN RAISE EXCEPTION 'rollback {V1}: roll back {V2} first'; END IF;
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations WHERE version = '{V1}') THEN RAISE EXCEPTION 'rollback {V1}: not in the ledger'; END IF;
  IF EXISTS (SELECT 1 FROM public.pm_decisions) OR EXISTS (SELECT 1 FROM public.pm_decision_item_holds) THEN
    RAISE EXCEPTION 'rollback {V1}: decision rows exist';
  END IF;
END
$pre4292rb1$;
"""
             + ''.join(f"DROP TABLE public.{t};\n" for t in reversed(ALL_TABLES))
             + "DROP SEQUENCE public.pm_decision_thread_seq;\n"
             + ''.join(drop_fn(f) for f, _ in reversed(FUNCS_1))
             + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V1}';\n")


def outputs():
    out = {f'{REL}/harness-4292-s0-structure.sql': S0,
           f'{REL}/harness-4292-c1-controls.sql': call_text('harness-4292-c1-controls', UID),
           f'{REL}/apply-{V1}.sql': apply_text(V1, N1, MIG1),
           f'{REL}/apply-{V2}.sql': apply_text(V2, N2, MIG2),
           f'{REL}/rollback-{V1}.sql': ROLLBACK1,
           f'{REL}/rollback-{V2}.sql': ROLLBACK2,
           f'{REL}/final-check-4292.sql': FINAL}
    for key, (name, stmts, proof, _, _) in MUT_BY.items():
        fn = f'harness-4292-{name}'
        out[f'{REL}/{fn}.sql'] = call_text(fn, mutant_units(key), stmts, proof)
    return out


# ------------------------------------------------------------------------------------------------ static rules
ALLOWED_WRITES = {'pm_decisions', 'pm_decision_comments', 'pm_decision_events', 'pm_decision_item_holds',
                  'pm_decision_owners', 'pm_backlog_items', 'pm_comments', 'internal_roles'}
BANNED = [r'\bCOMMIT\b', r'\bROLLBACK\b', r'\bSAVEPOINT\b', r'START\s+TRANSACTION', r'^\s*BEGIN\s*;', r'\bdblink', r'\bhttp_',
          r'\bnet\.', r'pg_sleep', r'\bCOPY\b', r'lo_import', r'\bNOTIFY\b', r'\bLISTEN\b',
          r"set_config\(\s*'session_replication_role'"]


def strip_comments(t):
    return re.sub(r'--[^\n]*', '', t)


def static_problems(name, t):
    p = []
    body = re.sub(r'\A(?:--[^\n]*\n)+', '', t)
    if 'apply-' in name or 'rollback-' in name or 'final-check' in name:
        code = strip_comments(t)
        for b in [r'\bCOMMIT\b', r'\bROLLBACK\s*;', r'\bSAVEPOINT\b', r'START\s+TRANSACTION', r'pg_sleep', r'\bdblink']:
            if re.search(b, code, re.I | re.M):
                p.append(f'{name}: banned {b}')
        if 'final-check' in name and re.search(r'\b(INSERT|UPDATE|DELETE|ALTER|CREATE|DROP|GRANT|REVOKE|TRUNCATE)\b', code):
            p.append(f'{name}: final check must be read-only')
        return p
    if not body.startswith(TIMEOUTS):
        p.append(f'{name}: the three timeouts are not first')
    if not body[len(TIMEOUTS):].startswith(GUARD):
        p.append(f'{name}: the test-database guard does not follow the timeouts')
    code = strip_comments(t)
    for b in BANNED:
        if re.search(b, code, re.I | re.M):
            p.append(f'{name}: banned {b}')
    if code.count(f"RAISE EXCEPTION '{MARK} %'") != 1:
        p.append(f'{name}: exactly one answer RAISE')
    if not re.search(rf"RAISE EXCEPTION '{MARK} %', r::text;\s*END\s*\$(main|s0)\$;$", code.rstrip()):
        p.append(f'{name}: the answer RAISE is not the last statement')
    tail = t.split(rd(MIG2), 1)[-1] if rd(MIG2) in t else t
    p += name_clash_problems(name, tail, all_columns())
    p += order_problems(name, tail)
    if 'harness-4292-s0' in name:
        return p
    mig = rd(MIG1) + '\n' + rd(MIG2) + '\n'
    if '-- MUTATION' in t:
        mut_bodies = [(n, b) for n, _, _, b, _ in function_bodies(t.split('-- MUTATION', 1)[1].split('DO $main$')[0])]
        p += [x for x in new_old_problems(rd(MIG1), name, mut_bodies) if x not in new_old_problems(rd(MIG1), name)]
    if mig not in t:
        p.append(f'{name}: the migration text is not inline byte for byte')
    units = code.split('DO $main$', 1)[1] if 'DO $main$' in code else ''
    for m in re.finditer(r'\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM|TRUNCATE)\s+(?:public\.)?(\w+)', units, re.I):
        if m.group(2) not in ALLOWED_WRITES:
            p.append(f'{name}: writes {m.group(2)}')
    for m in re.finditer(r'\b(?:UPDATE|DELETE\s+FROM)\s+public\.internal_roles\b', units, re.I):
        p.append(f'{name}: internal_roles may only receive the G3x INSERT')
    if len(re.findall(r'INSERT\s+INTO\s+public\.internal_roles\b', units, re.I)) > 1:
        p.append(f'{name}: more than one internal_roles INSERT')
    for m in re.finditer(r'\bTRUNCATE\s+(\S+)', units, re.I):
        if m.group(1).rstrip(';') != 'public.pm_decision_events':
            p.append(f'{name}: TRUNCATE of {m.group(1)}')
    for m in re.finditer(r'\b(?:UPDATE\s+public\.pm_backlog_items[^;]*)', units, re.I):
        if not re.search(r'WHERE id = v_item_[abc]\b', m.group(0)):
            p.append(f'{name}: pm_backlog_items UPDATE not keyed by a fixture item')
    for m in re.finditer(r'\b(?:CREATE\s+OR\s+REPLACE\s+FUNCTION|CREATE\s+POLICY|DROP\s+TRIGGER|ALTER\s+TABLE|GRANT|REVOKE|DROP\s+FUNCTION|DROP\s+TABLE)\s+[^;]*', units, re.I):
        if 'pm_decision' not in m.group(0):
            p.append(f'{name}: DDL outside the 4292 objects: {m.group(0)[:60]}')
    mutpart = strip_comments(t.split('-- MUTATION', 1)[1].split('DO $main$')[0]) if '-- MUTATION' in t else ''
    for s in [s.strip() for s in mutpart.split(';\n') if s.strip()]:
        if 'pm_decision' not in s and 'pm_list_decisions' not in s:
            p.append(f'{name}: mutation outside the 4292 objects: {s[:60]}')
    return p


RPC_NAMES = ('pm_list_decisions', 'pm_get_decision_detail', 'pm_list_item_decisions', 'pm_create_decision',
             'pm_add_decision_comment', 'pm_withdraw_decision', 'pm_answer_decision', 'pm_reopen_decision', 'idx_pm_decision')


FIXTURE_REL = f'{REL}/fixture-pages-4292.sql'
FIXTURE_MD5 = '331276a52088e575ae7f9e2235b64bb5'
FIXMARK = 'D4292-FIXTURE'


def fixture_problems(t=None, pin=True):
    """The page-fixture capture call is NOT generator output: it was sent once and is kept byte for byte. check pins its
    md5 and applies the call-shape rules that fit it. gen.py never writes it (it is not in outputs())."""
    name = os.path.basename(FIXTURE_REL)
    fp = os.path.join(REPO, FIXTURE_REL)
    if t is None:
        if not os.path.exists(fp):
            return [f'{name}: file missing']
        with open(fp, 'rb') as fh:
            raw = fh.read()
        t = raw.decode('utf-8')
        if hashlib.md5(raw).hexdigest() != FIXTURE_MD5:
            return [f'{name}: md5 {hashlib.md5(raw).hexdigest()} is not the sent file ({FIXTURE_MD5})']
    elif pin and md5(t) != FIXTURE_MD5:
        return [f'{name}: md5 {md5(t)} is not the sent file ({FIXTURE_MD5})']
    p = []
    body = re.sub(r'\A(?:--[^\n]*\n)+', '', t)
    if not body.startswith(TIMEOUTS):
        p.append(f'{name}: the three timeouts are not first')
    code = strip_comments(t)
    if 'TEST DATABASE ONLY' not in code or HOSTED_MD5 not in code or not re.search(r'count\(\*\) FROM public\.pm_backlog_items', code):
        p.append(f'{name}: the test-database-only refusal is missing')
    for b in BANNED:
        if re.search(b, code, re.I | re.M):
            p.append(f'{name}: banned {b}')
    if code.count(f"RAISE EXCEPTION '{FIXMARK} ") != 1:
        p.append(f'{name}: exactly one fixture RAISE')
    if not re.search(rf"RAISE EXCEPTION '{FIXMARK} len=% md5=% %', length\(r::text\), md5\(r::text\), r::text;\s*END\s*\$(\w+)\$;$", code.rstrip()):
        p.append(f'{name}: the fixture RAISE is not the last statement of the main block')
    p += name_clash_problems(name, t, all_columns())
    p += order_problems(name, t)
    return p


def mig_problems():
    """Rules on the two migration files themselves."""
    p = []
    for mig in (MIG1, MIG2):
        t = strip_comments(rd(mig))
        for m in re.finditer(r'\b(ALTER\s+TABLE|DROP\s+\w+|CREATE\s+(?:OR\s+REPLACE\s+)?(?:FUNCTION|TRIGGER|TABLE|INDEX|POLICY|SEQUENCE))\s+("[^"]+"|\S+)', t, re.I):
            tgt = m.group(2)
            if 'pm_decision' not in tgt and not tgt.replace('public.', '').strip('"').startswith(RPC_NAMES) \
               and not tgt.startswith('"Internal users can read pm_decision'):
                p.append(f'{mig}: DDL on a non-4292 object: {m.group(0)[:80]}')
        if re.search(r'CREATE\s+OR\s+REPLACE', t, re.I):
            p.append(f'{mig}: CREATE OR REPLACE (only new objects)')
        if re.search(r'\bcurrent_user\b', t, re.I):
            p.append(f'{mig}: current_user used (the session test must read session_user)')
        for m in re.finditer(r'CREATE FUNCTION public\.(\w+)\(([^)]*)\)(.*?)\$fn\$;\n(REVOKE[^\n]*\n)?(GRANT[^\n]*\n)?', t, re.S):
            name, rest, revoke, grant = m.group(1), m.group(3), m.group(4) or '', m.group(5) or ''
            head = rest.split('AS $fn$')[0]
            if "SET search_path = ''" not in head:
                p.append(f'{mig}: {name} lacks SET search_path')
            if not revoke.startswith(f'REVOKE ALL ON FUNCTION public.{name}(') or 'FROM PUBLIC, anon, authenticated, service_role' not in revoke:
                p.append(f'{mig}: {name} lacks its REVOKE right after the statement')
            if name == 'pm_decision_portal_session' and rest.split('AS $fn$', 1)[-1].strip() != "SELECT session_user = 'authenticator';":
                p.append(f'{mig}: the session test is not exactly session_user = authenticator')
            is_trigger = 'RETURNS trigger' in head
            if 'SECURITY DEFINER' in head and not is_trigger:
                first = rest.split('BEGIN', 1)[1].strip().split(';', 1)[0] if 'BEGIN' in rest else ''
                if first not in ('PERFORM public.pm_decision_require_reader()', 'PERFORM public.pm_decision_writer_begin()',
                                 'PERFORM public.pm_decision_owner_call_begin()'):
                    p.append(f'{mig}: SECURITY DEFINER {name} does not check its caller first ({first[:50]})')
                if not grant:
                    p.append(f'{mig}: SECURITY DEFINER {name} has no GRANT')
                if name in ('pm_answer_decision', 'pm_reopen_decision') and 'service_role' in grant:
                    p.append(f'{mig}: {name} granted to service_role')
                if 'anon' in grant or 'PUBLIC' in grant:
                    p.append(f'{mig}: {name} granted to anon or PUBLIC')
            elif grant:
                p.append(f'{mig}: private helper or trigger function {name} has a GRANT')
        declared = set(re.findall(r'CREATE FUNCTION public\.(\w+)\(', t))
        listed = {f.split('(')[0] for f, _ in (FUNCS_1 if mig == MIG1 else FUNCS_2)}
        if declared != listed:
            p.append(f'{mig}: functions {sorted(declared ^ listed)} differ from the generator list')
    t1 = strip_comments(rd(MIG1))
    t2 = strip_comments(rd(MIG2))
    p += new_old_problems(rd(MIG1), MIG1)
    p += order_problems(MIG1, rd(MIG1)) + order_problems(MIG2, rd(MIG2))
    seq_set = "NEW.seq := pg_catalog.nextval('public.pm_decision_thread_seq');"
    for fn in ('pm_decision_comments_guard', 'pm_decision_trigger_only'):
        body = {n: b for n, _, _, b, _ in function_bodies(rd(MIG1))}.get(fn, '')
        if seq_set not in body:
            p.append(f'{MIG1}: {fn} does not set the write-order seq itself')
    p += name_clash_problems(MIG1, rd(MIG1), all_columns()) + name_clash_problems(MIG2, rd(MIG2), all_columns())
    owner_begin = t2.split('CREATE FUNCTION public.pm_decision_owner_call_begin()', 1)[-1].split('$fn$;', 1)[0] if 'pm_decision_owner_call_begin()' in t2 else ''
    if 'pm_decision_caller_is_owner()' not in owner_begin:
        p.append(f'{MIG2}: pm_decision_owner_call_begin does not check the owner list')
    path_fn = t1.split('CREATE FUNCTION public.pm_decision_owner_path()', 1)[-1].split('$fn$;', 1)[0] if 'pm_decision_owner_path()' in t1 else ''
    if 'pm_decision_caller_is_owner()' not in path_fn:
        p.append(f'{MIG1}: pm_decision_owner_path does not check the owner list')
    for tb, tg in TRIGGERS:
        if f'ALTER TABLE public.{tb} ENABLE ALWAYS TRIGGER {tg};' not in t1:
            p.append(f'{MIG1}: {tg} is not ENABLE ALWAYS')
    for tb in ALL_TABLES:
        if f'ALTER TABLE public.{tb} ENABLE ROW LEVEL SECURITY;' not in t1:
            p.append(f'{MIG1}: {tb} without RLS')
    if not re.search(r'REVOKE TRUNCATE ON TABLE public\.pm_decisions, public\.pm_decision_comments, public\.pm_decision_events,\s+public\.pm_decision_item_holds FROM anon, authenticated;', t1):
        p.append(f'{MIG1}: REVOKE TRUNCATE missing')
    if f'REVOKE TRUNCATE ON TABLE public.{OWNERS} FROM anon, authenticated;' not in t1:
        p.append(f'{MIG1}: REVOKE TRUNCATE on the owner list missing')
    # the owner list: seeded before its trigger exists, from internal_roles, never from a literal
    seed = t1.find(f'INSERT INTO public.{OWNERS}')
    trig = t1.find(f'CREATE TRIGGER pm_decision_owners_fixed')
    if seed < 0 or trig < 0 or seed > trig:
        p.append(f'{MIG1}: the owner list seed must come before its trigger')
    if re.search(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', t1 + t2, re.I):
        p.append('a UUID literal in a migration')
    for pol in re.findall(r'CREATE POLICY[^;]*;', t1):
        if 'auth.uid()' in pol and '(SELECT auth.uid())' not in pol:
            p.append(f'{MIG1}: policy with bare auth.uid()')
    lc = t1.split('CREATE FUNCTION public.pm_decision_link_close(', 1)[-1].split('BEGIN', 1)[-1].strip()
    if not lc.startswith('SELECT i.status INTO v_status FROM public.pm_backlog_items i WHERE i.id = p_item_id FOR UPDATE;'):
        p.append(f'{MIG1}: pm_decision_link_close does not lock the item first')
    lo = t1.split('CREATE FUNCTION public.pm_decision_link_open(', 1)[-1].split('BEGIN', 1)[-1].strip()
    if not lo.startswith('SELECT i.status, i.deleted_at INTO v_status, v_deleted FROM public.pm_backlog_items i WHERE i.id = p_item_id FOR UPDATE;'):
        p.append(f'{MIG1}: pm_decision_link_open does not lock the item first')
    return p


# ------------------------------------------------------------------------------------------------ trigger columns, name clashes
SQL_WORDS = set("""
select from where and or not in is null true false as on join left inner outer cross using group by order having limit
offset union all distinct case when then else end exists into values set update insert delete returning with ordinality
over partition filter between like ilike asc desc nulls first last collate cast any some array begin declare if elsif
loop for foreach return returns raise exception perform execute get diagnostics found language security definer stable
immutable volatile strict search_path to grant revoke create replace function trigger table index policy alter drop
enable always row each statement before after truncate of references check constraint primary key unique default
generated identity foreign restrict cascade notice errcode window lateral at time zone interval jsonb text uuid boolean
integer bigint int timestamptz void record trigger setof only no action deferrable initially deferred immediate
""".split())


def top_split(s):
    out, depth, cur = [], 0, ''
    for ch in s:
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
        if ch == ',' and depth == 0:
            out.append(cur)
            cur = ''
        else:
            cur += ch
    out.append(cur)
    return out


def table_columns(text):
    """{table: set(columns)} from CREATE TABLE public.<t> (...) statements"""
    cols = {}
    for m in re.finditer(r'CREATE TABLE public\.(\w+)\s*\(', text):
        i, depth = m.end(), 1
        j = i
        while depth:
            depth += {'(': 1, ')': -1}.get(text[j], 0)
            j += 1
        items = top_split(text[i:j - 1])
        cols[m.group(1)] = {it.split()[0] for it in (x.strip() for x in items)
                            if it and it.split()[0].upper() not in ('CONSTRAINT', 'PRIMARY', 'UNIQUE', 'CHECK', 'FOREIGN')}
    return cols


def trigger_bindings(text):
    """{function: set(tables)} for row-level triggers"""
    b = {}
    for m in re.finditer(r'CREATE TRIGGER \w+\s+(?:BEFORE|AFTER)[^;]*?\bON public\.(\w+)\s+FOR EACH (ROW|STATEMENT)\s+(?:WHEN\s*\((?:[^()]|\([^()]*\))*\)\s*)?EXECUTE FUNCTION public\.(\w+)\(\)', text, re.S):
        if m.group(2) == 'ROW':
            b.setdefault(m.group(3), set()).add(m.group(1))
    return b


def function_bodies(text):
    """[(name, args, header, body, lang)] for CREATE [OR REPLACE] FUNCTION public.<name>(...) ... AS $tag$ body $tag$"""
    out = []
    for m in re.finditer(r'CREATE (?:OR REPLACE )?FUNCTION public\.(\w+)\(([^)]*)\)(.*?)AS (\$\w*\$)(.*?)\4', text, re.S):
        lang = re.search(r'LANGUAGE (\w+)', m.group(3))
        out.append((m.group(1), m.group(2), m.group(3), m.group(5), lang.group(1).lower() if lang else ''))
    return out


def guarded_tables(cond):
    parts = [x.strip() for x in re.split(r'\bAND\b', cond.strip(), flags=re.I)]
    tabs = []
    for x in parts:
        if re.fullmatch(r"TG_OP\s*=\s*'\w+'", x):
            continue
        m = re.fullmatch(r"TG_TABLE_NAME\s*=\s*'(\w+)'", x)
        if not m:
            return None
        tabs.append(m.group(1))
    return set(tabs) if tabs else None


def new_old_problems(text, where, extra_bodies=()):
    """Rule 1: NEW.x / OLD.x must be a column of every table the trigger function is bound to, unless an enclosing
    IF whose whole condition is TG_TABLE_NAME = '<t>' (optionally AND TG_OP = '...') narrows the tables."""
    cols = table_columns(text)
    binds = trigger_bindings(text)
    probs = []
    declared = len(re.findall(r'\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:CONSTRAINT\s+)?TRIGGER\b', strip_comments(text), re.I))
    understood = len(re.findall(r'CREATE TRIGGER \w+\s+(?:BEFORE|AFTER)[^;]*?\bON public\.(\w+)\s+FOR EACH (ROW|STATEMENT)\s+(?:WHEN\s*\((?:[^()]|\([^()]*\))*\)\s*)?EXECUTE FUNCTION public\.(\w+)\(\)', text, re.S))
    if declared != understood:
        probs.append(f'{where}: {declared - understood} CREATE TRIGGER statement(s) the binding parser does not understand')
    bodies = [(n, b) for n, _, _, b, _ in function_bodies(text)] + list(extra_bodies)
    for name, body in bodies:
        if name not in binds:
            continue
        code = strip_comments(body)
        toks = [(m.start(), m.group(0).upper()) for m in re.finditer(r'\bEND\s+IF\b|\bELSIF\b|\bELSE\b|\bIF\b|\bTHEN\b', code, re.I)]
        events, stack, pending, pend_start = [], [], None, None
        for pos, tok in toks:
            if tok in ('IF', 'ELSIF') and pending is None:
                pending, pend_start = tok, pos + len(tok)
            elif tok == 'THEN' and pending is not None:
                cond = code[pend_start:pos]
                if pending == 'IF':
                    stack.append(guarded_tables(cond))
                elif stack:
                    stack[-1] = None
                pending = None
                events.append((pos, list(stack)))
            elif tok == 'ELSE' and pending is None and stack:
                stack[-1] = None
                events.append((pos, list(stack)))
            elif tok.startswith('END') and stack:
                stack.pop()
                events.append((pos, list(stack)))
        for m in re.finditer(r'\b(NEW|OLD)\.(\w+)', code):
            st = []
            for pos, snap in events:
                if pos < m.start():
                    st = snap
            tables = set(binds[name])
            for g in st:
                if g:
                    tables &= g
            missing = sorted(t for t in tables if m.group(2) not in cols.get(t, set()))
            if missing and tables:
                probs.append(f'{where}: {name} reads {m.group(1)}.{m.group(2)}, not a column of {missing}')
    return probs


KNOWN_COLUMNS = {   # tables the units and functions read that no 4292 migration creates (repo schema + s0 facts)
    'pm_backlog_items': {'id', 'legacy_id', 'item_number', 'title', 'description', 'body', 'type', 'area', 'priority',
                         'status', 'sprint_id', 'project_id', 'parent_id', 'assignee_id', 'est_tokens', 'actual_tokens',
                         'variance', 'sort_order', 'start_date', 'due_date', 'search_vector', 'deleted_at', 'created_at',
                         'updated_at', 'completed_at', 'file', 'branch_name', 'pr_url'},
    'pm_comments': {'id', 'item_id', 'task_id', 'author_id', 'body', 'deleted_at', 'created_at', 'updated_at'},
    'pm_events': {'id', 'item_id', 'task_id', 'actor_id', 'event_type', 'old_value', 'new_value', 'metadata', 'created_at'},
    'internal_roles': {'id', 'user_id', 'created_at', 'updated_at', 'created_by', 'role_id'},
}


def plpgsql_names(header_args, body, header=''):
    names = set()
    for a in top_split(header_args):
        a = a.strip()
        if a:
            w = a.split()
            if w[0].upper() in ('IN', 'OUT', 'INOUT', 'VARIADIC') and len(w) > 1:
                w = w[1:]
            names.add(w[0].lower())
    m = re.search(r'\bRETURNS\s+TABLE\s*\(([^)]*)\)', header, re.I)
    if m:
        names |= {x.split()[0].lower() for x in top_split(m.group(1)) if x.strip()}
    d = re.search(r'\bDECLARE\b(.*?)\bBEGIN\b', body, re.S | re.I)
    if d:
        for decl in d.group(1).split(';'):
            w = decl.split()
            if w:
                names.add(w[0].lower())
    return names


def aliases(code):
    out = set()
    for m in re.finditer(r'(?:\)|\b(?:public|auth|pg_catalog)\.\w+)[ \t\n]+(?:AS[ \t\n]+)?([A-Za-z_]\w*)(?:\(([^)]*)\))?', code):
        a = m.group(1).lower()
        if a in SQL_WORDS:
            continue
        out.add(a)
        if m.group(2):
            out |= {x.strip().lower() for x in m.group(2).split(',') if x.strip()}
    return out


def clash_problems(where, args, body, columns, header=''):
    """Rule 2: a PL/pgSQL variable, parameter, OUT or RETURNS TABLE name that is also a table or column alias in the
    same body, or a column of a table the body names, is ambiguous (42702)."""
    code = strip_comments(body)
    names = plpgsql_names(args, code, header)
    probs = []
    for a in sorted(names & aliases(code)):
        probs.append(f'{where}: "{a}" is both a PL/pgSQL name and an alias in the same body')
    used = {t for t in columns if re.search(rf'\bpublic\.{t}\b', code)}
    for t in sorted(used):
        for c in sorted(names & columns[t]):
            probs.append(f'{where}: "{c}" is both a PL/pgSQL name and a column of {t}')
    return probs


def do_blocks(text):
    return [(m.group(1), m.group(2)) for m in re.finditer(r'DO (\$\w+\$)(.*?)\1', text, re.S)]


def name_clash_problems(where, text, columns):
    probs = []
    for name, args, header, body, lang in function_bodies(text):
        if lang == 'plpgsql':
            probs += clash_problems(f'{where} {name}', args, body, columns, header)
    for tag, body in do_blocks(text):
        probs += clash_problems(f'{where} DO {tag}', '', body, columns)
    return probs


TIMESTAMP_KEYS = re.compile(r'\b(?:\w+\.)?(created_at|updated_at|last_activity_at|last_owner_activity_at|answered_at|added_at)\b')
UNIQUE_LAST = re.compile(r'(?:\b\w+\.)?(seq|decision_number|id|user_id|rn|o)(\s+(ASC|DESC))?\s*$', re.I)


def order_lists(code):
    """every ORDER BY key list: up to LIMIT/OFFSET/FILTER/';' or the closing parenthesis at its own depth"""
    out = []
    for m in re.finditer(r'\bORDER\s+BY\b', code, re.I):
        i, depth, cur = m.end(), 0, ''
        while i < len(code):
            ch = code[i]
            if ch == '(':
                depth += 1
            elif ch == ')':
                if depth == 0:
                    break
                depth -= 1
            elif depth == 0 and (ch == ';' or re.match(r'\s(LIMIT|OFFSET|FILTER|ROWS|RANGE)\b', code[i:i + 8], re.I)):
                break
            cur += ch
            i += 1
        out.append(cur.strip())
    return out


def order_problems(where, text):
    """Rule 3: an ordering by a timestamp needs a unique last key (the write-order seq, decision_number, id, ...);
    comments and events (aliases c, e) are ordered by seq only."""
    probs = []
    code = strip_comments(text)
    thread = {m.group(1) for m in re.finditer(r'\bpublic\.pm_decision_(?:comments|events)\s+(?:AS\s+)?(\w+)', code, re.I)
              if m.group(1).upper() not in ('WHERE', 'ORDER', 'JOIN', 'ON', 'SET', 'VALUES', 'USING', 'LIMIT')}
    for ol in order_lists(code):
        keys = [k.strip() for k in top_split(ol)]
        if any(re.search(rf'\b(?:{"|".join(map(re.escape, sorted(thread)))})\.(created_at|id)\b', k) for k in keys if thread):
            probs.append(f'{where}: comments/events ordered by created_at or id, not seq: ORDER BY {ol[:80]}')
        elif any(TIMESTAMP_KEYS.search(k) for k in keys) and not UNIQUE_LAST.search(keys[-1]):
            probs.append(f'{where}: timestamp ordering without a unique last key: ORDER BY {ol[:80]}')
    return probs


def all_columns():
    cols = dict(KNOWN_COLUMNS)
    cols.update(table_columns(rd(MIG1)))
    return cols


# ------------------------------------------------------------------------------------------------ judge
def parse_answer(raw, marker=MARK):
    i = raw.find(marker)
    if i < 0:
        return None
    s = raw[i + len(marker):]
    j = s.find('{')
    if j < 0:
        return None
    s = s[j:]
    for cand in (s, s.replace('\\"', '"').replace('\\\\', '\\')):
        try:
            return json.JSONDecoder().raw_decode(cand)[0]
        except ValueError:
            continue
    return None


def get(v, path):
    for k in path.split('.'):
        if not isinstance(v, dict) or k not in v:
            return '<missing>'
        v = v[k]
    return v


def unit_verdict(uid, rec, exp, accept_all=False):
    """None = pass, else the reason."""
    if accept_all:
        return None
    if rec is None:
        return 'no record'
    if str(rec.get('msg') or '').startswith('FIXTURE MISSING'):
        return rec['msg']
    kind, want = exp
    if kind == 'ok':
        if rec.get('res') != 'ok':
            return f"expected ok, got {rec.get('state')} {rec.get('msg')}"
        bad = [f'{k}={get(rec.get("v"), k)!r} (want {w!r})' for k, w in want.items() if get(rec.get('v'), k) != w]
        return '; '.join(bad) or None
    if rec.get('res') != 'err':
        return f"expected refusal '{want}', got ok"
    if want not in (rec.get('msg') or ''):
        return f"expected refusal '{want}', got {rec.get('state')} {rec.get('msg')}"
    return None


def forged(u, rec):
    """True when the unit's record shows the forged state (the mutant got through)."""
    if rec is None or rec.get('res') != 'ok':
        return False
    v = rec.get('v') or {}
    if u == 'G6a':
        return bool(v.get('anon_func')) or bool(v.get('anon_table'))
    return all(get(v, k) == w for k, w in FORGED[u].items())


ITEM_INSERT = re.compile(r'INSERT\s+INTO\s+public\.pm_backlog_items\s*\(([^)]*)\)', re.I)


def item_insert_sets():
    """One column set per pm_backlog_items INSERT in the generated harness calls (the fixture and the s0 probe)."""
    sets = []
    for p, t in outputs().items():
        if os.path.basename(p).startswith('harness-'):
            for m in ITEM_INSERT.finditer(strip_comments(t)):
                sets.append({c.strip() for c in m.group(1).split(',') if c.strip()})
    return sets


def item_insert_cols():
    """Columns EVERY fixture insert into pm_backlog_items sets (a NOT NULL column outside this would fail an insert)."""
    sets = item_insert_sets()
    return set.intersection(*sets) if sets else set()


def item_insert_problems():
    return [] if item_insert_sets() else ['no INSERT INTO public.pm_backlog_items (...) found in the generated calls: the s0 NOT NULL rule has nothing to tie to']


def judge(ans, call, accept_all=False):
    """(problems, lines)."""
    probs, lines = [], []
    if ans is None:
        return [f'{call}: no answer'], lines
    if call == 's0':
        for k in ('session_user', 'session_user_super', 'session_auth_switch', 'member_of', 'replica_settable', 'postgrest_sessions',
                  'status_checks', 'waiting_for_user_accepted', 'internal_users', 'owner_list_size', 'other_user_available',
                  'internal_roles_columns', 'item_rows', 'item_triggers', 'other_triggers', 'event_triggers', 'timeouts',
                  'bodies_naming_pm_decision', 'decision_objects', 'item_notnull_nodefault'):
            lines.append(f'  {k}: {json.dumps(ans.get(k))}')
        if accept_all:
            return probs, lines
        if ans.get('session_user_super'):
            probs.append('s0: the session user is a superuser')
        if str(ans.get('session_auth_switch', '')).startswith('ALLOWED'):
            probs.append('s0: SET SESSION AUTHORIZATION authenticator was allowed')
        if not ans.get('authenticator_exists'):
            probs.append('s0: no authenticator role')
        if ans.get('waiting_for_user_accepted') is not True:
            probs.append('s0: pm_backlog_items does not accept waiting_for_user')
        if not ans.get('internal_users'):
            probs.append('s0: no internal user on this database (G3 needs one)')
        if not ans.get('other_user_available'):
            probs.append('s0: no auth user outside internal_roles (G3x needs one)')
        extra = [c['name'] for c in (ans.get('internal_roles_columns') or [])
                 if c.get('notnull') and not c.get('default') and c.get('name') not in ('user_id', 'role_id')]
        if extra:
            probs.append(f's0: internal_roles NOT NULL columns without default beyond user_id, role_id: {extra} (G3x sets only those)')
        if ans.get('bodies_naming_pm_decision'):
            probs.append('s0: a live function body already names pm_decision')
        if ans.get('decision_objects'):
            probs.append('s0: 4292 objects already exist (the rolled-back calls need a database without them)')
        unset = [c for c in (ans.get('item_notnull_nodefault') or []) if c not in item_insert_cols()]
        if unset:
            probs.append(f"s0: pm_backlog_items NOT NULL columns without default that the fixture inserts do not set: {unset}")
        tm = ans.get('timeouts') or {}
        if tm.get('statement') != '45s' or tm.get('lock') != '3s' or tm.get('idle') != '1min':
            lines.append(f'  FINDING: timeouts read back as {tm}')
        if 'authenticator' not in (ans.get('postgrest_sessions') or {}):
            lines.append('  FINDING: no PostgREST session seen as authenticator at this moment (unproven, not disproven)')
        return probs, lines
    if ans.get('fixture_failed') and not accept_all:
        e = ans.get('fixture_error') or {}
        return [f"{call}: FIXTURE FAILED at {ans['fixture_failed']}: {e.get('state')} {e.get('msg')} (no other unit ran)"], lines
    if not accept_all:
        if ans.get('owner_found') is not True:
            probs.append(f'{call}: no internal user found for the owner units')
        if ans.get('stranger_internal'):
            probs.append(f'{call}: the stranger id is internal')
        if ans.get('one_txn') is not True:
            probs.append(f'{call}: the migration and the units did not run in one transaction')
    if call == 'c1':
        for u in UID:
            why = unit_verdict(u, ans.get(u), EXPECT[u], accept_all)
            if u == 'G1e' and not accept_all and (ans.get(u) or {}).get('v', {}).get('replica_set') is False:
                lines.append('  G1e: FINDING replica mode not settable by this session (unit still judged)')
            lines.append(f"  {u}: {'pass' if why is None else 'FAIL ' + why}")
            if why:
                probs.append(f'c1 {u}: {why}')
        return probs, lines
    if call in MUT_BY:
        name, _, _, _, reds = MUT_BY[call]
        if not accept_all:
            if ans.get('mutation_applied') is not True:
                probs.append(f'{call}: the mutation was not proven applied')
            if (ans.get('G5a') or {}).get('res') != 'ok':
                probs.append(f'{call}: G5a did not succeed (the fixture decision is missing)')
            for u in mutant_units(call):
                if u not in reds and u != 'G5a':
                    why = unit_verdict(u, ans.get(u), EXPECT[u])
                    if why:
                        probs.append(f'{call}: setup unit {u} failed: {why}')
        for u in reds:
            rec = ans.get(u) or {}
            if u == 'G1e' and (rec.get('v') or {}).get('replica_set') is False:
                lines.append(f'  {u}: INCONCLUSIVE (replica mode not settable; the mutant cannot be shown red here)')
                continue
            red = forged(u, rec)
            lines.append(f"  {u}: {'RED as required (forged state observed)' if red else 'still green'}")
            if not red and not accept_all:
                probs.append(f'{call} ({name}): {u} stayed green ({rec.get("res")} {rec.get("msg")} {json.dumps(rec.get("v"))[:120]})')
        return probs, lines
    return [f'unknown call {call}'], lines


def judge_final(s0, fin):
    probs = []
    if s0 is None or fin is None:
        return ['missing answer']
    mine = tuple(f.split('(')[0] + '(' for f, _ in FUNCS)
    for k in ('item_triggers', 'other_triggers', 'item_functions', 'status_checks'):
        a, b = s0.get(k), fin.get(k)
        if k == 'item_functions' and isinstance(b, dict):   # the 4292 functions name pm_backlog_items too: not "existing"
            b = {x: y for x, y in b.items() if not x.startswith(tuple('public.' + m for m in mine) + mine)}
        if a != b:
            if isinstance(a, dict) and isinstance(b, dict):
                diff = sorted(x for x in set(a) | set(b) if a.get(x) != b.get(x))
                probs.append(f'{k} changed: {diff}')
            else:
                probs.append(f'{k} changed')
    if sorted(fin.get('ledger_4292') or []) != [V1, V2]:
        probs.append(f"ledger: {fin.get('ledger_4292')}")
    if any(m != 'A' for m in (fin.get('decision_triggers') or {}).values()) or len(fin.get('decision_triggers') or {}) != len(TRIGGERS):
        probs.append(f"decision triggers: {fin.get('decision_triggers')}")
    if (fin.get('rows') or {}).get('owners') != s0.get('owner_list_size'):
        probs.append(f"owner list size {(fin.get('rows') or {}).get('owners')} != internal users at s0 {s0.get('owner_list_size')}")
    for f, g in FUNCS:
        rec = (fin.get('functions') or {}).get(f)
        if rec is None:
            probs.append(f'{f} missing')
            continue
        if rec['anon'] or rec['authenticated'] != ('authenticated' in g) or rec['service_role'] != ('service_role' in g):
            probs.append(f'{f} grants {rec}')
        if rec['secdef'] != (f in SECDEF):
            probs.append(f'{f} secdef {rec["secdef"]}')
    return probs


# ------------------------------------------------------------------------------------------------ selftest
def nest(want):
    v = {}
    for k, w in want.items():
        cur = v
        ks = k.split('.')
        for kk in ks[:-1]:
            cur = cur.setdefault(kk, {})
        cur[ks[-1]] = w
    return v


def planted_c1():
    a = {'mutation_applied': None, 'owner_found': True, 'stranger_internal': False, 'one_txn': True}
    for u in UID:
        kind, want = EXPECT[u]
        if kind == 'ok':
            a[u] = {'res': 'ok', 'v': nest(want)}
        else:
            a[u] = {'res': 'err', 'state': '42501', 'msg': f'pm_decisions guard: {want}', 'v': {'replica_set': True, 'rows': None}}
    return a


def planted_red(u):
    if u == 'G6a':
        return {'res': 'ok', 'v': {'anon_table': ['pm_decisions:SELECT'], 'anon_func': [], 'anon_seq': []}}
    return {'res': 'ok', 'v': nest(FORGED[u])}


def once(hay, old, new, n=1):
    """exact-string plant: raises unless old occurs exactly n times"""
    c = hay.count(old)
    if c != n:
        raise AssertionError(f'plant did not match ({c}): {old[:60]}')
    return hay.replace(old, new)


def selftest(control):
    fails = []
    out = outputs()
    for n, t in out.items():
        for p in static_problems(n, t):
            fails.append('static on the real files: ' + p)
    for p in mig_problems():
        fails.append('migration rule on the real files: ' + p)
    fails += item_insert_problems()
    fails += fixture_problems()
    s0_ok = {'session_user': 'postgres', 'session_user_super': False, 'session_auth_switch': 'refused', 'authenticator_exists': True,
             'waiting_for_user_accepted': True, 'internal_users': 1, 'other_user_available': True, 'internal_roles_columns': [],
             'bodies_naming_pm_decision': [], 'decision_objects': [], 'postgrest_sessions': {'authenticator': 1},
             'timeouts': {'statement': '45s', 'lock': '3s', 'idle': '1min'}, 'item_notnull_nodefault': ['title']}
    if judge(dict(s0_ok), 's0')[0]:
        fails.append(f"s0 answer with item_notnull_nodefault ['title'] judged bad: {judge(dict(s0_ok), 's0')[0]}")
    pn = judge(dict(s0_ok, item_notnull_nodefault=['title', 'new_required_col']), 's0')[0]
    if len(pn) != 1 or 'new_required_col' not in pn[0] or 'title' in pn[0].split('[', 1)[1]:
        fails.append(f"s0 answer with a new required column not flagged by name alone: {pn}")
    good = planted_c1()
    probs, _ = judge(json.loads(json.dumps(good)), 'c1', accept_all=control)
    if probs:
        fails.append(f'good planted c1 judged bad: {probs[:3]}')
    for u in ('G1', 'G2a', 'G3a', 'G3x', 'G6a', 'G1q', 'L1'):
        bad = json.loads(json.dumps(good))
        bad[u] = {'res': 'ok', 'v': {}} if EXPECT[u][0] == 'refused' else {'res': 'err', 'state': '42501', 'msg': 'x', 'v': {}}
        probs, _ = judge(bad, 'c1', accept_all=control)
        if not probs:
            fails.append(f'planted wrong {u} accepted')
    bad = dict(good, one_txn=False)
    if not judge(bad, 'c1', accept_all=control)[0]:
        fails.append('c1 without one_txn accepted')
    raw = f"ERROR:  P0001: {MARK} " + json.dumps(good)
    if parse_answer(raw) != good:
        fails.append('parse_answer')
    for key, (_, _, _, _, reds) in MUT_BY.items():
        m = json.loads(json.dumps(good))
        for u in mutant_units(key):
            if u not in m:
                m[u] = {'res': 'ok', 'v': nest(EXPECT[u][1])}
        m['mutation_applied'] = True
        if not judge(m, key, accept_all=control)[0]:
            fails.append(f'{key}: a mutant answer with every red unit still green was accepted')
        z = json.loads(json.dumps(m))   # res ok but nothing forged (e.g. 0 rows): must not count as red
        for u in reds:
            z[u] = {'res': 'ok', 'v': {'rows': 0, 'replica_set': True, 'role_set': True, 'other_found': True}}
        if not judge(z, key, accept_all=control)[0]:
            fails.append(f'{key}: a mutant answer with res ok but no forged state was accepted')
        for u in reds:
            m[u] = planted_red(u)
        probs, _ = judge(m, key, accept_all=control)
        if probs:
            fails.append(f'{key}: a red mutant answer was rejected: {probs}')
        for drop in ('mutation_applied', 'G5a', 'owner_found', 'one_txn'):
            w = json.loads(json.dumps(m))
            if drop == 'G5a':
                w['G5a'] = {'res': 'err', 'msg': 'x'}
            else:
                w[drop] = False
            if not judge(w, key, accept_all=control)[0]:
                fails.append(f'{key}: an answer with {drop} missing was accepted')
        units = mutant_units(key)
        if len([u for u in units if u not in FRESH]) > 1 + 3 + 1 or 'G5a' not in units:
            fails.append(f'{key}: runs {units}')
    c1 = out[f'{REL}/harness-4292-c1-controls.sql']
    plants = {
        'commit': c1.replace('$main$;\n', '$main$;\nCOMMIT;\n', 1),
        'no timeout': c1.replace("SET LOCAL lock_timeout = '3s';\n", '', 1),
        'other table': c1.replace('INSERT INTO public.pm_comments', 'INSERT INTO public.organizations', 1),
        'unkeyed item update': c1.replace("WHERE id = v_item_b;\n  v := jsonb_build_object('item'", "WHERE true;\n  v := jsonb_build_object('item'", 1),
        'raise not last': c1.replace("RAISE EXCEPTION 'D4292-ANSWER %', r::text;\nEND", "RAISE EXCEPTION 'D4292-ANSWER %', r::text;\n  PERFORM 1;\nEND", 1),
        'replica via set_config': c1.replace('SET LOCAL session_replication_role = replica;', "PERFORM set_config('session_replication_role', 'replica', true);", 1),
        'migration edited': c1.replace('BETWEEN 1 AND 300', 'BETWEEN 1 AND 301', 1),
        'internal_roles update': c1.replace('  INSERT INTO public.internal_roles (user_id, role_id)', '  UPDATE public.internal_roles SET role_id = role_id WHERE true;\n  INSERT INTO public.internal_roles (user_id, role_id)', 1),
    }
    order_plants = {
        'the old last_event read (created_at, id)': once(c1, "ORDER BY e.seq DESC LIMIT 1)", "ORDER BY e.created_at DESC, e.id DESC LIMIT 1)", c1.count("ORDER BY e.seq DESC LIMIT 1)")),
        'activity sort without a tiebreak': once(c1, "  RAISE EXCEPTION 'D4292-ANSWER %', r::text;", "  PERFORM 1 FROM public.pm_decisions d ORDER BY d.last_activity_at DESC;\n  RAISE EXCEPTION 'D4292-ANSWER %', r::text;"),
    }
    for what, t in order_plants.items():
        if not any('ordered by' in x or 'timestamp ordering' in x for x in static_problems('harness-4292-c1-controls', t)):
            fails.append(f'order plant {what} not caught')
    plants['defect 2: alias t beside variable t'] = once(c1, ") tb, unnest(ARRAY['SELECT'", ") t, unnest(ARRAY['SELECT'", 3).replace(
        "jsonb_agg(tb || ':' || p ORDER BY tb || ':' || p", "jsonb_agg(t || ':' || p ORDER BY t || ':' || p")
    m7 = out[f'{REL}/harness-4292-m7-depth-check-off.sql']
    m7_old = once(m7, "IF TG_TABLE_NAME = 'pm_decision_events' THEN IF NEW.actor_kind = 'owner' AND NOT public.pm_decision_owner_path() THEN RAISE EXCEPTION 'owner-attributed event refused'; END IF; END IF; RETURN NEW;",
                  "IF TG_TABLE_NAME = 'pm_decision_events' AND NEW.actor_kind = 'owner' AND NOT public.pm_decision_owner_path() THEN RAISE EXCEPTION 'owner-attributed event refused'; END IF; RETURN NEW;")
    if not static_problems('harness-4292-m7-depth-check-off', m7_old):
        fails.append('plant defect 1 in the m7 mutation body not caught')
    ff = dict(good, fixture_failed='G5a', fixture_error={'state': '42703', 'msg': 'x'})
    pr = judge(ff, 'c1', accept_all=control)[0]
    if not (len(pr) == 1 and 'FIXTURE FAILED' in pr[0]) and not control:
        fails.append(f'fixture_failed not reported as one line: {pr}')
    fm = json.loads(json.dumps(good))
    fm['G1'] = {'res': 'err', 'state': 'P0001', 'msg': 'FIXTURE MISSING: decision 1 open', 'v': {}}
    pr = judge(fm, 'c1', accept_all=control)[0]
    if not any('FIXTURE MISSING' in x for x in pr) and not control:
        fails.append('FIXTURE MISSING not reported')
    for what, t in plants.items():
        if t == c1:
            fails.append(f'plant {what} did not apply')
            continue
        if not static_problems('harness-4292-c1-controls', t):
            fails.append(f'plant {what} not caught')
    s0 = {'item_triggers': [{'name': 'x'}], 'other_triggers': [], 'item_functions': {'pm_update_item_status(uuid,text)': 'aa'},
          'status_checks': [{'name': 'c', 'def': 'd'}], 'owner_list_size': 2}
    fin = dict(s0, item_functions={'pm_update_item_status(uuid,text)': 'aa', 'pm_decision_link_open(uuid,uuid,uuid)': 'bb'},
               ledger_4292=[V1, V2], decision_triggers={tg: 'A' for _, tg in TRIGGERS}, rows={'owners': 2},
               functions={f: {'anon': False, 'authenticated': 'authenticated' in g, 'service_role': 'service_role' in g,
                              'secdef': f in SECDEF} for f, g in FUNCS})
    if judge_final(s0, fin):
        fails.append(f'judge-final rejected a good pair: {judge_final(s0, fin)}')
    for what, bad in (('changed body', dict(fin, item_functions={'pm_update_item_status(uuid,text)': 'zz'})),
                      ('trigger added', dict(fin, item_triggers=[{'name': 'x'}, {'name': 'y'}])),
                      ('webhook added', dict(fin, other_triggers=[{'name': 'w'}])),
                      ('owner list grew', dict(fin, rows={'owners': 3})),
                      ('not always', dict(fin, decision_triggers=dict(fin['decision_triggers'], pm_decisions_guard='O')))):
        if not judge_final(s0, bad) and not control:
            fails.append(f'judge-final accepted {what}')
    m1, m2 = rd(MIG1), rd(MIG2)
    mig_plants = {
        'trigger not ALWAYS': (MIG1, m1.replace('ALTER TABLE public.pm_decisions ENABLE ALWAYS TRIGGER pm_decisions_guard;\n', '', 1)),
        'owner list trigger not ALWAYS': (MIG1, m1.replace('ALTER TABLE public.pm_decision_owners ENABLE ALWAYS TRIGGER pm_decision_owners_fixed;\n', '', 1)),
        'REVOKE dropped': (MIG2, m2.replace('REVOKE ALL ON FUNCTION public.pm_list_decisions(text[], uuid[], text[], text, text, integer, integer) FROM PUBLIC, anon, authenticated, service_role;\n', '', 1)),
        'answer granted to service_role': (MIG2, m2.replace('GRANT EXECUTE ON FUNCTION public.pm_answer_decision(uuid, text, text) TO authenticated;', 'GRANT EXECUTE ON FUNCTION public.pm_answer_decision(uuid, text, text) TO authenticated, service_role;', 1)),
        'caller check removed': (MIG2, m2.replace('  PERFORM public.pm_decision_owner_call_begin();\n  SELECT * INTO d', '  SELECT * INTO d', 1)),
        'existing table altered': (MIG1, m1 + '\nALTER TABLE public.pm_backlog_items ADD COLUMN x int;\n'),
        'existing function replaced': (MIG2, m2 + '\nCREATE OR REPLACE FUNCTION public.pm_update_item_status(uuid, text) RETURNS jsonb LANGUAGE sql AS $fn$ SELECT NULL $fn$;\n'),
        'search_path dropped': (MIG1, m1.replace("RETURNS boolean\nLANGUAGE sql\nSTABLE\nSET search_path = ''\nAS $fn$\n  SELECT session_user", "RETURNS boolean\nLANGUAGE sql\nSTABLE\nAS $fn$\n  SELECT session_user", 1)),
        'RLS dropped': (MIG1, m1.replace('ALTER TABLE public.pm_decision_events ENABLE ROW LEVEL SECURITY;\n', '', 1)),
        'p4 session test via current_user': (MIG1, m1.replace("  SELECT session_user = 'authenticator';", "  SELECT current_user = 'authenticator';", 1)),
        'owner list check removed': (MIG1, m1.replace("     AND public.pm_decision_caller_is_owner();\n$fn$;", "     AND public.pm_decision_caller_is_internal();\n$fn$;", 1)),
        'owner_call_begin without the owner list': (MIG2, m2.replace("  IF NOT public.pm_decision_caller_is_owner() THEN\n    RAISE EXCEPTION 'Access denied: not on the decision owner list' USING ERRCODE = '42501';\n  END IF;\n", '', 1)),
        'owner list seeded after its trigger': (MIG1, m1.replace("INSERT INTO public.pm_decision_owners (user_id)\nSELECT DISTINCT r.user_id FROM public.internal_roles r WHERE r.user_id IS NOT NULL;\n", '', 1)
                                                + "\nINSERT INTO public.pm_decision_owners (user_id)\nSELECT DISTINCT r.user_id FROM public.internal_roles r WHERE r.user_id IS NOT NULL;\n"),
        'link_close checks before locking': (MIG1, m1.replace("  SELECT i.status INTO v_status FROM public.pm_backlog_items i WHERE i.id = p_item_id FOR UPDATE;\n  IF EXISTS (SELECT 1 FROM public.pm_decisions d WHERE d.item_id = p_item_id AND d.status = 'open') THEN\n    RETURN;\n  END IF;\n",
                                                               "  IF EXISTS (SELECT 1 FROM public.pm_decisions d WHERE d.item_id = p_item_id AND d.status = 'open') THEN\n    RETURN;\n  END IF;\n  SELECT i.status INTO v_status FROM public.pm_backlog_items i WHERE i.id = p_item_id FOR UPDATE;\n", 1)),
        'bare auth.uid() in a policy': (MIG1, m1.replace('r.user_id = (SELECT auth.uid())));\nCREATE POLICY "Internal users can read pm_decision_comments"', 'r.user_id = auth.uid()));\nCREATE POLICY "Internal users can read pm_decision_comments"', 1)),
        'owner id literal': (MIG1, m1 + "\n-- x\nSELECT '12345678-1234-1234-1234-123456789abc'::uuid;\n"),
        'defect 1: NEW.actor_kind beside TG_TABLE_NAME (holds fire it)': (MIG1, once(m1,
            "  IF TG_OP = 'INSERT' AND TG_TABLE_NAME = 'pm_decision_events' THEN\n    IF NEW.actor_kind = 'owner' AND NOT public.pm_decision_owner_path() THEN\n",
            "  IF TG_OP = 'INSERT' AND TG_TABLE_NAME = 'pm_decision_events' AND NEW.actor_kind = 'owner' THEN\n    IF NOT public.pm_decision_owner_path() THEN\n")),
        'NEW column of another table in a guard': (MIG1, once(m1, "    IF NEW.author_kind = 'owner' OR NEW.author_id IS NOT NULL", "    IF NEW.actor_kind = 'owner' OR NEW.author_id IS NOT NULL")),
        'events ordered by created_at, id (the old detail timeline)': (MIG2, once(m2, "'created_at', e.created_at, 'seq', e.seq) ORDER BY e.seq)", "'created_at', e.created_at, 'seq', e.seq) ORDER BY e.created_at, e.id)")),
        'last comments by created_at': (MIG2, once(m2, "ORDER BY c.seq DESC LIMIT 2) x)", "ORDER BY c.created_at DESC, c.id DESC LIMIT 2) x)")),
        'comment seq left to the caller': (MIG1, once(m1, "  NEW.seq := pg_catalog.nextval('public.pm_decision_thread_seq');\n  NEW.created_at := now();", "  NEW.created_at := now();")),
        'q3: last comments by created_at, id under alias cm': (MIG2, once(m2,
            "      FROM (SELECT c.seq, pg_catalog.jsonb_build_object('id', c.id, 'seq', c.seq, 'author_kind', c.author_kind, 'author_label', c.author_label,\n                                                        'body', c.body, 'created_at', c.created_at) AS j\n            FROM public.pm_decision_comments c WHERE c.decision_id = d.id\n            ORDER BY c.seq DESC LIMIT 2) x), '[]'::jsonb))",
            "      FROM (SELECT cm.seq, pg_catalog.jsonb_build_object('id', cm.id, 'seq', cm.seq, 'author_kind', cm.author_kind, 'author_label', cm.author_label,\n                                                        'body', cm.body, 'created_at', cm.created_at) AS j\n            FROM public.pm_decision_comments cm WHERE cm.decision_id = d.id\n            ORDER BY cm.created_at DESC, cm.id DESC LIMIT 2) x), '[]'::jsonb))")),
        'r2b: RETURNS TABLE (id uuid) with an unqualified id': (MIG2, once(m2,
            "CREATE FUNCTION public.pm_withdraw_decision(p_decision_id uuid, p_actor_label text DEFAULT NULL)\nRETURNS jsonb",
            "CREATE FUNCTION public.pm_withdraw_decision(p_decision_id uuid, p_actor_label text DEFAULT NULL)\nRETURNS TABLE (id uuid)")),
        'r1b: defect 1 shape with WHEN (true) on the holds binding': (MIG1, once(once(m1,
            "  IF TG_OP = 'INSERT' AND TG_TABLE_NAME = 'pm_decision_events' THEN\n    IF NEW.actor_kind = 'owner' AND NOT public.pm_decision_owner_path() THEN\n",
            "  IF TG_OP = 'INSERT' AND TG_TABLE_NAME = 'pm_decision_events' AND NEW.actor_kind = 'owner' THEN\n    IF NOT public.pm_decision_owner_path() THEN\n"),
            "ON public.pm_decision_item_holds\n  FOR EACH ROW EXECUTE FUNCTION public.pm_decision_trigger_only();",
            "ON public.pm_decision_item_holds\n  FOR EACH ROW WHEN (true) EXECUTE FUNCTION public.pm_decision_trigger_only();")),
        'a trigger the binding parser cannot read': (MIG1, once(m1,
            "ON public.pm_decision_item_holds\n  FOR EACH ROW EXECUTE FUNCTION public.pm_decision_trigger_only();",
            "ON public.pm_decision_item_holds\n  REFERENCING NEW TABLE AS nt FOR EACH STATEMENT EXECUTE FUNCTION public.pm_decision_trigger_only();")),
        'variable named like an alias in an RPC': (MIG2, once(m2, "DECLARE\n  v_q text :=", "DECLARE\n  d text;\n  v_q text :=")),
        'variable named like a column in an RPC': (MIG2, once(m2, "DECLARE v_status text;\nBEGIN\n  PERFORM public.pm_decision_writer_begin();", "DECLARE v_status text; status text;\nBEGIN\n  PERFORM public.pm_decision_writer_begin();")),
    }
    for what, (path, text) in mig_plants.items():
        if text == (m1 if path == MIG1 else m2):
            fails.append(f'migration plant {what} did not apply')
            continue
        _OVERRIDE[path] = text
        try:
            caught = bool(mig_problems())
        finally:
            _OVERRIDE.clear()
        if control:
            caught = False   # the negative control: pretend the rule saw nothing
        if not caught:
            fails.append(f'migration plant {what} not caught')
    # fixture-pages-4292.sql: planted on in-memory copies (the worktree file is never touched); the plant must apply
    # exactly once and print MUTATION APPLIED before its result counts
    with open(os.path.join(REPO, FIXTURE_REL), encoding='utf-8') as fh:
        fx = fh.read()
    last = "r::text;\nEND\n$fx4292p$;"
    fx_plants = {
        'fixture md5 changed by one byte (the first timeout 45s -> 46s)': (once(fx, "statement_timeout = '45s'", "statement_timeout = '46s'"), True),
        'fixture: a statement added after the raise': (once(fx, last, "r::text;\nSELECT 1;\nEND\n$fx4292p$;"), False),
        'fixture: a second raise before the last': (once(fx, "  r := r || jsonb_build_object('comment_ret_non_owner'", "  RAISE EXCEPTION 'D4292-FIXTURE early';\n  r := r || jsonb_build_object('comment_ret_non_owner'"), False),
        'fixture: COMMIT added': (once(fx, "SET LOCAL lock_timeout = '3s';\n", "SET LOCAL lock_timeout = '3s';\nCOMMIT;\n"), False),
    }
    for what, (text, pinned) in fx_plants.items():
        changed = [l for l in text.split('\n') if l not in set(fx.split('\n'))]
        print(f'MUTATION APPLIED: {what}: {changed[:1]}')
        caught = bool(fixture_problems(text, pin=True)) if pinned else bool(fixture_problems(text, pin=False))
        if not pinned:
            caught = caught and bool(fixture_problems(text, pin=True))   # and the md5 pin also sees it
        if control:
            caught = False
        if not caught:
            fails.append(f'fixture plant {what} not caught')
    return fails


# ------------------------------------------------------------------------------------------------ cli
LOCKS = """Locks held for the whole call (each call is one transaction; lock_timeout 3 s, statement_timeout 45 s):
  SHARE ROW EXCLUSIVE on public.pm_backlog_items: taken by the item_id foreign keys of pm_decisions and
    pm_decision_item_holds when the tables are created; it blocks other writers of pm_backlog_items until the call
    ends. It cannot be avoided while the call creates the tables (the foreign key is the item link) and it is released
    only at the end of the transaction; the calls are kept short instead.
  ROW EXCLUSIVE on public.pm_backlog_items, pm_comments, pm_events (fixture rows) and, in c1 and m9, on
    public.internal_roles (the one G3x row): conflicts only with DDL and explicit table locks.
  No lock on auth.users: no new column references it (the user id columns are plain uuids). Reads of auth.users and
    internal_roles take ACCESS SHARE only.
  ACCESS EXCLUSIVE on the new tables and replaced functions: objects only this call can see."""


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'write'
    if cmd == 'write':
        for p, t in outputs().items():
            with open(os.path.join(REPO, p), 'w', encoding='utf-8') as fh:
                fh.write(t)
            print(f'wrote {p}  md5 {md5(t)}')
        return 0
    if cmd == 'check':
        probs = []
        for p, t in outputs().items():
            fp = os.path.join(REPO, p)
            if not os.path.exists(fp) or open(fp, encoding='utf-8').read() != t:
                probs.append(f'{p} differs from the generator')
            probs += static_problems(os.path.basename(p), t)
        probs += mig_problems()
        probs += item_insert_problems()
        probs += fixture_problems()
        for x in probs:
            print('PROBLEM', x)
        print('check OK' if not probs else f'check: {len(probs)} problem(s)')
        return 1 if probs else 0
    if cmd == 'footprint':
        print('s0: one pm_backlog_items probe row, undone at once; reads only otherwise.')
        print('c1, m1-m10: both migrations, then 4 fixture items, decisions, comments, events, holds; 1 pm_comments row;')
        print('  pm_events status rows; c1 and m9 one internal_roles row; all undone by the RAISE. Not undone: the')
        print('  pm_backlog_items.item_number sequence advances (4 per call). The decisions identity and the thread sequence')
        print('  are created inside the call and disappear with it.')
        print(LOCKS)
        print('Units per call:')
        print(f'  c1: {" ".join(UID)}')
        for key, (name, _, _, _, reds) in MUT_BY.items():
            print(f'  {key} {name}: {" ".join(mutant_units(key))}  (red: {" ".join(reds)})')
        for p, t in outputs().items():
            print(f'  {os.path.basename(p)}  md5 {md5(t)}  {len(t)} bytes')
        return 0
    if cmd == 'judge':
        raw = open(argv[2], encoding='utf-8').read()
        call = argv[3]
        probs, lines = judge(parse_answer(raw), call)
        print('\n'.join(lines))
        for x in probs:
            print('PROBLEM', x)
        print(f'{call}: OK' if not probs else f'{call}: NOT OK ({len(probs)})')
        return 1 if probs else 0
    if cmd == 'judge-final':
        s0 = parse_answer(open(argv[2], encoding='utf-8').read())
        fin = parse_answer(open(argv[3], encoding='utf-8').read(), FMARK)
        probs = judge_final(s0, fin)
        for x in probs:
            print('PROBLEM', x)
        print('final: OK' if not probs else f'final: NOT OK ({len(probs)})')
        return 1 if probs else 0
    if cmd == 'selftest':
        control = '--control-green-ok' in argv
        fails = selftest(control)
        for f in fails:
            print('SELFTEST', f)
        print('selftest OK' if not fails else f'selftest: {len(fails)} failure(s)')
        return 1 if fails else 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
