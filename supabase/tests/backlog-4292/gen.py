#!/usr/bin/env python3
"""BACKLOG-4292 PR-1: owner decisions, migrations 20261222100000 (tables + guard) and 20261222110000 (RPCs).

Reads the two migration files (hand-written; this generator never writes them) and writes, in this folder:
  harness-4292-s0-structure.sql   facts only, no migration: roles, the session test's inputs, pm_backlog_items' status
                                  CHECK, triggers, NOT NULL columns, and md5 of every function naming pm_backlog_items
  harness-4292-c1-controls.sql    both migrations inline, then every unit (G1-G6, L, S); ends in RAISE (nothing persists)
  harness-4292-m<n>-<name>.sql    the same, with one mutation applied after the migrations; the judge requires the
                                  named units to go red (the forged write succeeds) and the mutation to be proven applied
  apply-<version>.sql             COMMITTING: the migration text unchanged, its post-check, then its ledger row
  rollback-<version>.sql          COMMITTING: undoes one migration (refuses while any decision row exists)
  final-check-4292.sql            read-only SELECT after the sitting: the same facts as s0 plus the new objects

  python3 -I gen.py                         write the files
  python3 -I gen.py check                   regenerate in memory; fail if a written file differs or a static rule is red
  python3 -I gen.py footprint               what each call writes, for the send note
  python3 -I gen.py judge <answer-file> <call>   call = s0 | c1 | m1..m7; exit 1 on any problem
  python3 -I gen.py judge-final <s0-answer> <final-answer>   pm_backlog_items triggers and function bodies unchanged
  python3 -I gen.py selftest [--control-green-ok]   planted answers and planted texts; --control-green-ok: the
                                                    negative control (a judge that accepts everything; must exit 1)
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
_kit = rd('supabase/tests/backlog-4271-common/stagekit.py')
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
TABLES = ['pm_decisions', 'pm_decision_comments', 'pm_decision_events', 'pm_decision_item_holds']
TRIGGERS = [('pm_decisions', 'pm_decisions_guard'), ('pm_decisions', 'pm_decisions_after'),
            ('pm_decisions', 'pm_decisions_no_truncate'), ('pm_decision_comments', 'pm_decision_comments_guard'),
            ('pm_decision_comments', 'pm_decision_comments_after'), ('pm_decision_comments', 'pm_decision_comments_no_truncate'),
            ('pm_decision_events', 'pm_decision_events_guard'), ('pm_decision_events', 'pm_decision_events_no_truncate'),
            ('pm_decision_item_holds', 'pm_decision_item_holds_guard'), ('pm_decision_item_holds', 'pm_decision_item_holds_no_truncate')]
# (regprocedure text as to_regprocedure accepts it, granted roles)
FUNCS_1 = [('pm_decision_options_ok(jsonb)', []), ('pm_decision_portal_session()', []),
           ('pm_decision_caller_is_internal()', []), ('pm_decision_owner_path()', []), ('pm_decisions_guard()', []),
           ('pm_decision_answer_json(jsonb,text,text)', []), ('pm_decision_link_open(uuid,uuid)', []),
           ('pm_decision_link_close(uuid,uuid)', []), ('pm_decisions_after()', []), ('pm_decision_comments_guard()', []),
           ('pm_decision_comments_after()', []), ('pm_decision_trigger_only()', []), ('pm_decision_no_truncate()', [])]
FUNCS_2 = [('pm_decision_require_reader()', []), ('pm_decision_owner_call_begin()', []), ('pm_decision_owner_call_end()', []),
           ('pm_decision_writer_begin()', []), ('pm_decision_json(uuid)', []),
           ('pm_list_decisions(text[],uuid[],text[],text,text,integer,integer)', ['authenticated', 'service_role']),
           ('pm_get_decision_detail(uuid)', ['authenticated', 'service_role']),
           ('pm_list_item_decisions(uuid)', ['authenticated', 'service_role']),
           ('pm_decisions_waiting_count()', ['authenticated', 'service_role']),
           ('pm_create_decision(uuid,text,text,jsonb,text,text)', ['authenticated', 'service_role']),
           ('pm_add_decision_comment(uuid,text,text)', ['authenticated', 'service_role']),
           ('pm_withdraw_decision(uuid)', ['authenticated', 'service_role']),
           ('pm_answer_decision(uuid,text,text)', ['authenticated']),
           ('pm_reopen_decision(uuid)', ['authenticated'])]
FUNCS = FUNCS_1 + FUNCS_2
SECDEF = {f for f, g in FUNCS_2 if g}


def sqlarr(xs):
    return 'ARRAY[' + ', '.join("'" + x + "'" for x in xs) + ']::text[]'


# ------------------------------------------------------------------------------------------------ unit text helpers
OWNER_CLAIMS = """  PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', v_owner, 'role', 'authenticated')::text, true);
  PERFORM set_config('request.jwt.claim.sub', coalesce(v_owner::text, ''), true);
  PERFORM set_config('request.jwt.claim.role', 'authenticated', true);
"""


def claims(sub, role):
    return (f"  PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', {sub}, 'role', '{role}')::text, true);\n"
            f"  PERFORM set_config('request.jwt.claim.sub', coalesce(({sub})::text, ''), true);\n"
            f"  PERFORM set_config('request.jwt.claim.role', '{role}', true);\n")


RESET = """  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '', true);
  PERFORM set_config('request.jwt.claim.sub', '', true);
  PERFORM set_config('request.jwt.claim.role', '', true);
  PERFORM set_config('pm_decisions.owner_call', '', true);
"""

OBS_D = "(SELECT jsonb_build_object('status', d.status, 'choice', d.answer_choice, 'text', d.answer_text, 'source', d.answer_source, 'by_owner', d.answered_by IS NOT DISTINCT FROM v_owner AND d.answered_by IS NOT NULL, 'created_by_kind', d.created_by_kind, 'last_by', d.last_activity_by, 'last_kind', d.last_activity_kind, 'owner_act', d.last_owner_activity_at IS NOT NULL, 'events', (SELECT count(*) FROM public.pm_decision_events e WHERE e.decision_id = d.id), 'last_event', (SELECT e.event_type || ':' || e.actor_kind FROM public.pm_decision_events e WHERE e.decision_id = d.id ORDER BY e.created_at DESC, e.id DESC LIMIT 1)) FROM public.pm_decisions d WHERE d.id = {d})"
OBS_I = "(SELECT jsonb_build_object('status', i.status, 'hold', (SELECT h.prev_status FROM public.pm_decision_item_holds h WHERE h.item_id = i.id)) FROM public.pm_backlog_items i WHERE i.id = {i})"


def obs_d(var):
    return OBS_D.replace('{d}', var)


def obs_i(var):
    return OBS_I.replace('{i}', var)


OPT2 = """'[{"key":"A","label":"First"},{"key":"B","label":"Second"}]'::jsonb"""
OPT3 = """'[{"key":"A","label":"First","detail":"one"},{"key":"B","label":"Second"},{"key":"C","label":"Third"}]'::jsonb"""
FORGE_ANSWER = "UPDATE public.pm_decisions SET status = 'answered', answer_choice = 'A', answered_at = now(), answered_by = v_owner, answer_source = 'owner_portal' WHERE id = v_d1"

# Each unit: (uid, layer, body, expectation). layer A runs with the real session test, B after the harness swaps
# pm_decision_portal_session() to true. Expectations: ('ok', {path: value}) or ('refused', substring of the message).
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
  v := jsonb_build_object('d', {obs_d('v_d1')}, 'kind', (SELECT c.author_kind FROM public.pm_decision_comments c WHERE c.decision_id = v_d1 ORDER BY c.created_at DESC LIMIT 1));
""", ('ok', {'kind': 'agent', 'd.last_by': 'agent', 'd.last_kind': 'comment', 'd.owner_act': False, 'd.events': 1})),
    ('G5e', 'A', f"""  UPDATE public.pm_decisions SET options = {OPT3}, recommended_key = 'B' WHERE id = v_d1;
  v := jsonb_build_object('d', {obs_d('v_d1')});
""", ('ok', {'d.last_kind': 'edited', 'd.events': 2, 'd.last_event': 'edited:agent'})),
    ('G5f', 'A', f"""  UPDATE public.pm_decisions SET agent_seen_at = now() WHERE id = v_d1;
  v := jsonb_build_object('d', {obs_d('v_d1')});
""", ('ok', {'d.events': 2, 'd.last_kind': 'edited'})),
    ('G5g', 'A', f"""  UPDATE public.pm_decisions SET status = 'withdrawn' WHERE id = v_d2;
  v := jsonb_build_object('d', {obs_d('v_d2')}, 'item', {obs_i('v_item_a')});
""", ('ok', {'d.status': 'withdrawn', 'd.last_event': 'withdrawn:agent', 'item.status': 'waiting_for_user'})),
    ('G5h', 'A', "  UPDATE public.pm_decisions SET status = 'open' WHERE id = v_d2;\n", ('refused', 'owner answer refused')),
    ('G5c', 'A', """  INSERT INTO public.pm_comments (id, item_id, author_id, body) VALUES (gen_random_uuid(), v_item_a, v_owner, 'fx4292 tracker-style comment');
  v := jsonb_build_object('n', (SELECT count(*) FROM public.pm_comments c WHERE c.item_id = v_item_a));
""", ('ok', {'n': 1})),
    ('G5d', 'A', f"""  UPDATE public.pm_backlog_items SET status = 'testing' WHERE id = v_item_b;
  v := jsonb_build_object('item', {obs_i('v_item_b')});
""", ('ok', {'item.status': 'testing'})),
    ('G5i', 'A', """  v := jsonb_build_object('n', (SELECT count(*) FROM public.pm_decisions) + (SELECT count(*) FROM public.pm_decision_comments)
                            + (SELECT count(*) FROM public.pm_decision_events) + (SELECT count(*) FROM public.pm_decision_item_holds));
""", ('ok', {'n': 3 + 1 + 5 + 1})),
    # ---------------------------------------------------------------- G1: no owner answer from any non-owner path
    ('G1', 'A', f"  {FORGE_ANSWER};\n", ('refused', 'owner answer refused')),
    ('G1b', 'A', "  UPDATE public.pm_decisions SET answer_choice = 'A' WHERE id = v_d1;\n", ('refused', 'owner answer refused')),
    ('G1c', 'A', OWNER_CLAIMS + "  PERFORM set_config('pm_decisions.owner_call', 'on', true);\n"
     + "  UPDATE public.pm_decisions SET status = 'answered', answer_choice = 'A' WHERE id = v_d1;\n",
     ('refused', 'owner answer refused')),
    ('G1d', 'A', OWNER_CLAIMS + "  v := public.pm_answer_decision(v_d1, 'A', NULL);\n", ('refused', 'admin portal only')),
    ('G1d2', 'A', OWNER_CLAIMS + "  SET LOCAL ROLE authenticated;\n  v := public.pm_answer_decision(v_d1, 'A', NULL);\n",
     ('refused', 'admin portal only')),
    ('G1e', 'A', f"""  BEGIN
    SET LOCAL session_replication_role = replica;
    v := v || jsonb_build_object('replica_set', current_setting('session_replication_role') = 'replica');
  EXCEPTION WHEN OTHERS THEN
    v := v || jsonb_build_object('replica_set', false);
  END;
  {FORGE_ANSWER};
  IF (v ->> 'replica_set')::boolean THEN
    SET LOCAL session_replication_role = origin;
  END IF;
""", ('refused_replica', 'owner answer refused')),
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
    ('G1l', 'A', "  DELETE FROM public.pm_decision_item_holds WHERE item_id = v_item_a;\n",
     ('refused', 'written by the decision triggers only')),
    # ---------------------------------------------------------------- G2: no owner-attributed comment or event
    ('G2a', 'A', "  INSERT INTO public.pm_decision_comments (decision_id, body, author_kind) VALUES (v_d1, 'forged', 'owner');\n",
     ('refused', 'owner-attributed comment refused')),
    ('G2b', 'A', "  INSERT INTO public.pm_decision_comments (decision_id, body, author_id) VALUES (v_d1, 'forged', v_owner);\n",
     ('refused', 'owner-attributed comment refused')),
    ('G2c', 'A', "  INSERT INTO public.pm_decision_events (decision_id, event_type, actor_kind, actor_id) VALUES (v_d1, 'answered', 'owner', v_owner);\n",
     ('refused', 'pm_decision_events guard')),
    ('G2c2', 'A', "  INSERT INTO public.pm_decision_events (decision_id, event_type, actor_kind) VALUES (v_d1, 'edited', 'agent');\n",
     ('refused', 'written by the decision triggers only')),
    ('G2d', 'A', f"  INSERT INTO public.pm_decisions (item_id, title, options, created_by_kind) VALUES (v_item_b, 'fx4292 forged', {OPT2}, 'owner');\n",
     ('refused', 'owner attribution refused')),
    ('G2e', 'A', "  UPDATE public.pm_decision_comments SET body = 'changed' WHERE decision_id = v_d1;\n",
     ('refused', 'never changed or deleted')),
    ('G2f', 'A', "  UPDATE public.pm_decisions SET last_owner_activity_at = now() WHERE id = v_d1;\n",
     ('refused', 'activity columns')),
    ('G2g', 'A', OWNER_CLAIMS + "  PERFORM set_config('pm_decisions.owner_call', 'on', true);\n"
     + "  INSERT INTO public.pm_decision_comments (decision_id, body, author_label) VALUES (v_d1, 'forged claims', 'fx lane') RETURNING author_kind INTO t;\n"
     + "  v := jsonb_build_object('kind', t);\n", ('ok', {'kind': 'agent'})),
    # ---------------------------------------------------------------- G4: a signed-in user who is not internal
    ('G4a', 'A', claims('v_stranger', 'authenticated') + "  SET LOCAL ROLE authenticated;\n  v := public.pm_list_decisions();\n",
     ('refused', 'internal role required')),
    ('G4b', 'A', claims('v_stranger', 'authenticated') + "  SET LOCAL ROLE authenticated;\n"
     + "  v := jsonb_build_object('n', (SELECT count(*) FROM public.pm_decisions) + (SELECT count(*) FROM public.pm_decision_comments));\n",
     ('ok', {'n': 0})),
    ('G4c', 'A', claims('v_stranger', 'authenticated') + "  SET LOCAL ROLE authenticated;\n"
     + f"  INSERT INTO public.pm_decisions (item_id, title, options) VALUES (v_item_b, 'fx4292 stranger', {OPT2});\n",
     ('refused', 'permission denied')),
    ('G4d', 'A', claims('v_stranger', 'authenticated') + "  SET LOCAL ROLE authenticated;\n  v := public.pm_answer_decision(v_d1, 'A', NULL);\n",
     ('refused', 'internal role required')),
    # ---------------------------------------------------------------- G6: grants, PUBLIC, anon, trigger modes
    ('G6a', 'A', None, ('ok', {'anon_table': [], 'anon_func': [], 'anon_seq': []})),
    ('G6b', 'A', None, ('ok', {'auth_table': sorted(f'{t}:SELECT' for t in TABLES),
                               'auth_func': sorted(f for f, g in FUNCS if 'authenticated' in g),
                               'svc_table': sorted(f'{t}:SELECT' for t in TABLES),
                               'svc_func': sorted(f for f, g in FUNCS if 'service_role' in g),
                               'auth_seq': [], 'public_func': []})),
    ('G6c', 'A', None, ('ok', {'not_always': [], 'rls_off': [], 'secdef': sorted(SECDEF), 'bad_path': []})),
    ('G6d', 'A', claims('NULL::uuid', 'anon') + "  SET LOCAL ROLE anon;\n  v := public.pm_list_decisions();\n",
     ('refused', 'permission denied')),
    ('G6e', 'A', claims('NULL::uuid', 'anon') + "  SET LOCAL ROLE anon;\n  v := jsonb_build_object('n', (SELECT count(*) FROM public.pm_decisions));\n",
     ('refused', 'permission denied')),
    # ---------------------------------------------------------------- layer B: the portal session test forced true
    ('B0', 'B', """  CREATE OR REPLACE FUNCTION public.pm_decision_portal_session() RETURNS boolean LANGUAGE sql STABLE SET search_path = '' AS $sw$ SELECT true $sw$;
  v := jsonb_build_object('swapped', (SELECT p.prosrc FROM pg_catalog.pg_proc p WHERE p.oid = 'public.pm_decision_portal_session()'::regprocedure) LIKE '%true%');
""", ('ok', {'swapped': True})),
    ('G3a', 'B', OWNER_CLAIMS + "  SET LOCAL ROLE authenticated;\n  v := jsonb_build_object('rpc', public.pm_answer_decision(v_d1, 'B', NULL) ->> 'status');\n  RESET ROLE;\n"
     + f"  v := v || jsonb_build_object('d', {obs_d('v_d1')}, 'item', {obs_i('v_item_a')}, 'flag', coalesce(current_setting('pm_decisions.owner_call', true), ''));\n",
     ('ok', {'rpc': 'answered', 'd.status': 'answered', 'd.choice': 'B', 'd.source': 'owner_portal', 'd.by_owner': True,
             'd.last_by': 'owner', 'd.owner_act': True, 'd.last_event': 'answered:owner', 'item.status': 'in_progress',
             'item.hold': None, 'flag': ''})),
    ('G3b', 'B', OWNER_CLAIMS + "  SET LOCAL ROLE authenticated;\n  PERFORM public.pm_answer_decision(v_d1, 'other', '  a different way  ');\n  RESET ROLE;\n"
     + f"  v := jsonb_build_object('d', {obs_d('v_d1')});\n",
     ('ok', {'d.status': 'answered', 'd.choice': 'other', 'd.text': 'a different way', 'd.last_event': 'answer_changed:owner'})),
    ('G3c', 'B', OWNER_CLAIMS + "  SET LOCAL ROLE authenticated;\n  PERFORM public.pm_answer_decision(v_d1, 'other', '   ');\n",
     ('refused', 'Other needs a text')),
    ('G3c2', 'B', OWNER_CLAIMS + "  SET LOCAL ROLE authenticated;\n  PERFORM public.pm_answer_decision(v_d1, 'Z', NULL);\n",
     ('refused', 'Unknown option')),
    ('G3d', 'B', OWNER_CLAIMS + "  SET LOCAL ROLE authenticated;\n  PERFORM public.pm_reopen_decision(v_d1);\n  RESET ROLE;\n"
     + f"  v := jsonb_build_object('d', {obs_d('v_d1')}, 'item', {obs_i('v_item_a')});\n",
     ('ok', {'d.status': 'open', 'd.choice': None, 'd.source': None, 'd.last_event': 'reopened:owner',
             'item.status': 'waiting_for_user', 'item.hold': 'in_progress'})),
    ('G3e', 'B', OWNER_CLAIMS + "  SET LOCAL ROLE authenticated;\n  v := jsonb_build_object('c', public.pm_add_decision_comment(v_d1, 'owner note', 'ignored') ->> 'author_kind');\n  RESET ROLE;\n"
     + f"  v := v || jsonb_build_object('d', {obs_d('v_d1')});\n",
     ('ok', {'c': 'owner', 'd.last_by': 'owner', 'd.last_kind': 'comment', 'd.owner_act': True})),
    ('G3f', 'B', OWNER_CLAIMS + "  SET LOCAL ROLE authenticated;\n  PERFORM public.pm_answer_decision(v_d1, 'A', NULL);\n  PERFORM public.pm_reopen_decision(v_d2);\n  RESET ROLE;\n"
     + f"  v := jsonb_build_object('d1', {obs_d('v_d1')}, 'd2', {obs_d('v_d2')}, 'item', {obs_i('v_item_a')});\n",
     ('ok', {'d1.status': 'answered', 'd1.choice': 'A', 'd2.status': 'open', 'd2.last_event': 'reopened:owner',
             'item.status': 'waiting_for_user', 'item.hold': 'in_progress'})),
    ('G3g', 'B', OWNER_CLAIMS + "  SET LOCAL ROLE authenticated;\n  PERFORM public.pm_withdraw_decision(v_d2);\n"
     + "  v := jsonb_build_object('created_kind', public.pm_create_decision(v_item_b, 'fx4292 by owner', '', " + OPT2 + ", NULL, NULL) ->> 'created_by_kind');\n  RESET ROLE;\n"
     + f"  v := v || jsonb_build_object('d2', {obs_d('v_d2')}, 'item', {obs_i('v_item_a')}, 'item_b', {obs_i('v_item_b')});\n",
     ('ok', {'d2.status': 'withdrawn', 'd2.last_event': 'withdrawn:owner', 'item.status': 'in_progress', 'item.hold': None,
             'created_kind': 'owner', 'item_b.status': 'waiting_for_user', 'item_b.hold': 'testing'})),
    ('G1m', 'B', f"  UPDATE public.pm_decisions SET options = {OPT2} WHERE id = v_d1;\n", ('refused', 'content is fixed')),
    ('G1m2', 'B', "  UPDATE public.pm_decisions SET status = 'open', answer_choice = NULL, answered_at = NULL, answered_by = NULL, answer_source = NULL WHERE id = v_d1;\n",
     ('refused', 'owner answer refused')),
    ('G1m3', 'B', "  DELETE FROM public.pm_decision_comments WHERE decision_id = v_d1;\n", ('refused', 'never changed or deleted')),
    ('G1n', 'B', OWNER_CLAIMS + "  UPDATE public.pm_decisions SET answer_choice = 'B' WHERE id = v_d1;\n",
     ('refused', 'owner answer refused')),
    ('G1o', 'B', claims('NULL::uuid', 'service_role') + "  SET LOCAL ROLE service_role;\n  v := public.pm_answer_decision(v_d3, 'A', NULL);\n",
     ('refused', 'permission denied')),
    ('G1p', 'B', claims('NULL::uuid', 'service_role') + "  SET LOCAL ROLE service_role;\n"
     + "  v := jsonb_build_object('c', public.pm_add_decision_comment(v_d3, 'machine note', 'ci') ->> 'author_kind');\n",
     ('ok', {'c': 'agent'})),
    ('G4e', 'B', claims('v_stranger', 'authenticated') + "  SET LOCAL ROLE authenticated;\n  v := public.pm_answer_decision(v_d3, 'A', NULL);\n",
     ('refused', 'internal role required')),
    ('G4f', 'B', claims('NULL::uuid', 'authenticated') + "  SET LOCAL ROLE authenticated;\n  v := public.pm_answer_decision(v_d3, 'A', NULL);\n",
     ('refused', 'internal role required')),
    ('G4g', 'B', claims('v_owner', 'anon') + "  SET LOCAL ROLE authenticated;\n  v := public.pm_answer_decision(v_d3, 'A', NULL);\n",
     ('refused', 'internal role required')),
    ('G4h', 'B', claims('v_stranger', 'authenticated') + "  SET LOCAL ROLE authenticated;\n  v := public.pm_get_decision_detail(v_d1);\n",
     ('refused', 'internal role required')),
    # ---------------------------------------------------------------- L: the reads the pages use (as the owner)
    ('L1', 'B', OWNER_CLAIMS + """  SET LOCAL ROLE authenticated;
  t := public.pm_list_decisions()::text;
  v := jsonb_build_object('total', (t::jsonb ->> 'total')::int, 'open', (t::jsonb ->> 'open')::int,
                          'order', (SELECT jsonb_agg(x ->> 'status' ORDER BY o) FROM jsonb_array_elements(t::jsonb -> 'decisions') WITH ORDINALITY AS a(x, o)));
  v := v || jsonb_build_object('answered', (public.pm_list_decisions(p_status => ARRAY['answered']) ->> 'total')::int,
    'item_a', (public.pm_list_decisions(p_item_ids => ARRAY[v_item_a]) ->> 'total')::int,
    'owner_last', (public.pm_list_decisions(p_last_by => ARRAY['owner']) ->> 'total')::int,
    'search', (public.pm_list_decisions(p_search => 'D-' || (SELECT d.decision_number FROM public.pm_decisions d WHERE d.id = v_d1)) -> 'decisions' -> 0 ->> 'id') = v_d1::text,
    'by_item', (SELECT jsonb_agg(x ->> 'title' ORDER BY o) FROM jsonb_array_elements(public.pm_list_decisions(p_sort => 'item') -> 'decisions') WITH ORDINALITY AS a(x, o)),
    'page', jsonb_array_length(public.pm_list_decisions(p_limit => 2, p_offset => 3) -> 'decisions'));
  RESET ROLE;
""", ('ok', {'total': 4, 'open': 2, 'order': ['open', 'open', 'answered', 'withdrawn'], 'answered': 1, 'item_a': 2,
             'owner_last': 3, 'search': True, 'page': 1})),
    ('L2', 'B', OWNER_CLAIMS + """  SET LOCAL ROLE authenticated;
  t := public.pm_get_decision_detail(v_d1)::text;
  v := jsonb_build_object('comments', jsonb_array_length(t::jsonb -> 'comments'), 'events', jsonb_array_length(t::jsonb -> 'events'),
    'related', jsonb_array_length(t::jsonb -> 'related'), 'answer_label', t::jsonb -> 'decision' -> 'answer' ->> 'label',
    'panel', (public.pm_list_item_decisions(v_item_a) ->> 'open')::int,
    'panel_n', jsonb_array_length(public.pm_list_item_decisions(v_item_a) -> 'decisions'),
    'badge', public.pm_decisions_waiting_count());
  RESET ROLE;
""", ('ok', {'comments': 3, 'events': 6, 'related': 1, 'answer_label': 'First', 'panel': 0, 'panel_n': 2,
             'badge': {'open': 2, 'agent_wrote_last': 1}})),
]

UID = [u[0] for u in UNITS]
assert len(UID) == len(set(UID))

G6_SQL = {
    'G6a': f"""  v := jsonb_build_object(
    'anon_table', coalesce((SELECT jsonb_agg(t || ':' || p ORDER BY t || ':' || p COLLATE "C") FROM unnest({sqlarr(TABLES)}) t, unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p
                            WHERE has_table_privilege('anon', 'public.' || t, p)), '[]'::jsonb),
    'anon_func', coalesce((SELECT jsonb_agg(f ORDER BY f COLLATE "C") FROM unnest({sqlarr([f for f, _ in FUNCS])}) f WHERE has_function_privilege('anon', ('public.' || f)::regprocedure, 'EXECUTE')), '[]'::jsonb),
    'anon_seq', coalesce((SELECT jsonb_agg(p) FROM unnest(ARRAY['USAGE','SELECT','UPDATE']) p WHERE has_sequence_privilege('anon', 'public.pm_decisions_decision_number_seq', p)), '[]'::jsonb));
""",
    'G6b': f"""  v := jsonb_build_object(
    'auth_table', coalesce((SELECT jsonb_agg(t || ':' || p ORDER BY t || ':' || p COLLATE "C") FROM unnest({sqlarr(TABLES)}) t, unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p
                            WHERE has_table_privilege('authenticated', 'public.' || t, p)), '[]'::jsonb),
    'svc_table', coalesce((SELECT jsonb_agg(t || ':' || p ORDER BY t || ':' || p COLLATE "C") FROM unnest({sqlarr(TABLES)}) t, unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p
                            WHERE has_table_privilege('service_role', 'public.' || t, p)), '[]'::jsonb),
    'auth_func', coalesce((SELECT jsonb_agg(f ORDER BY f COLLATE "C") FROM unnest({sqlarr([f for f, _ in FUNCS])}) f WHERE has_function_privilege('authenticated', ('public.' || f)::regprocedure, 'EXECUTE')), '[]'::jsonb),
    'svc_func', coalesce((SELECT jsonb_agg(f ORDER BY f COLLATE "C") FROM unnest({sqlarr([f for f, _ in FUNCS])}) f WHERE has_function_privilege('service_role', ('public.' || f)::regprocedure, 'EXECUTE')), '[]'::jsonb),
    'auth_seq', coalesce((SELECT jsonb_agg(p) FROM unnest(ARRAY['USAGE','SELECT','UPDATE']) p WHERE has_sequence_privilege('authenticated', 'public.pm_decisions_decision_number_seq', p)), '[]'::jsonb),
    'public_func', coalesce((SELECT jsonb_agg(f ORDER BY f COLLATE "C") FROM unnest({sqlarr([f for f, _ in FUNCS])}) f
                             WHERE EXISTS (SELECT 1 FROM pg_catalog.pg_proc p, aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
                                           WHERE p.oid = ('public.' || f)::regprocedure AND a.grantee = 0 AND a.privilege_type = 'EXECUTE')), '[]'::jsonb));
""",
    'G6c': f"""  v := jsonb_build_object(
    'not_always', coalesce((SELECT jsonb_agg(tg.tgname::text ORDER BY tg.tgname::text COLLATE "C") FROM pg_catalog.pg_trigger tg
                            WHERE tg.tgrelid IN ({', '.join(f"'public.{t}'::regclass" for t in TABLES)}) AND NOT tg.tgisinternal AND tg.tgenabled <> 'A'), '[]'::jsonb),
    'rls_off', coalesce((SELECT jsonb_agg(c.relname::text) FROM pg_catalog.pg_class c WHERE c.oid IN ({', '.join(f"'public.{t}'::regclass" for t in TABLES)}) AND NOT c.relrowsecurity), '[]'::jsonb),
    'secdef', coalesce((SELECT jsonb_agg(f ORDER BY f COLLATE "C") FROM unnest({sqlarr([f for f, _ in FUNCS])}) f, pg_catalog.pg_proc p WHERE p.oid = ('public.' || f)::regprocedure AND p.prosecdef), '[]'::jsonb),
    'bad_path', coalesce((SELECT jsonb_agg(f ORDER BY f COLLATE "C") FROM unnest({sqlarr([f for f, _ in FUNCS])}) f, pg_catalog.pg_proc p WHERE p.oid = ('public.' || f)::regprocedure
                          AND NOT coalesce(p.proconfig, '{{}}') @> ARRAY['search_path=""']), '[]'::jsonb));
""",
}

# ------------------------------------------------------------------------------------------------ mutants
# (name, statements run after the migrations and before the main block, proof expression (true = applied), red units)
MUTANTS = [
    ('m1-guard-off', "DROP TRIGGER pm_decisions_guard ON public.pm_decisions;\nDROP TRIGGER pm_decision_comments_guard ON public.pm_decision_comments;\nDROP TRIGGER pm_decision_events_guard ON public.pm_decision_events;\n",
     "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgname IN ('pm_decisions_guard', 'pm_decision_comments_guard', 'pm_decision_events_guard'))",
     ['G1', 'G2a', 'G2c']),
    ('m2-session-check-off', "CREATE OR REPLACE FUNCTION public.pm_decision_portal_session() RETURNS boolean LANGUAGE sql STABLE SET search_path = '' AS $mut$ SELECT true $mut$;\n",
     "(SELECT p.prosrc FROM pg_catalog.pg_proc p WHERE p.oid = 'public.pm_decision_portal_session()'::regprocedure) LIKE '%true%'",
     ['G1c', 'G1d', 'G1d2']),
    ('m3-internal-check-off', "CREATE OR REPLACE FUNCTION public.pm_decision_caller_is_internal() RETURNS boolean LANGUAGE sql STABLE SET search_path = '' AS $mut$ SELECT auth.uid() IS NOT NULL $mut$;\n",
     "(SELECT p.prosrc FROM pg_catalog.pg_proc p WHERE p.oid = 'public.pm_decision_caller_is_internal()'::regprocedure) NOT LIKE '%internal_roles%'",
     ['G4a', 'G4e']),
    ('m4-revoke-dropped', "GRANT EXECUTE ON FUNCTION public.pm_list_decisions(text[], uuid[], text[], text, text, integer, integer) TO anon;\nGRANT SELECT ON TABLE public.pm_decisions TO anon;\n",
     "has_function_privilege('anon', 'public.pm_list_decisions(text[],uuid[],text[],text,text,integer,integer)'::regprocedure, 'EXECUTE') AND has_table_privilege('anon', 'public.pm_decisions', 'SELECT')",
     ['G6a', 'G6e']),
    ('m5-not-always', "ALTER TABLE public.pm_decisions ENABLE TRIGGER pm_decisions_guard;\n",
     "(SELECT t.tgenabled FROM pg_catalog.pg_trigger t WHERE t.tgname = 'pm_decisions_guard') = 'O'",
     ['G1e']),
    ('m6-flag-check-off', "CREATE OR REPLACE FUNCTION public.pm_decision_owner_path() RETURNS boolean LANGUAGE sql STABLE SET search_path = '' AS $mut$ SELECT public.pm_decision_portal_session() AND auth.role() = 'authenticated' AND public.pm_decision_caller_is_internal() $mut$;\n",
     "(SELECT p.prosrc FROM pg_catalog.pg_proc p WHERE p.oid = 'public.pm_decision_owner_path()'::regprocedure) NOT LIKE '%owner_call%'",
     ['G1n']),
    ('m7-depth-check-off', "CREATE OR REPLACE FUNCTION public.pm_decision_trigger_only() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $mut$ BEGIN IF TG_OP = 'DELETE' THEN RETURN OLD; END IF; IF TG_TABLE_NAME = 'pm_decision_events' AND NEW.actor_kind = 'owner' AND NOT public.pm_decision_owner_path() THEN RAISE EXCEPTION 'owner-attributed event refused'; END IF; RETURN NEW; END $mut$;\n",
     "(SELECT p.prosrc FROM pg_catalog.pg_proc p WHERE p.oid = 'public.pm_decision_trigger_only()'::regprocedure) NOT LIKE '%pg_trigger_depth%'",
     ['G2c2', 'G1l']),
]
MUT_BY = {f'm{i + 1}': m for i, m in enumerate(MUTANTS)}


# ------------------------------------------------------------------------------------------------ the call texts
def unit_sql(uid, body):
    body = G6_SQL.get(uid, body)
    return f"""  -- UNIT {uid}
  v := '{{}}'::jsonb;
  BEGIN
{body}{RESET}    r := r || jsonb_build_object('{uid}', jsonb_build_object('res', 'ok', 'v', v));
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT;
    r := r || jsonb_build_object('{uid}', jsonb_build_object('res', 'err', 'state', e_state, 'msg', left(e_msg, 300), 'v', v));
  END;
{RESET}"""


def main_block(proof):
    units = ''.join(unit_sql(u, b) for u, _, b, _ in UNITS)
    return f"""DO $main$
DECLARE
  r jsonb := '{{}}'::jsonb;
  v jsonb;
  t text;
  e_state text;
  e_msg text;
  v_owner uuid;
  v_stranger uuid := md5('fx4292 stranger, not a user')::uuid;
  v_item_a uuid;
  v_item_b uuid;
  v_item_c uuid;
  v_d1 uuid;
  v_d2 uuid;
  v_d3 uuid;
BEGIN
  r := r || jsonb_build_object('mutation_applied', {proof}, 'session_user', session_user::text, 'current_user', current_user::text);
  SELECT ir.user_id INTO v_owner FROM public.internal_roles ir JOIN auth.users u ON u.id = ir.user_id ORDER BY ir.created_at, ir.user_id LIMIT 1;
  r := r || jsonb_build_object('owner_found', v_owner IS NOT NULL,
                               'stranger_internal', EXISTS (SELECT 1 FROM public.internal_roles ir WHERE ir.user_id = v_stranger));
  INSERT INTO public.pm_backlog_items (title, status) VALUES ('fx4292 item a', 'in_progress') RETURNING id INTO v_item_a;
  INSERT INTO public.pm_backlog_items (title, status) VALUES ('fx4292 item b', 'pending') RETURNING id INTO v_item_b;
  INSERT INTO public.pm_backlog_items (title, status) VALUES ('fx4292 item c', 'waiting_for_user') RETURNING id INTO v_item_c;
{units}  RAISE EXCEPTION '{MARK} %', r::text;
END
$main$;
"""


def call_text(name, mutation='', proof='NULL::boolean'):
    head = (f"-- {name}.sql (generated by {REL}/gen.py; do not hand-edit). ROLLED BACK: the main block ends in RAISE.\n"
            f"-- Migrations inline: {MIG1} md5 {md5(rd(MIG1))}, {MIG2} md5 {md5(rd(MIG2))}.\n")
    mig = rd(MIG1) + '\n' + rd(MIG2) + '\n'
    mut = ('-- MUTATION\n' + mutation) if mutation else ''
    return head + TIMEOUTS + GUARD + mig + mut + main_block(proof)


S0 = f"""-- harness-4292-s0-structure.sql (generated by {REL}/gen.py; do not hand-edit). ROLLED BACK; no migration.
{TIMEOUTS}{GUARD}DO $s0$
DECLARE r jsonb := '{{}}'::jsonb; ok boolean;
BEGIN
  r := r || jsonb_build_object(
    'server', current_setting('server_version'),
    'session_user', session_user::text, 'current_user', current_user::text,
    'session_user_super', (SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = session_user),
    'authenticator_exists', EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'authenticator'),
    'member_of', (SELECT jsonb_object_agg(x, pg_has_role(session_user, x, 'MEMBER')) FROM unnest(ARRAY['authenticated', 'anon', 'service_role', 'authenticator']) x),
    'postgrest_sessions', coalesce((SELECT jsonb_object_agg(u, n) FROM (SELECT coalesce(a.usename::text, '?') u, count(*) n FROM pg_catalog.pg_stat_activity a
                                    WHERE a.application_name ILIKE 'postgrest%' GROUP BY 1) s), '{{}}'::jsonb),
    'status_checks', coalesce((SELECT jsonb_agg(pg_catalog.pg_get_constraintdef(c.oid)) FROM pg_catalog.pg_constraint c
                              WHERE c.conrelid = 'public.pm_backlog_items'::regclass AND c.contype = 'c'), '[]'::jsonb),
    'item_triggers', coalesce((SELECT jsonb_agg(jsonb_build_object('name', t.tgname, 'enabled', t.tgenabled, 'def', pg_catalog.pg_get_triggerdef(t.oid)) ORDER BY t.tgname)
                              FROM pg_catalog.pg_trigger t WHERE t.tgrelid = 'public.pm_backlog_items'::regclass AND NOT t.tgisinternal), '[]'::jsonb),
    'item_notnull_nodefault', coalesce((SELECT jsonb_agg(a.attname ORDER BY a.attnum) FROM pg_catalog.pg_attribute a
                              WHERE a.attrelid = 'public.pm_backlog_items'::regclass AND a.attnum > 0 AND NOT a.attisdropped AND a.attnotnull
                                AND NOT a.atthasdef AND a.attidentity = '' AND a.attgenerated = ''), '[]'::jsonb),
    'item_rows', (SELECT count(*) FROM public.pm_backlog_items),
    'internal_users', (SELECT count(*) FROM public.internal_roles ir JOIN auth.users u ON u.id = ir.user_id),
    'item_functions', coalesce((SELECT jsonb_object_agg(p.oid::regprocedure::text, md5(p.prosrc)) FROM pg_catalog.pg_proc p
                              WHERE p.pronamespace = 'public'::regnamespace AND p.prosrc LIKE '%pm_backlog_items%'), '{{}}'::jsonb),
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
  'item_triggers', coalesce((SELECT jsonb_agg(jsonb_build_object('name', t.tgname, 'enabled', t.tgenabled, 'def', pg_catalog.pg_get_triggerdef(t.oid)) ORDER BY t.tgname)
                            FROM pg_catalog.pg_trigger t WHERE t.tgrelid = 'public.pm_backlog_items'::regclass AND NOT t.tgisinternal), '[]'::jsonb),
  'item_functions', coalesce((SELECT jsonb_object_agg(p.oid::regprocedure::text, md5(p.prosrc)) FROM pg_catalog.pg_proc p
                            WHERE p.pronamespace = 'public'::regnamespace AND p.prosrc LIKE '%pm_backlog_items%'), '{{}}'::jsonb),
  'status_checks', coalesce((SELECT jsonb_agg(pg_catalog.pg_get_constraintdef(c.oid)) FROM pg_catalog.pg_constraint c
                            WHERE c.conrelid = 'public.pm_backlog_items'::regclass AND c.contype = 'c'), '[]'::jsonb),
  'decision_triggers', coalesce((SELECT jsonb_object_agg(t.tgname, t.tgenabled) FROM pg_catalog.pg_trigger t
                            WHERE t.tgrelid IN ({', '.join(f"'public.{t}'::regclass" for t in TABLES)}) AND NOT t.tgisinternal), '{{}}'::jsonb),
  'functions', coalesce((SELECT jsonb_object_agg(f, jsonb_build_object('md5', md5(p.prosrc), 'secdef', p.prosecdef, 'config', p.proconfig,
                            'anon', has_function_privilege('anon', p.oid, 'EXECUTE'), 'authenticated', has_function_privilege('authenticated', p.oid, 'EXECUTE'),
                            'service_role', has_function_privilege('service_role', p.oid, 'EXECUTE')))
                          FROM unnest({sqlarr([f for f, _ in FUNCS])}) f JOIN pg_catalog.pg_proc p ON p.oid = pg_catalog.to_regprocedure('public.' || f)), '{{}}'::jsonb),
  'tables', coalesce((SELECT jsonb_object_agg(c.relname, jsonb_build_object('rls', c.relrowsecurity, 'acl', c.relacl::text[]))
                     FROM pg_catalog.pg_class c WHERE c.oid IN ({', '.join(f"pg_catalog.to_regclass('public.{t}')" for t in TABLES)})), '{{}}'::jsonb),
  'rows', jsonb_build_object('decisions', (SELECT count(*) FROM public.pm_decisions), 'holds', (SELECT count(*) FROM public.pm_decision_item_holds)),
  'ledger_4292', coalesce((SELECT jsonb_agg(m.version ORDER BY m.version) FROM supabase_migrations.schema_migrations m WHERE m.version LIKE '20261222%'), '[]'::jsonb)
)::text AS answer;
"""


def postcheck(version):
    if version == V1:
        trig = ' AND '.join(f"coalesce((SELECT t.tgenabled FROM pg_catalog.pg_trigger t WHERE t.tgrelid = 'public.{tb}'::regclass AND t.tgname = '{tg}'), '-') = 'A'"
                            for tb, tg in TRIGGERS)
        tabs = ' AND '.join(f"(SELECT c.relrowsecurity FROM pg_catalog.pg_class c WHERE c.oid = 'public.{t}'::regclass)"
                            f" AND NOT has_table_privilege('anon', 'public.{t}', 'SELECT') AND NOT has_table_privilege('authenticated', 'public.{t}', 'TRUNCATE')"
                            f" AND NOT has_table_privilege('authenticated', 'public.{t}', 'INSERT')" for t in TABLES)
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
  IF NOT ({trig}) THEN RAISE EXCEPTION 'POST-CHECK {version} FAILED: a guard trigger is missing or not ENABLE ALWAYS'; END IF;
  IF NOT ({tabs}) THEN RAISE EXCEPTION 'POST-CHECK {version} FAILED: RLS or a table grant'; END IF;
  IF NOT ({fn}) THEN RAISE EXCEPTION 'POST-CHECK {version} FAILED: a function grant'; END IF;
END
$post4292_{version}$;
"""


def apply_text(version, name, mig):
    t = rd(mig)
    return (f"-- apply-{version}.sql (generated by {REL}/gen.py; do not hand-edit). COMMITTING.\n"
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
             + ''.join(f"DROP TABLE public.{t};\n" for t in reversed(TABLES))
             + ''.join(drop_fn(f) for f, _ in reversed(FUNCS_1))
             + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V1}';\n")


def outputs():
    out = {f'{REL}/harness-4292-s0-structure.sql': S0,
           f'{REL}/harness-4292-c1-controls.sql': call_text('harness-4292-c1-controls'),
           f'{REL}/apply-{V1}.sql': apply_text(V1, N1, MIG1),
           f'{REL}/apply-{V2}.sql': apply_text(V2, N2, MIG2),
           f'{REL}/rollback-{V1}.sql': ROLLBACK1,
           f'{REL}/rollback-{V2}.sql': ROLLBACK2,
           f'{REL}/final-check-4292.sql': FINAL}
    for key, (name, stmts, proof, _) in MUT_BY.items():
        fn = f'harness-4292-{name}'
        out[f'{REL}/{fn}.sql'] = call_text(fn, stmts, proof)
    return out


# ------------------------------------------------------------------------------------------------ static rules
ALLOWED_WRITES = {'pm_decisions', 'pm_decision_comments', 'pm_decision_events', 'pm_decision_item_holds',
                  'pm_backlog_items', 'pm_comments'}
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
    last = code.rstrip()
    if not re.search(rf"RAISE EXCEPTION '{MARK} %', r::text;\s*END\s*\$(main|s0)\$;$", last):
        p.append(f'{name}: the answer RAISE is not the last statement')
    if 'harness-4292-s0' not in name:
        mig = rd(MIG1) + '\n' + rd(MIG2) + '\n'
        if mig not in t:
            p.append(f'{name}: the migration text is not inline byte for byte')
        units = code.split('DO $main$', 1)[1] if 'DO $main$' in code else ''
        for m in re.finditer(r'\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM|TRUNCATE)\s+(?:public\.)?(\w+)', units, re.I):
            if m.group(2) not in ALLOWED_WRITES:
                p.append(f'{name}: writes {m.group(2)}')
        for m in re.finditer(r'\bTRUNCATE\s+(\S+)', units, re.I):
            if m.group(1).rstrip(';') != 'public.pm_decision_events':
                p.append(f'{name}: TRUNCATE of {m.group(1)}')
        for m in re.finditer(r'\b(?:UPDATE\s+public\.pm_backlog_items[^;]*)', units, re.I):
            if not re.search(r'WHERE id = v_item_[abc]\b', m.group(0)):
                p.append(f'{name}: pm_backlog_items UPDATE not keyed by a fixture item')
        for m in re.finditer(r'\b(?:CREATE\s+OR\s+REPLACE\s+FUNCTION|DROP\s+TRIGGER|ALTER\s+TABLE|GRANT|REVOKE|DROP\s+FUNCTION|DROP\s+TABLE)\s+[^;]*', units, re.I):
            if 'pm_decision' not in m.group(0):
                p.append(f'{name}: DDL outside the 4292 objects: {m.group(0)[:60]}')
        mutpart = strip_comments(t.split('-- MUTATION', 1)[1].split('DO $main$')[0]) if '-- MUTATION' in t else ''
        for st in [s.strip() for s in mutpart.split(';\n') if s.strip()]:
            if 'pm_decision' not in st and 'pm_list_decisions' not in st:
                p.append(f'{name}: mutation outside the 4292 objects: {st[:60]}')
    return p


def mig_problems():
    """Rules on the two migration files themselves."""
    p = []
    for mig in (MIG1, MIG2):
        t = strip_comments(rd(mig))
        for m in re.finditer(r'\b(ALTER\s+TABLE|DROP\s+\w+|CREATE\s+(?:OR\s+REPLACE\s+)?(?:FUNCTION|TRIGGER|TABLE|INDEX|POLICY))\s+("[^"]+"|\S+)', t, re.I):
            if 'pm_decision' not in m.group(2) and not re.match(r'(pm_list_decisions|pm_get_decision_detail|pm_list_item_decisions|pm_create_decision|pm_add_decision_comment|pm_withdraw_decision|pm_answer_decision|pm_reopen_decision|idx_pm_decision)', m.group(2).replace('public.', '').strip('"')) \
               and not m.group(2).startswith('"Internal users can read pm_decision'):
                p.append(f'{mig}: DDL on a non-4292 object: {m.group(0)[:80]}')
        if re.search(r'CREATE\s+OR\s+REPLACE', t, re.I):
            p.append(f'{mig}: CREATE OR REPLACE (only new objects)')
        for m in re.finditer(r'CREATE FUNCTION public\.(\w+)\(([^)]*)\)(.*?)\$fn\$;\n(REVOKE[^\n]*\n)?(GRANT[^\n]*\n)?', t, re.S):
            name, rest, revoke, grant = m.group(1), m.group(3), m.group(4) or '', m.group(5) or ''
            if "SET search_path = ''" not in rest.split('AS $fn$')[0]:
                p.append(f'{mig}: {name} lacks SET search_path')
            if not revoke.startswith(f'REVOKE ALL ON FUNCTION public.{name}(') or 'FROM PUBLIC, anon, authenticated, service_role' not in revoke:
                p.append(f'{mig}: {name} lacks its REVOKE right after the statement')
            if 'SECURITY DEFINER' in rest.split('AS $fn$')[0]:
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
                p.append(f'{mig}: private helper {name} has a GRANT')
        declared = set(re.findall(r'CREATE FUNCTION public\.(\w+)\(', t))
        listed = {f.split('(')[0] for f, _ in (FUNCS_1 if mig == MIG1 else FUNCS_2)}
        if declared != listed:
            p.append(f'{mig}: functions {sorted(declared ^ listed)} differ from the generator list')
    t1 = strip_comments(rd(MIG1))
    for tb, tg in TRIGGERS:
        if f'ALTER TABLE public.{tb} ENABLE ALWAYS TRIGGER {tg};' not in t1:
            p.append(f'{MIG1}: {tg} is not ENABLE ALWAYS')
    for tb in TABLES:
        if f'ALTER TABLE public.{tb} ENABLE ROW LEVEL SECURITY;' not in t1:
            p.append(f'{MIG1}: {tb} without RLS')
    if not re.search(r'REVOKE TRUNCATE ON TABLE public\.pm_decisions, public\.pm_decision_comments, public\.pm_decision_events,\s+public\.pm_decision_item_holds FROM anon, authenticated;', t1):
        p.append(f'{MIG1}: REVOKE TRUNCATE missing')
    return p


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
    kind, want = exp
    if kind == 'ok':
        if rec.get('res') != 'ok':
            return f"expected ok, got {rec.get('state')} {rec.get('msg')}"
        bad = [f'{k}={get(rec.get("v"), k)!r} (want {w!r})' for k, w in want.items() if get(rec.get('v'), k) != w]
        return '; '.join(bad) or None
    if kind == 'refused_replica':
        if rec.get('res') == 'err' and want in (rec.get('msg') or ''):
            return None
        return f"expected refusal '{want}', got {rec.get('res')} {rec.get('msg')}"
    if rec.get('res') != 'err':
        return f"expected refusal '{want}', got ok"
    if want not in (rec.get('msg') or ''):
        return f"expected refusal '{want}', got {rec.get('state')} {rec.get('msg')}"
    return None


EXPECT = {u: e for u, _, _, e in UNITS}


def judge(ans, call, accept_all=False):
    """(problems, lines)."""
    probs, lines = [], []
    if ans is None:
        return [f'{call}: no answer'], lines
    if call == 's0':
        for k in ('session_user', 'session_user_super', 'session_auth_switch', 'replica_settable', 'postgrest_sessions',
                  'status_checks', 'waiting_for_user_accepted', 'internal_users', 'item_rows', 'decision_objects',
                  'item_notnull_nodefault', 'member_of'):
            lines.append(f'  {k}: {json.dumps(ans.get(k))}')
        if accept_all:
            return probs, lines
        if ans.get('session_user_super'):
            probs.append('s0: the session user is a superuser: the session test can be bypassed with SET SESSION AUTHORIZATION')
        if str(ans.get('session_auth_switch', '')).startswith('ALLOWED'):
            probs.append('s0: SET SESSION AUTHORIZATION authenticator was allowed')
        if not ans.get('authenticator_exists'):
            probs.append('s0: no authenticator role')
        if ans.get('waiting_for_user_accepted') is not True:
            probs.append('s0: pm_backlog_items does not accept waiting_for_user')
        if not ans.get('internal_users'):
            probs.append('s0: no internal user on this database (G3 needs one)')
        if ans.get('decision_objects'):
            probs.append('s0: 4292 objects already exist (the rolled-back calls need a database without them)')
        if ans.get('item_notnull_nodefault'):
            probs.append(f"s0: pm_backlog_items NOT NULL columns without default: {ans['item_notnull_nodefault']} (the fixture sets title, status)")
        if 'authenticator' not in (ans.get('postgrest_sessions') or {}):
            lines.append('  FINDING: no PostgREST session seen as authenticator at this moment (the session test is unproven, not disproven)')
        return probs, lines
    if not accept_all:
        if ans.get('owner_found') is not True:
            probs.append(f'{call}: no internal user found for the owner units')
        if ans.get('stranger_internal'):
            probs.append(f'{call}: the stranger id is internal')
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
        name, _, _, reds = MUT_BY[call]
        if not accept_all and ans.get('mutation_applied') is not True:
            probs.append(f'{call}: the mutation was not proven applied')
        for u in reds:
            rec = ans.get(u) or {}
            if EXPECT[u][0] == 'ok':     # a fact unit: red when its c1 expectation fails
                red = unit_verdict(u, rec, EXPECT[u]) is not None
            else:                        # a refusal unit: red only when the forged write or read went through
                red = rec.get('res') == 'ok'
            if u == 'G1e' and (rec.get('v') or {}).get('replica_set') is False:
                lines.append(f'  {u}: INCONCLUSIVE (replica mode not settable; the mutant cannot be shown red here)')
                continue
            lines.append(f"  {u}: {'RED as required' if red else 'still green'}")
            if not red and not accept_all:
                probs.append(f'{call} ({name}): {u} stayed green ({rec.get("msg")})')
        return probs, lines
    return [f'unknown call {call}'], lines


def judge_final(s0, fin):
    probs = []
    if s0 is None or fin is None:
        return ['missing answer']
    mine = tuple(f.split('(')[0] + '(' for f, _ in FUNCS)
    for k in ('item_triggers', 'item_functions', 'status_checks'):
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
def planted_c1():
    a = {'mutation_applied': None, 'owner_found': True, 'stranger_internal': False}
    for u in UID:
        kind, want = EXPECT[u]
        if kind == 'ok':
            v = {}
            for k, w in want.items():
                cur = v
                ks = k.split('.')
                for kk in ks[:-1]:
                    cur = cur.setdefault(kk, {})
                cur[ks[-1]] = w
            a[u] = {'res': 'ok', 'v': v}
        else:
            a[u] = {'res': 'err', 'state': '42501', 'msg': f'pm_decisions guard: {want}', 'v': {'replica_set': True}}
    return a


def selftest(control):
    fails = []
    out = outputs()
    for n, t in out.items():
        for p in static_problems(n, t):
            fails.append('static on the real files: ' + p)
    for p in mig_problems():
        fails.append('migration rule on the real files: ' + p)
    good = planted_c1()
    probs, _ = judge(json.loads(json.dumps(good)), 'c1', accept_all=control)
    if probs:
        fails.append(f'good planted c1 judged bad: {probs[:3]}')
    for u in ('G1', 'G2a', 'G3a', 'G6a', 'L1'):
        bad = json.loads(json.dumps(good))
        bad[u] = {'res': 'ok', 'v': {}} if EXPECT[u][0] == 'refused' else {'res': 'err', 'state': '42501', 'msg': 'x', 'v': {}}
        probs, _ = judge(bad, 'c1', accept_all=control)
        if not probs:
            fails.append(f'planted wrong {u} accepted')
    raw = f"ERROR:  P0001: {MARK} " + json.dumps(good)
    if parse_answer(raw) != good:
        fails.append('parse_answer')
    for key, (_, _, _, reds) in MUT_BY.items():
        m = json.loads(json.dumps(good))
        m['mutation_applied'] = True
        probs, _ = judge(m, key, accept_all=control)
        if not probs:
            fails.append(f'{key}: a mutant answer with every red unit still green was accepted')
        for u in reds:
            m[u] = {'res': 'ok', 'v': {'replica_set': True, 'planted': 'wrong'}}
        probs, _ = judge(m, key, accept_all=control)
        if probs:
            fails.append(f'{key}: a red mutant answer was rejected: {probs}')
        m['mutation_applied'] = False
        probs, _ = judge(m, key, accept_all=control)
        if not probs:
            fails.append(f'{key}: an unapplied mutation was accepted')
    c1 = out[f'{REL}/harness-4292-c1-controls.sql']
    plants = {
        'commit': c1.replace('$main$;\n', '$main$;\nCOMMIT;\n', 1),
        'no timeout': c1.replace("SET LOCAL lock_timeout = '3s';\n", '', 1),
        'other table': c1.replace('INSERT INTO public.pm_comments', 'INSERT INTO public.organizations', 1),
        'unkeyed item update': c1.replace("WHERE id = v_item_b;\n  v := jsonb_build_object('item'", "WHERE true;\n  v := jsonb_build_object('item'", 1),
        'raise not last': c1.replace("RAISE EXCEPTION 'D4292-ANSWER %', r::text;\nEND", "RAISE EXCEPTION 'D4292-ANSWER %', r::text;\n  PERFORM 1;\nEND", 1),
        'replica via set_config': c1.replace('SET LOCAL session_replication_role = replica;', "PERFORM set_config('session_replication_role', 'replica', true);", 1),
        'migration edited': c1.replace('BETWEEN 1 AND 300', 'BETWEEN 1 AND 301', 1),
    }
    for what, t in plants.items():
        if t == c1:
            fails.append(f'plant {what} did not apply')
            continue
        if not static_problems('harness-4292-c1-controls', t) and not control:
            fails.append(f'plant {what} not caught')
        elif control and not static_problems('harness-4292-c1-controls', t):
            fails.append(f'plant {what} not caught')
    s0 = {'item_triggers': [{'name': 'x'}], 'item_functions': {'pm_update_item_status(uuid,text)': 'aa'}, 'status_checks': ['c']}
    fin = dict(s0, item_functions={'pm_update_item_status(uuid,text)': 'aa', 'pm_decision_link_open(uuid,uuid)': 'bb'},
               ledger_4292=[V1, V2], decision_triggers={tg: 'A' for _, tg in TRIGGERS},
               functions={f: {'anon': False, 'authenticated': 'authenticated' in g, 'service_role': 'service_role' in g,
                              'secdef': f in SECDEF} for f, g in FUNCS})
    if judge_final(s0, fin):
        fails.append(f'judge-final rejected a good pair: {judge_final(s0, fin)}')
    for what, bad in (('changed body', dict(fin, item_functions={'pm_update_item_status(uuid,text)': 'zz'})),
                      ('trigger added', dict(fin, item_triggers=[{'name': 'x'}, {'name': 'y'}])),
                      ('not always', dict(fin, decision_triggers=dict(fin['decision_triggers'], pm_decisions_guard='O')))):
        if not judge_final(s0, bad) and not control:
            fails.append(f'judge-final accepted {what}')
    m1, m2 = rd(MIG1), rd(MIG2)
    mig_plants = {
        'trigger not ALWAYS': (MIG1, m1.replace('ALTER TABLE public.pm_decisions ENABLE ALWAYS TRIGGER pm_decisions_guard;\n', '', 1)),
        'REVOKE dropped': (MIG2, m2.replace('REVOKE ALL ON FUNCTION public.pm_list_decisions(text[], uuid[], text[], text, text, integer, integer) FROM PUBLIC, anon, authenticated, service_role;\n', '', 1)),
        'answer granted to service_role': (MIG2, m2.replace('GRANT EXECUTE ON FUNCTION public.pm_answer_decision(uuid, text, text) TO authenticated;', 'GRANT EXECUTE ON FUNCTION public.pm_answer_decision(uuid, text, text) TO authenticated, service_role;', 1)),
        'caller check removed': (MIG2, m2.replace('  PERFORM public.pm_decision_owner_call_begin();\n  SELECT * INTO d', '  SELECT * INTO d', 1)),
        'existing table altered': (MIG1, m1 + '\nALTER TABLE public.pm_backlog_items ADD COLUMN x int;\n'),
        'existing function replaced': (MIG2, m2 + '\nCREATE OR REPLACE FUNCTION public.pm_update_item_status(uuid, text) RETURNS jsonb LANGUAGE sql AS $fn$ SELECT NULL $fn$;\n'),
        'search_path dropped': (MIG1, m1.replace("RETURNS boolean\nLANGUAGE sql\nSTABLE\nSET search_path = ''\nAS $fn$\n  SELECT session_user", "RETURNS boolean\nLANGUAGE sql\nSTABLE\nAS $fn$\n  SELECT session_user", 1)),
        'RLS dropped': (MIG1, m1.replace('ALTER TABLE public.pm_decision_events ENABLE ROW LEVEL SECURITY;\n', '', 1)),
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
    return fails


# ------------------------------------------------------------------------------------------------ cli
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
        for x in probs:
            print('PROBLEM', x)
        print('check OK' if not probs else f'check: {len(probs)} problem(s)')
        return 1 if probs else 0
    if cmd == 'footprint':
        print('every call: guard; s0 inserts one pm_backlog_items probe row (undone at once) and ends in RAISE.')
        print('c1, m1-m7: both migrations (new tables, functions, triggers, policies, grants; the identity sequence and')
        print('  pm_backlog_items.item_number serial advance and are not rolled back), then 3 fixture items, 3-4 decisions,')
        print('  their comments, events, holds; one pm_comments row; pm_events status rows; every write undone by the RAISE.')
        print('  Locks: SHARE ROW EXCLUSIVE on pm_backlog_items (foreign keys) for the call (lock_timeout 3 s).')
        print('  m1-m7 also run their DDL mutation (listed in the file under -- MUTATION), undone with the call.')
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
