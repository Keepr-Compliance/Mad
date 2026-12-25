#!/usr/bin/env python3
"""BACKLOG-4292: migration 20261222120000 (answer revision, caller identity) and its rolled-back calls.

20261222100000 and 20261222110000 are applied and kept on the hosted test database: their files are frozen. This
generator WRITES the migration 20261222120000 from the kept statements plus exact, listed edits, so every replaced kept
function differs from its kept text only by those edits (`python3 -I gen_r.py diff` prints them).

Writes:
  supabase/migrations/20261222120000_backlog_4292_answer_revision.sql
  apply-20261222120000.sql, rollback-20261222120000.sql   COMMITTING (sitting); the rollback restores the kept bodies
  harness-4292r-s0-structure.sql    facts on the kept database, no migration
  harness-4292r-c1-controls.sql     20261222120000 inline, then every unit; ends in RAISE (nothing persists)
  harness-4292r-n<k>-<name>.sql     the same with one mutation, the gate unit and only the units it must turn red
  final-check-4292r.sql             read-only, after the sitting
  fixture-pages-4292r-post.sql      the page-fixture capture, run after the committed sitting (rolled back)

  python3 -I gen_r.py [write|check|diff|footprint|judge <answer> <call>|selftest [--control-green-ok]]
  call = s0 | c1 | n1..n6
"""
import hashlib
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('gen4292', os.path.join(HERE, 'gen.py'))
G = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(G)

REPO, REL = G.REPO, G.REL
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
_OVERRIDE = {}
rd = lambda p: _OVERRIDE[p] if p in _OVERRIDE else open(os.path.join(REPO, p), encoding='utf-8').read()

V3, N3 = '20261222120000', 'backlog_4292_answer_revision'
MIG3 = f'supabase/migrations/{V3}_{N3}.sql'
MIG1, MIG2 = G.MIG1, G.MIG2
KEPT_MD5 = {MIG1: 'cb03f00a28321c1c57c6c600e07b01b8', MIG2: '0d7462786912a55fb17329964e83dada'}
MARK = 'D4292R-ANSWER'
FMARK = 'D4292R-FIXTURE'
FINMARK = 'D4292R-FINAL'
REVISION_STATE = 'PT409'
REVISION_MSG = 'The decision changed, review it again'
INTERNAL_LABEL = 'internal user'


# ------------------------------------------------------------------------------------------------ kept statements
def statement(text, name):
    """CREATE FUNCTION public.<name>(...) ... $fn$;\\n plus the REVOKE / GRANT lines that follow it"""
    i = text.index(f'CREATE FUNCTION public.{name}(')
    j = text.index('$fn$;\n', text.index('AS $fn$', i) + 7) + len('$fn$;\n')
    while True:
        k = text.find('\n', j)
        line = text[j:k + 1]
        if re.match(rf'(REVOKE|GRANT) [^\n]*public\.{name}\(', line):
            j = k + 1
        else:
            return text[i:j]


def prosrc(stmt):
    return stmt[stmt.index('AS $fn$') + 7:stmt.index('$fn$;\n', stmt.index('AS $fn$') + 7)]


def edit(s, old, new, what):
    n = s.count(old)
    if n != 1:
        raise AssertionError(f'edit "{what}" matches {n} times')
    return s.replace(old, new)


KEPT = {  # name -> (file, regprocedure as pg prints it)
    'pm_decision_link_open': (MIG1, 'pm_decision_link_open(uuid,uuid,uuid)'),
    'pm_decision_link_close': (MIG1, 'pm_decision_link_close(uuid,uuid,uuid)'),
    'pm_decision_json': (MIG2, 'pm_decision_json(uuid)'),
    'pm_get_decision_detail': (MIG2, 'pm_get_decision_detail(uuid)'),
    'pm_withdraw_decision': (MIG2, 'pm_withdraw_decision(uuid,text)'),
    'pm_answer_decision': (MIG2, 'pm_answer_decision(uuid,text,text)'),
}
CALLER = 'coalesce(p_actor, public.pm_decision_caller())'
EDITS = {  # name -> [(what, old, new)]  (CREATE FUNCTION -> CREATE OR REPLACE FUNCTION is applied to every replaced one)
    'pm_decision_link_open': [('status-link pm_events actor = the caller when present',
                               "  VALUES (p_item_id, p_actor, 'status_changed', v_status, 'waiting_for_user',",
                               f"  VALUES (p_item_id, {CALLER}, 'status_changed', v_status, 'waiting_for_user',")],
    'pm_decision_link_close': [('status-link pm_events actor = the caller when present',
                                "    VALUES (p_item_id, p_actor, 'status_changed', 'waiting_for_user', v_prev,",
                                f"    VALUES (p_item_id, {CALLER}, 'status_changed', 'waiting_for_user', v_prev,")],
    'pm_decision_json': [('decision: caller_id, content_rev, answered_content_rev',
                          "'answered_by', d.answered_by, 'created_by_id', d.created_by_id,",
                          "'answered_by', d.answered_by, 'created_by_id', d.created_by_id,\n"
                          "    'caller_id', d.caller_id, 'content_rev', d.content_rev, 'answered_content_rev', d.answered_content_rev,"),
                         ('last comments: caller_id',
                          "pg_catalog.jsonb_build_object('id', c.id, 'seq', c.seq, 'author_kind', c.author_kind,",
                          "pg_catalog.jsonb_build_object('id', c.id, 'seq', c.seq, 'caller_id', c.caller_id, 'author_kind', c.author_kind,")],
    'pm_get_decision_detail': [('comments: caller_id',
                                "'author_id', c.author_id, 'author_label', c.author_label,",
                                "'author_id', c.author_id, 'caller_id', c.caller_id, 'author_label', c.author_label,"),
                               ('events: caller_id, content_rev',
                                "'actor_kind', e.actor_kind, 'actor_id', e.actor_id,",
                                "'actor_kind', e.actor_kind, 'actor_id', e.actor_id, 'caller_id', e.caller_id, 'content_rev', e.content_rev,")],
    'pm_withdraw_decision': [('a signed-in caller must be a listed owner',
                              "  PERFORM pg_catalog.set_config('pm_decisions.actor_label', coalesce(p_actor_label, ''), true);\n",
                              "  PERFORM pg_catalog.set_config('pm_decisions.actor_label', coalesce(p_actor_label, ''), true);\n"
                              "  IF auth.uid() IS NOT NULL AND auth.role() = 'authenticated' AND NOT public.pm_decision_caller_is_owner() THEN\n"
                              "    RAISE EXCEPTION 'Access denied: only the decision owner can withdraw from the portal' USING ERRCODE = '42501';\n"
                              "  END IF;\n")],
}
ANSWER_EDITS = [  # the 3-argument kept statement -> the new 4-argument statement (DROP + CREATE)
    ('signature: the shown revision, no defaults',
     'CREATE FUNCTION public.pm_answer_decision(p_decision_id uuid, p_choice text, p_other_text text DEFAULT NULL)',
     'CREATE FUNCTION public.pm_answer_decision(p_decision_id uuid, p_choice text, p_other_text text, p_content_rev bigint)'),
    ('the shown revision is required and must be the current one (under the row lock)',
     "    RAISE EXCEPTION 'A withdrawn decision cannot be answered; reopen it first';\n  END IF;\n",
     "    RAISE EXCEPTION 'A withdrawn decision cannot be answered; reopen it first';\n  END IF;\n"
     "  IF p_content_rev IS NULL THEN\n"
     "    RAISE EXCEPTION 'The content revision shown is required' USING ERRCODE = '22004';\n"
     "  END IF;\n"
     "  PERFORM public.pm_decision_check_rev(p_content_rev, d.content_rev);\n"),
    ('the revision travels to the trigger for the write',
     "  UPDATE public.pm_decisions SET status = 'answered', answer_choice = p_choice, answer_text = v_text\n  WHERE id = p_decision_id;\n",
     "  PERFORM pg_catalog.set_config('pm_decisions.answer_rev', p_content_rev::text, true);\n"
     "  UPDATE public.pm_decisions SET status = 'answered', answer_choice = p_choice, answer_text = v_text\n  WHERE id = p_decision_id;\n"
     "  PERFORM pg_catalog.set_config('pm_decisions.answer_rev', '', true);\n"),
    ('grants for the new signature',
     "REVOKE ALL ON FUNCTION public.pm_answer_decision(uuid, text, text) FROM PUBLIC, anon, authenticated, service_role;\n"
     "GRANT EXECUTE ON FUNCTION public.pm_answer_decision(uuid, text, text) TO authenticated;\n",
     "REVOKE ALL ON FUNCTION public.pm_answer_decision(uuid, text, text, bigint) FROM PUBLIC, anon, authenticated, service_role;\n"
     "GRANT EXECUTE ON FUNCTION public.pm_answer_decision(uuid, text, text, bigint) TO authenticated;\n"),
]


def kept_stmt(name):
    return statement(rd(KEPT[name][0]), name)


def replaced_stmt(name):
    s = edit(kept_stmt(name), f'CREATE FUNCTION public.{name}(', f'CREATE OR REPLACE FUNCTION public.{name}(', 'or replace')
    for what, old, new in EDITS[name]:
        s = edit(s, old, new, what)
    return s


def answer_stmt():
    s = kept_stmt('pm_answer_decision')
    for what, old, new in ANSWER_EDITS:
        s = edit(s, old, new, what)
    return s


def revoke(sig):
    return f'REVOKE ALL ON FUNCTION public.{sig} FROM PUBLIC, anon, authenticated, service_role;\n'


# ------------------------------------------------------------------------------------------------ new statements
NEW_FUNCS = {}   # name -> statement (CREATE FUNCTION ... + REVOKE), in file order
NEW_FUNCS['pm_decision_caller'] = """CREATE FUNCTION public.pm_decision_caller()
RETURNS uuid
LANGUAGE sql
STABLE
SET search_path = ''
AS $fn$
  SELECT CASE WHEN public.pm_decision_portal_session() THEN auth.uid() END;
$fn$;
""" + revoke('pm_decision_caller()')
NEW_FUNCS['pm_decision_check_rev'] = f"""CREATE FUNCTION public.pm_decision_check_rev(p_shown bigint, p_current bigint)
RETURNS void
LANGUAGE plpgsql
SET search_path = ''
AS $fn$
BEGIN
  IF p_shown IS NULL OR p_shown IS DISTINCT FROM p_current THEN
    RAISE EXCEPTION '{REVISION_MSG}' USING ERRCODE = '{REVISION_STATE}',
      DETAIL = pg_catalog.format('shown revision %s, current revision %s', coalesce(p_shown::text, 'none'), p_current);
  END IF;
END
$fn$;
""" + revoke('pm_decision_check_rev(bigint, bigint)')
NEW_FUNCS['pm_decisions_caller'] = f"""CREATE FUNCTION public.pm_decisions_caller()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $fn$
DECLARE v_caller uuid := public.pm_decision_caller();
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.caller_id IS NOT NULL THEN
      RAISE EXCEPTION 'pm_decisions guard: caller_id is set by the server' USING ERRCODE = '42501';
    END IF;
    NEW.caller_id := v_caller;
    IF v_caller IS NOT NULL AND NOT public.pm_decision_owner_path() THEN
      NEW.created_by_label := '{INTERNAL_LABEL}';
    END IF;
    RETURN NEW;
  END IF;
  IF NEW.caller_id IS DISTINCT FROM OLD.caller_id THEN
    RAISE EXCEPTION 'pm_decisions guard: caller_id is set by the server' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END
$fn$;
""" + revoke('pm_decisions_caller()')
NEW_FUNCS['pm_decisions_rev'] = """CREATE FUNCTION public.pm_decisions_rev()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $fn$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.content_rev IS DISTINCT FROM 1 OR NEW.answered_content_rev IS NOT NULL THEN
      RAISE EXCEPTION 'pm_decisions guard: revision columns are set by the server' USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
  END IF;
  IF NEW.content_rev IS DISTINCT FROM OLD.content_rev OR NEW.answered_content_rev IS DISTINCT FROM OLD.answered_content_rev THEN
    RAISE EXCEPTION 'pm_decisions guard: revision columns are set by the server' USING ERRCODE = '42501';
  END IF;
  IF NEW.title IS DISTINCT FROM OLD.title OR NEW.context IS DISTINCT FROM OLD.context
     OR NEW.options IS DISTINCT FROM OLD.options OR NEW.recommended_key IS DISTINCT FROM OLD.recommended_key THEN
    NEW.content_rev := OLD.content_rev + 1;
  END IF;
  IF NEW.status = 'answered' AND (OLD.status IS DISTINCT FROM 'answered' OR NEW.answer_choice IS DISTINCT FROM OLD.answer_choice
                                  OR NEW.answer_text IS DISTINCT FROM OLD.answer_text) THEN
    PERFORM public.pm_decision_check_rev(nullif(pg_catalog.current_setting('pm_decisions.answer_rev', true), '')::bigint, NEW.content_rev);
    NEW.answered_content_rev := NEW.content_rev;
  ELSIF NEW.status IS DISTINCT FROM 'answered' THEN
    NEW.answered_content_rev := NULL;
  END IF;
  RETURN NEW;
END
$fn$;
""" + revoke('pm_decisions_rev()')
NEW_FUNCS['pm_decision_comments_caller'] = f"""CREATE FUNCTION public.pm_decision_comments_caller()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $fn$
DECLARE v_caller uuid := public.pm_decision_caller();
BEGIN
  IF NEW.caller_id IS NOT NULL THEN
    RAISE EXCEPTION 'pm_decision_comments guard: caller_id is set by the server' USING ERRCODE = '42501';
  END IF;
  NEW.caller_id := v_caller;
  IF v_caller IS NOT NULL AND NOT public.pm_decision_owner_path() THEN
    NEW.author_label := '{INTERNAL_LABEL}';
  END IF;
  RETURN NEW;
END
$fn$;
""" + revoke('pm_decision_comments_caller()')
NEW_FUNCS['pm_decision_events_attrib'] = f"""CREATE FUNCTION public.pm_decision_events_attrib()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $fn$
BEGIN
  NEW.caller_id := public.pm_decision_caller();
  NEW.content_rev := (SELECT d.content_rev FROM public.pm_decisions d WHERE d.id = NEW.decision_id);
  IF NEW.caller_id IS NOT NULL AND NEW.actor_kind IS DISTINCT FROM 'owner' THEN
    NEW.actor_label := '{INTERNAL_LABEL}';
  END IF;
  RETURN NEW;
END
$fn$;
""" + revoke('pm_decision_events_attrib()')

NEW_TRIGGERS = [  # (table, trigger, timing/events, function); names sort before / after the kept guards as noted
    ('pm_decisions', 'pm_decisions_caller', 'BEFORE INSERT OR UPDATE', 'pm_decisions_caller'),      # before pm_decisions_guard
    ('pm_decisions', 'pm_decisions_rev', 'BEFORE INSERT OR UPDATE', 'pm_decisions_rev'),            # after pm_decisions_guard
    ('pm_decision_comments', 'pm_decision_comments_caller', 'BEFORE INSERT', 'pm_decision_comments_caller'),
    ('pm_decision_events', 'pm_decision_events_attrib', 'BEFORE INSERT', 'pm_decision_events_attrib'),
]
ADDED_COLUMNS = {'pm_decisions': ['content_rev bigint NOT NULL DEFAULT 1', 'answered_content_rev bigint', 'caller_id uuid'],
                 'pm_decision_comments': ['caller_id uuid'],
                 'pm_decision_events': ['content_rev bigint', 'caller_id uuid']}
REPLACED = ['pm_decision_link_open', 'pm_decision_link_close', 'pm_decision_json', 'pm_get_decision_detail', 'pm_withdraw_decision']


def pre_check():
    pins = {KEPT[n][1]: md5(prosrc(kept_stmt(n))) for n in KEPT}
    lines = ''.join(f"""  v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.{sig}'));
  IF v IS DISTINCT FROM '{h}' THEN
    bad := bad || ('{sig} is ' || coalesce(v, 'missing'));
  END IF;
""" for sig, h in pins.items())
    cols = ' OR '.join(f"EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.{t}'::regclass AND a.attname = '{c.split()[0]}' AND NOT a.attisdropped)"
                       for t, cs in ADDED_COLUMNS.items() for c in cs)
    return f"""DO $pre4292v$
DECLARE bad text[] := '{{}}'; v text;
BEGIN
  IF pg_catalog.to_regclass('public.pm_decisions') IS NULL OR pg_catalog.to_regclass('public.pm_decision_owners') IS NULL THEN
    RAISE EXCEPTION '4292 pre-check {V3}: 20261222100000 is not applied';
  END IF;
{lines}  IF pg_catalog.to_regprocedure('public.pm_answer_decision(uuid,text,text,bigint)') IS NOT NULL THEN
    bad := bad || 'pm_answer_decision(uuid,text,text,bigint) already exists'::text;
  END IF;
  IF {cols} THEN
    bad := bad || 'a column this migration adds already exists'::text;
  END IF;
  IF pg_catalog.cardinality(bad) > 0 THEN
    RAISE EXCEPTION '4292 pre-check {V3}: %', bad;
  END IF;
END
$pre4292v$;
"""


HEADER = f"""-- ============================================================================
-- Migration {V3}: owner decisions, answer revision and caller identity (BACKLOG-4292)
--
-- Generated by {REL}/gen_r.py from the kept statements of 20261222100000 and 20261222110000 plus listed edits
-- (python3 -I gen_r.py diff). Requires both.
--
-- Answer revision
--   pm_decisions.content_rev: 1 on insert; +1 whenever title, context, options or recommended_key change (trigger
--     pm_decisions_rev; nobody sets it directly). pm_decisions.answered_content_rev: the revision answered.
--   pm_answer_decision(uuid, text, text, bigint) replaces pm_answer_decision(uuid, text, text) (dropped): the last
--     argument is the revision the owner was shown; a different or missing one is refused with SQLSTATE {REVISION_STATE},
--     message "{REVISION_MSG}". The trigger refuses every answer write whose transaction does not carry the current
--     revision, whatever path made it.
--   pm_decision_events.content_rev: the decision's revision when the event was written.
-- Caller identity
--   caller_id on pm_decisions, pm_decision_comments, pm_decision_events: the signed-in user who made the row, set by
--     the triggers from the request (portal session only), never by the caller; NULL for database sessions and
--     service_role. A signed-in user who is not on the owner path is stored with kind agent, this caller_id and the
--     label '{INTERNAL_LABEL}'; a caller-supplied label is kept only when there is no signed-in user.
--   pm_withdraw_decision: a signed-in caller must be a listed owner.
--   Status-link pm_events rows: actor_id is the caller when there is one.
-- Read RPCs: pm_decision_json and pm_get_decision_detail also return caller_id, content_rev, answered_content_rev.
--
-- Kept objects changed: ALTER TABLE ADD COLUMN on pm_decisions, pm_decision_comments, pm_decision_events (ACCESS
--   EXCLUSIVE for the transaction; no rewrite; existing rows: content_rev 1, the others NULL); CREATE OR REPLACE of
--   {', '.join(REPLACED)}; DROP of pm_answer_decision(uuid, text, text).
-- Rollback: {REL}/rollback-{V3}.sql. No transaction control in this file.
-- ============================================================================

"""


def migration_text():
    alters = ''.join(f"ALTER TABLE public.{t} " + ', '.join(f'ADD COLUMN {c}' for c in cs) + ';\n' for t, cs in ADDED_COLUMNS.items())
    trig = ''.join(f"CREATE TRIGGER {tg} {when} ON public.{tb}\n  FOR EACH ROW EXECUTE FUNCTION public.{fn}();\n"
                   for tb, tg, when, fn in NEW_TRIGGERS)
    always = ''.join(f"ALTER TABLE public.{tb} ENABLE ALWAYS TRIGGER {tg};\n" for tb, tg, _, _ in NEW_TRIGGERS)
    return (HEADER + "SET LOCAL lock_timeout = '3s';\n\n" + pre_check() + '\n'
            + '-- ---------------------------------------------------------------------------- columns\n\n' + alters + '\n'
            + '-- ---------------------------------------------------------------------------- new functions and triggers\n\n'
            + '\n'.join(NEW_FUNCS.values()) + '\n' + trig + always + '\n'
            + '-- ---------------------------------------------------------------------------- kept functions replaced (same signature)\n\n'
            + '\n'.join(replaced_stmt(n) for n in REPLACED) + '\n'
            + '-- ---------------------------------------------------------------------------- the answer takes the shown revision\n\n'
            + 'DROP FUNCTION public.pm_answer_decision(uuid, text, text);\n\n' + answer_stmt())


# ------------------------------------------------------------------------------------------------ apply / rollback / final
NEW_SIGS = ['pm_decision_caller()', 'pm_decision_check_rev(bigint,bigint)', 'pm_decisions_caller()', 'pm_decisions_rev()',
            'pm_decision_comments_caller()', 'pm_decision_events_attrib()']
ANSWER4 = 'pm_answer_decision(uuid,text,text,bigint)'


def postcheck():
    trig = ' AND '.join(f"coalesce((SELECT t.tgenabled FROM pg_catalog.pg_trigger t WHERE t.tgrelid = 'public.{tb}'::regclass AND t.tgname = '{tg}'), '-') = 'A'"
                        for tb, tg, _, _ in NEW_TRIGGERS)
    fn = ' AND '.join(f"NOT has_function_privilege('{r}', 'public.{f}'::regprocedure, 'EXECUTE')" for f in NEW_SIGS for r in ('anon', 'authenticated', 'service_role'))
    return f"""DO $post4292_{V3}$
BEGIN
  IF NOT ({trig}) THEN RAISE EXCEPTION 'POST-CHECK {V3} FAILED: a trigger is missing or not ENABLE ALWAYS'; END IF;
  IF NOT ({fn}) THEN RAISE EXCEPTION 'POST-CHECK {V3} FAILED: a new function is executable by an API role'; END IF;
  IF pg_catalog.to_regprocedure('public.pm_answer_decision(uuid,text,text)') IS NOT NULL THEN RAISE EXCEPTION 'POST-CHECK {V3} FAILED: the 3-argument answer exists'; END IF;
  IF NOT (has_function_privilege('authenticated', 'public.{ANSWER4}'::regprocedure, 'EXECUTE')
          AND NOT has_function_privilege('anon', 'public.{ANSWER4}'::regprocedure, 'EXECUTE')
          AND NOT has_function_privilege('service_role', 'public.{ANSWER4}'::regprocedure, 'EXECUTE')) THEN
    RAISE EXCEPTION 'POST-CHECK {V3} FAILED: the answer grants';
  END IF;
END
$post4292_{V3}$;
"""


def apply_text():
    t = rd(MIG3)
    return (f"-- apply-{V3}.sql (generated by {REL}/gen_r.py; do not hand-edit). COMMITTING. marker: pre4292d3\n"
            f"-- Migration: {MIG3}  file md5 {md5(t)}\n"
            "-- One transaction: the migration text unchanged (its first statement sets lock_timeout), its post-check, then its\n"
            "-- ledger row. Send as one call. Re-run: the migration's pre-check refuses.\n"
            + t + '\n' + postcheck()
            + f"\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\nVALUES ('{V3}', '{N3}', ARRAY[]::text[]);\n")


def rollback_text():
    new_md5 = {n: md5(prosrc(replaced_stmt(n))) for n in REPLACED}
    new_md5['pm_answer_decision'] = md5(prosrc(answer_stmt()))
    sigs = {n: KEPT[n][1] for n in REPLACED}
    sigs['pm_answer_decision'] = ANSWER4
    checks = ''.join(f"""  IF (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.{sigs[n]}')) IS DISTINCT FROM '{h}' THEN
    bad := bad || '{sigs[n]} is not the {V3} body'::text;
  END IF;
""" for n, h in new_md5.items())
    data = ("EXISTS (SELECT 1 FROM public.pm_decisions WHERE content_rev <> 1 OR answered_content_rev IS NOT NULL OR caller_id IS NOT NULL)"
            " OR EXISTS (SELECT 1 FROM public.pm_decision_comments WHERE caller_id IS NOT NULL)"
            " OR EXISTS (SELECT 1 FROM public.pm_decision_events WHERE caller_id IS NOT NULL OR content_rev IS NOT NULL)")
    restore = ''.join(edit(kept_stmt(n), f'CREATE FUNCTION public.{n}(', f'CREATE OR REPLACE FUNCTION public.{n}(', 'or replace') for n in REPLACED)
    return (f"-- rollback-{V3}.sql (generated by {REL}/gen_r.py; do not hand-edit). COMMITTING.\n"
            f"-- Undoes {MIG3}: the five replaced functions back to their kept bodies (byte for byte), the 3-argument answer\n"
            "-- back with its grants, the new triggers, functions and columns dropped, the ledger row deleted.\n"
            "-- Pre-check: every body is the one this migration wrote; no row holds a revision or caller id (roll forward otherwise).\n"
            "SET LOCAL lock_timeout = '3s';\n"
            f"""DO $pre4292rb3$
DECLARE bad text[] := '{{}}';
BEGIN
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations WHERE version = '{V3}') THEN
    bad := bad || 'not in the ledger'::text;
  END IF;
{checks}  IF {data} THEN
    bad := bad || 'rows hold revisions or caller ids'::text;
  END IF;
  IF pg_catalog.cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'rollback {V3}: %', bad;
  END IF;
END
$pre4292rb3$;
"""
            + ''.join(f"DROP TRIGGER {tg} ON public.{tb};\n" for tb, tg, _, _ in reversed(NEW_TRIGGERS))
            + f"DROP FUNCTION public.{ANSWER4};\n"
            + kept_stmt('pm_answer_decision')
            + restore
            + ''.join(f"DROP FUNCTION public.{s};\n" for s in reversed(NEW_SIGS))
            + ''.join(f"ALTER TABLE public.{t} " + ', '.join(f'DROP COLUMN {c.split()[0]}' for c in cs) + ';\n' for t, cs in ADDED_COLUMNS.items())
            + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V3}';\n")


ALL_TABLES = G.ALL_TABLES
FACTS = f"""jsonb_build_object(
    'functions', coalesce((SELECT jsonb_object_agg(p.oid::regprocedure::text, jsonb_build_object('md5', md5(p.prosrc), 'secdef', p.prosecdef,
                  'anon', has_function_privilege('anon', p.oid, 'EXECUTE'), 'authenticated', has_function_privilege('authenticated', p.oid, 'EXECUTE'),
                  'service_role', has_function_privilege('service_role', p.oid, 'EXECUTE')))
                FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname LIKE 'pm\\_decision%'
                   OR p.pronamespace = 'public'::regnamespace AND p.proname IN ('pm_list_decisions', 'pm_get_decision_detail', 'pm_list_item_decisions',
                     'pm_create_decision', 'pm_add_decision_comment', 'pm_withdraw_decision', 'pm_answer_decision', 'pm_reopen_decision')), '{{}}'::jsonb),
    'columns', coalesce((SELECT jsonb_object_agg(c.relname, (SELECT jsonb_agg(a.attname::text ORDER BY a.attnum) FROM pg_catalog.pg_attribute a
                  WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped))
                FROM pg_catalog.pg_class c WHERE c.oid IN ({G.regs(ALL_TABLES)})), '{{}}'::jsonb),
    'triggers', coalesce((SELECT jsonb_object_agg(t.tgname, t.tgenabled) FROM pg_catalog.pg_trigger t
                WHERE t.tgrelid IN ({G.regs(ALL_TABLES)}) AND NOT t.tgisinternal), '{{}}'::jsonb),
    'rows', jsonb_build_object('decisions', (SELECT count(*) FROM public.pm_decisions), 'comments', (SELECT count(*) FROM public.pm_decision_comments),
                               'events', (SELECT count(*) FROM public.pm_decision_events), 'owners', (SELECT count(*) FROM public.pm_decision_owners)),
    'ledger_4292', coalesce((SELECT jsonb_agg(m.version ORDER BY m.version) FROM supabase_migrations.schema_migrations m WHERE m.version LIKE '20261222%'), '[]'::jsonb))"""

FINAL = (f"-- final-check-4292r.sql (generated by {REL}/gen_r.py; do not hand-edit). READ-ONLY, after apply-{V3}.sql.\n"
         "SET LOCAL statement_timeout = '45s';\n"
         f"SELECT '{FINMARK} ' || {FACTS}::text AS answer;\n")

S0 = (f"-- harness-4292r-s0-structure.sql (generated by {REL}/gen_r.py; do not hand-edit). ROLLED BACK; no migration.\n"
      f"-- On the kept database: what exists before {V3}, the md5 of every kept function it replaces, the owner list.\n"
      + G.TIMEOUTS + G.GUARD + f"""DO $s0r$
DECLARE r jsonb;
BEGIN
  r := {FACTS};
  r := r || jsonb_build_object(
    'kept_pins', jsonb_build_object({', '.join(f"'{KEPT[n][1]}', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.{KEPT[n][1]}'))" for n in KEPT)}),
    'owner_internal', EXISTS (SELECT 1 FROM public.pm_decision_owners o JOIN public.internal_roles ir ON ir.user_id = o.user_id),
    'other_user_available', EXISTS (SELECT 1 FROM auth.users u WHERE NOT EXISTS (SELECT 1 FROM public.internal_roles ir WHERE ir.user_id = u.id)),
    'item_rows', (SELECT count(*) FROM public.pm_backlog_items),
    'authenticator_usage_public', has_schema_privilege('authenticator', 'public', 'USAGE'),
    'added_columns_present', coalesce((SELECT jsonb_agg(a.attrelid::regclass::text || '.' || a.attname ORDER BY a.attrelid::regclass::text COLLATE "C", a.attname::text COLLATE "C")
        FROM pg_catalog.pg_attribute a WHERE a.attrelid IN ('public.pm_decisions'::regclass, 'public.pm_decision_comments'::regclass, 'public.pm_decision_events'::regclass)
          AND a.attname IN ('content_rev', 'answered_content_rev', 'caller_id') AND NOT a.attisdropped), '[]'::jsonb),
    'answer4_exists', pg_catalog.to_regprocedure('public.pm_answer_decision(uuid,text,text,bigint)') IS NOT NULL,
    'answer3_authenticated', has_function_privilege('authenticated', 'public.pm_answer_decision(uuid,text,text)', 'EXECUTE'));
  RAISE EXCEPTION '{MARK} %', r::text;
END
$s0r$;
""")


# ------------------------------------------------------------------------------------------------ units
def claims(sub, role):
    return G.claims(sub, role)


OWNER = claims('v_owner', 'authenticated')
OTHER = claims('v_other', 'authenticated')
SVC = claims('NULL::uuid', 'service_role') + "  SET LOCAL ROLE service_role;\n"
AUTH = "  SET LOCAL ROLE authenticated;\n"
RESET = G.RESET + "  PERFORM set_config('pm_decisions.answer_rev', '', true);\n"
OPT3 = G.OPT3
OPT2 = G.OPT2


def st(var):
    return (f"(SELECT jsonb_build_object('status', d.status, 'choice', d.answer_choice, 'rev', d.content_rev, 'answered_rev', d.answered_content_rev, "
            f"'caller_is_owner', d.caller_id IS NOT DISTINCT FROM v_owner AND d.caller_id IS NOT NULL, 'caller_null', d.caller_id IS NULL, "
            f"'caller_is_other', d.caller_id IS NOT DISTINCT FROM v_other AND d.caller_id IS NOT NULL, 'label', d.created_by_label, "
            f"'events', (SELECT count(*) FROM public.pm_decision_events e WHERE e.decision_id = d.id), "
            f"'last_event', (SELECT jsonb_build_object('type', e.event_type, 'kind', e.actor_kind, 'label', e.actor_label, 'rev', e.content_rev, "
            f"'caller_is_owner', e.caller_id IS NOT DISTINCT FROM v_owner AND e.caller_id IS NOT NULL, 'caller_is_other', e.caller_id IS NOT DISTINCT FROM v_other AND e.caller_id IS NOT NULL, "
            f"'caller_null', e.caller_id IS NULL) FROM public.pm_decision_events e WHERE e.decision_id = d.id ORDER BY e.seq DESC LIMIT 1)) "
            f"FROM public.pm_decisions d WHERE d.id = {var})")


def last_comment(var):
    return (f"(SELECT jsonb_build_object('kind', c.author_kind, 'label', c.author_label, 'caller_null', c.caller_id IS NULL, "
            f"'caller_is_owner', c.caller_id IS NOT DISTINCT FROM v_owner AND c.caller_id IS NOT NULL, "
            f"'caller_is_other', c.caller_id IS NOT DISTINCT FROM v_other AND c.caller_id IS NOT NULL) "
            f"FROM public.pm_decision_comments c WHERE c.decision_id = {var} ORDER BY c.seq DESC LIMIT 1)")


def catch(key, call):
    """run one statement, record its sqlstate and message (or ok) under key, keep going"""
    return f"""  BEGIN
{call}    v := v || jsonb_build_object('{key}', 'ok');
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT;
    v := v || jsonb_build_object('{key}', e_state || ' ' || e_msg);
  END;
"""


STALE = f'{REVISION_STATE} {REVISION_MSG}'
OTHER_SETUP = """  IF v_other IS NULL THEN
    SELECT u.id INTO v_other FROM auth.users u WHERE NOT EXISTS (SELECT 1 FROM public.internal_roles ir WHERE ir.user_id = u.id)
      ORDER BY u.created_at, u.id LIMIT 1;
  END IF;
  IF v_other IS NULL THEN RAISE EXCEPTION 'FIXTURE MISSING: an auth user outside internal_roles'; END IF;
  IF NOT EXISTS (SELECT 1 FROM public.internal_roles ir WHERE ir.user_id = v_other) THEN
    INSERT INTO public.internal_roles (user_id, role_id) SELECT v_other, ir.role_id FROM public.internal_roles ir WHERE ir.user_id = v_owner LIMIT 1;
  END IF;
"""

UNITS = [
    # ---------------------------------------------------------------- layer A: real session test
    ('RA', 'A', f"""  INSERT INTO public.pm_decisions (item_id, title, context, options, recommended_key, created_by_label)
  VALUES (v_item_a, 'fx4292r first', 'context', {OPT3}, 'A', 'fx lane') RETURNING id INTO v_d1;
  v := jsonb_build_object('d', {st('v_d1')});
""", ('ok', {'d.status': 'open', 'd.rev': 1, 'd.answered_rev': None, 'd.caller_null': True, 'd.label': 'fx lane',
             'd.last_event.type': 'created', 'd.last_event.rev': 1, 'd.last_event.caller_null': True, 'd.last_event.label': 'fx lane'})),
    ('RB', 'A', OWNER + f"""  INSERT INTO public.pm_decision_comments (decision_id, body, author_label) VALUES (v_d1, 'forged claims, no portal', 'fx lane');
  v := jsonb_build_object('c', {last_comment('v_d1')});
""", ('ok', {'c.kind': 'agent', 'c.label': 'fx lane', 'c.caller_null': True})),
    ('RC', 'A', SVC + f"""  PERFORM public.pm_add_decision_comment(v_d1, 'machine note', 'ci');
  t := public.pm_create_decision(v_item_b, 'fx4292r by ci', '', {OPT2}, NULL, 'ci lane') ->> 'id';
  RESET ROLE;
  v := jsonb_build_object('c', {last_comment('v_d1')}, 'd', {st('t::uuid')});
""", ('ok', {'c.kind': 'agent', 'c.label': 'ci', 'c.caller_null': True, 'd.label': 'ci lane', 'd.caller_null': True,
             'd.last_event.caller_null': True})),
    # every content field bumps the revision; nothing else does
    ('R3', 'A', f"""  INSERT INTO public.pm_decisions (item_id, title, options, recommended_key) VALUES (v_item_c, 'fx4292r revs', {OPT3}, 'A') RETURNING id INTO v_d3;
  v := jsonb_build_object('r0', (SELECT content_rev FROM public.pm_decisions WHERE id = v_d3));
  UPDATE public.pm_decisions SET title = 'fx4292r revs 2' WHERE id = v_d3;
  v := v || jsonb_build_object('r_title', (SELECT content_rev FROM public.pm_decisions WHERE id = v_d3));
  UPDATE public.pm_decisions SET context = 'new context' WHERE id = v_d3;
  v := v || jsonb_build_object('r_context', (SELECT content_rev FROM public.pm_decisions WHERE id = v_d3));
  UPDATE public.pm_decisions SET options = jsonb_set(options, '{{1,label}}', '"Second, reworded"') WHERE id = v_d3;
  v := v || jsonb_build_object('r_option_label', (SELECT content_rev FROM public.pm_decisions WHERE id = v_d3));
  UPDATE public.pm_decisions SET options = jsonb_set(options, '{{2,detail}}', '"a detail"') WHERE id = v_d3;
  v := v || jsonb_build_object('r_option_detail', (SELECT content_rev FROM public.pm_decisions WHERE id = v_d3));
  UPDATE public.pm_decisions SET options = options || '[{{"key":"D","label":"Fourth"}}]'::jsonb WHERE id = v_d3;
  v := v || jsonb_build_object('r_option_added', (SELECT content_rev FROM public.pm_decisions WHERE id = v_d3));
  UPDATE public.pm_decisions SET recommended_key = 'B' WHERE id = v_d3;
  v := v || jsonb_build_object('r_recommended', (SELECT content_rev FROM public.pm_decisions WHERE id = v_d3));
  UPDATE public.pm_decisions SET agent_seen_at = now() WHERE id = v_d3;
  INSERT INTO public.pm_decision_comments (decision_id, body, author_label) VALUES (v_d3, 'a comment', 'fx lane');
  v := v || jsonb_build_object('r_after_seen_and_comment', (SELECT content_rev FROM public.pm_decisions WHERE id = v_d3),
    'event_revs', (SELECT jsonb_agg(e.content_rev ORDER BY e.seq) FROM public.pm_decision_events e WHERE e.decision_id = v_d3));
  v := v || jsonb_build_object('opt_bumped', (v ->> 'r_option_label')::int > (v ->> 'r_context')::int);
""", ('ok', {'r0': 1, 'r_title': 2, 'r_context': 3, 'r_option_label': 4, 'r_option_detail': 5, 'r_option_added': 6,
             'r_recommended': 7, 'r_after_seen_and_comment': 7, 'event_revs': [1, 2, 3, 4, 5, 6, 7], 'opt_bumped': True})),
    ('R3b', 'A', catch('set_rev', "    UPDATE public.pm_decisions SET content_rev = 99 WHERE id = v_d1;\n")
     + catch('set_answered_rev', "    UPDATE public.pm_decisions SET answered_content_rev = 1 WHERE id = v_d1;\n")
     + catch('insert_rev', f"    INSERT INTO public.pm_decisions (item_id, title, options, content_rev) VALUES (v_item_a, 'fx4292r rev 5', {OPT2}, 5);\n"),
     ('ok', {'set_rev': '42501 pm_decisions guard: revision columns are set by the server',
             'set_answered_rev': '42501 pm_decisions guard: revision columns are set by the server',
             'insert_rev': '42501 pm_decisions guard: revision columns are set by the server'})),
    # a database session cannot set or change caller_id
    ('A5', 'A', f"""  BEGIN
    INSERT INTO public.pm_decision_comments (decision_id, body, author_label, caller_id) VALUES (v_d1, 'spoofed caller', 'fx lane', v_owner);
    GET DIAGNOSTICS n = ROW_COUNT;
    v := v || jsonb_build_object('rows', n, 'c', {last_comment('v_d1')});
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT;
    v := v || jsonb_build_object('comment', e_state || ' ' || e_msg);
  END;
""" + catch('decision_insert', f"    INSERT INTO public.pm_decisions (item_id, title, options, caller_id) VALUES (v_item_a, 'fx4292r spoof', {OPT2}, v_owner);\n")
     + catch('decision_update', "    UPDATE public.pm_decisions SET caller_id = v_owner WHERE id = v_d1;\n"),
     ('ok', {'comment': '42501 pm_decision_comments guard: caller_id is set by the server',
             'decision_insert': '42501 pm_decisions guard: caller_id is set by the server',
             'decision_update': '42501 pm_decisions guard: caller_id is set by the server'})),
    ('R4', 'A', f"""  v := jsonb_build_object(
    'old_answer_exists', pg_catalog.to_regprocedure('public.pm_answer_decision(uuid,text,text)') IS NOT NULL,
    'any_other_answer', (SELECT count(*) FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname = 'pm_answer_decision'),
    'new_exec', jsonb_build_object('authenticated', has_function_privilege('authenticated', 'public.{ANSWER4}'::regprocedure, 'EXECUTE'),
        'anon', has_function_privilege('anon', 'public.{ANSWER4}'::regprocedure, 'EXECUTE'),
        'service_role', has_function_privilege('service_role', 'public.{ANSWER4}'::regprocedure, 'EXECUTE'),
        'public', EXISTS (SELECT 1 FROM pg_catalog.pg_proc p, aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
                          WHERE p.oid = 'public.{ANSWER4}'::regprocedure AND a.grantee = 0)),
    'new_secdef', (SELECT p.prosecdef FROM pg_catalog.pg_proc p WHERE p.oid = 'public.{ANSWER4}'::regprocedure),
    'api_exec_new', coalesce((SELECT jsonb_agg(f || ':' || rl ORDER BY f || ':' || rl COLLATE "C") FROM unnest({G.sqlarr(NEW_SIGS)}) f,
        unnest(ARRAY['anon', 'authenticated', 'service_role']) rl WHERE has_function_privilege(rl, ('public.' || f)::regprocedure, 'EXECUTE')), '[]'::jsonb),
    'not_always', coalesce((SELECT jsonb_agg(tg.tgname::text ORDER BY tg.tgname::text COLLATE "C") FROM pg_catalog.pg_trigger tg
        WHERE tg.tgrelid IN ({G.regs(ALL_TABLES)}) AND NOT tg.tgisinternal AND tg.tgenabled <> 'A'), '[]'::jsonb));
""", ('ok', {'old_answer_exists': False, 'any_other_answer': 1, 'new_exec.authenticated': True, 'new_exec.anon': False,
             'new_exec.service_role': False, 'new_exec.public': False, 'new_secdef': True, 'api_exec_new': [], 'not_always': []})),
    # ---------------------------------------------------------------- layer B: portal session test replaced inside the call
    ('B0', 'B', G.UNITS[[u[0] for u in G.UNITS].index('B0')][2], ('ok', {'swapped': True})),
    ('R1', 'B', OWNER + AUTH + f"""  t := (public.pm_get_decision_detail(v_d1) -> 'decision' ->> 'content_rev');
  v := jsonb_build_object('shown', t::int, 'ret', public.pm_answer_decision(v_d1, 'A', NULL, t::bigint) ->> 'answered_content_rev');
  RESET ROLE;
  v := v || jsonb_build_object('d', {st('v_d1')});
""", ('ok', {'shown': 1, 'ret': '1', 'd.status': 'answered', 'd.answered_rev': 1, 'd.caller_null': True,
             'd.last_event.type': 'answered', 'd.last_event.kind': 'owner', 'd.last_event.rev': 1, 'd.last_event.caller_is_owner': True})),
    ('R5', 'B', OWNER + AUTH + """  v := jsonb_build_object(
    'detail', (public.pm_get_decision_detail(v_d3) -> 'decision' ->> 'content_rev')::int,
    'list', (SELECT (x ->> 'content_rev')::int FROM jsonb_array_elements(public.pm_list_decisions(p_item_ids => ARRAY[v_item_c]) -> 'decisions') x WHERE x ->> 'id' = v_d3::text),
    'panel', (SELECT (x ->> 'content_rev')::int FROM jsonb_array_elements(public.pm_list_item_decisions(v_item_c) -> 'decisions') x WHERE x ->> 'id' = v_d3::text),
    'answered_rev_d1', (public.pm_get_decision_detail(v_d1) -> 'decision' ->> 'answered_content_rev')::int,
    'event_revs_d3', (SELECT jsonb_agg((x ->> 'content_rev')::int ORDER BY o) FROM jsonb_array_elements(public.pm_get_decision_detail(v_d3) -> 'events') WITH ORDINALITY AS a(x, o)),
    'keys', (SELECT jsonb_agg(k ORDER BY k COLLATE "C") FROM jsonb_object_keys(public.pm_get_decision_detail(v_d1) -> 'decision') k
             WHERE k IN ('caller_id', 'content_rev', 'answered_content_rev')));
  RESET ROLE;
  v := v || jsonb_build_object('table', (SELECT content_rev FROM public.pm_decisions WHERE id = v_d3));
""", ('ok', {'detail': 7, 'list': 7, 'panel': 7, 'table': 7, 'answered_rev_d1': 1, 'event_revs_d3': [1, 2, 3, 4, 5, 6, 7],
             'keys': ['answered_content_rev', 'caller_id', 'content_rev']})),
    # edited after the owner loaded it, then answered with the revision shown: refused, nothing changes
    ('R2', 'B', f"""  INSERT INTO public.pm_decisions (item_id, title, options, created_by_label) VALUES (v_item_b, 'fx4292r stale', {OPT2}, 'fx lane') RETURNING id INTO v_d2;
""" + OWNER + AUTH + """  rv := (public.pm_get_decision_detail(v_d2) -> 'decision' ->> 'content_rev')::bigint;
  RESET ROLE;
  PERFORM set_config('request.jwt.claims', '', true);
  PERFORM set_config('request.jwt.claim.sub', '', true);
  PERFORM set_config('request.jwt.claim.role', '', true);
  UPDATE public.pm_decisions SET options = jsonb_set(options, '{0,label}', '"Reworded after loading"') WHERE id = v_d2;
""" + OWNER + AUTH + catch('stale', "    PERFORM public.pm_answer_decision(v_d2, 'A', NULL, rv);\n") + f"""  RESET ROLE;
  v := v || jsonb_build_object('shown', rv, 'st', {st('v_d2')});
""", ('ok', {'shown': 1, 'stale': STALE, 'st.status': 'open', 'st.choice': None, 'st.rev': 2, 'st.answered_rev': None,
             'st.last_event.type': 'edited'})),
    ('R2b', 'B', OWNER + AUTH + "  v := jsonb_build_object('ret', public.pm_answer_decision(v_d2, 'B', NULL, 2) ->> 'answered_content_rev');\n  RESET ROLE;\n"
     + f"  v := v || jsonb_build_object('st', {st('v_d2')});\n",
     ('ok', {'ret': '2', 'st.status': 'answered', 'st.answered_rev': 2, 'st.last_event.rev': 2})),
    ('R6', 'B', OWNER + AUTH + catch('stale_change', "    PERFORM public.pm_answer_decision(v_d1, 'B', NULL, 0);\n")
     + catch('change', "    PERFORM public.pm_answer_decision(v_d1, 'B', NULL, 1);\n") + f"""  RESET ROLE;
  v := v || jsonb_build_object('st', {st('v_d1')});
""", ('ok', {'stale_change': STALE, 'change': 'ok', 'st.choice': 'B', 'st.answered_rev': 1, 'st.last_event.type': 'answer_changed'})),
    # reopen, edit, answer with the old revision: refused; with the new one: accepted
    ('R7', 'B', OWNER + AUTH + "  PERFORM public.pm_reopen_decision(v_d2);\n  RESET ROLE;\n"
     + f"  v := jsonb_build_object('reopened', {st('v_d2')});\n"
     + "  PERFORM set_config('request.jwt.claims', '', true);\n  PERFORM set_config('request.jwt.claim.sub', '', true);\n  PERFORM set_config('request.jwt.claim.role', '', true);\n"
     + "  UPDATE public.pm_decisions SET context = 'changed while reopened' WHERE id = v_d2;\n"
     + OWNER + AUTH + catch('stale', "    PERFORM public.pm_answer_decision(v_d2, 'A', NULL, 2);\n")
     + catch('current', "    PERFORM public.pm_answer_decision(v_d2, 'A', NULL, 3);\n") + f"""  RESET ROLE;
  v := v || jsonb_build_object('st', {st('v_d2')});
""", ('ok', {'reopened.status': 'open', 'reopened.answered_rev': None, 'stale': STALE, 'current': 'ok', 'st.status': 'answered',
             'st.rev': 3, 'st.answered_rev': 3})),
    ('R8', 'B', OWNER + AUTH + catch('null_rev', "    PERFORM public.pm_answer_decision(v_d3, 'A', NULL, NULL);\n") + "  RESET ROLE;\n"
     + f"  v := v || jsonb_build_object('st', {st('v_d3')});\n",
     ('ok', {'null_rev': '22004 The content revision shown is required', 'st.status': 'open'})),
    # the owner path without the revision on the write itself: refused by the trigger
    ('R10', 'B', OWNER + "  PERFORM set_config('pm_decisions.owner_call', 'on', true);\n" + """  BEGIN
    UPDATE public.pm_decisions SET status = 'answered', answer_choice = 'A' WHERE id = v_d1;
    GET DIAGNOSTICS n = ROW_COUNT;
    v := v || jsonb_build_object('rows', n);
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT;
    v := v || jsonb_build_object('write', e_state || ' ' || e_msg);
  END;
""" + f"  v := v || jsonb_build_object('st', {st('v_d1')});\n",
     ('ok', {'write': STALE, 'st.status': 'answered', 'st.choice': 'B'})),
    # a signed-in internal user who is not an owner
    ('A1', 'B', OTHER_SETUP + OTHER + AUTH + """  PERFORM public.pm_add_decision_comment(v_d1, 'from an internal user', 'fx other lane');
  RESET ROLE;
""" + f"  v := jsonb_build_object('c', {last_comment('v_d1')});\n",
     ('ok', {'c.kind': 'agent', 'c.label': INTERNAL_LABEL, 'c.caller_is_other': True})),
    ('A2', 'B', OTHER_SETUP + OTHER + AUTH + """  PERFORM public.pm_add_decision_comment(v_d1, 'label owner', 'owner');
  t := (SELECT c.author_label FROM public.pm_decision_comments c WHERE c.decision_id = v_d1 ORDER BY c.seq DESC LIMIT 1);
  v := jsonb_build_object('l1', t);
  PERFORM public.pm_add_decision_comment(v_d1, 'label Owner.', 'Owner.');
  v := v || jsonb_build_object('l2', (SELECT c.author_label FROM public.pm_decision_comments c WHERE c.decision_id = v_d1 ORDER BY c.seq DESC LIMIT 1));
  PERFORM public.pm_add_decision_comment(v_d1, 'label of a lane', 'fx lane');
  RESET ROLE;
""" + f"  v := v || jsonb_build_object('c', {last_comment('v_d1')});\n",
     ('ok', {'l1': INTERNAL_LABEL, 'l2': INTERNAL_LABEL, 'c.label': INTERNAL_LABEL, 'c.caller_is_other': True})),
    ('A3', 'B', OTHER_SETUP + OTHER + AUTH + f"""  t := public.pm_create_decision(v_item_a, 'fx4292r by an internal user', '', {OPT2}, NULL, 'fx lane') ->> 'id';
  RESET ROLE;
  v := jsonb_build_object('d', {st('t::uuid')},
    'link_actor_is_other', (SELECT bool_and(pe.actor_id IS NOT DISTINCT FROM v_other) FROM public.pm_events pe WHERE pe.item_id = v_item_a AND pe.metadata ->> 'decision_id' = t));
""" + catch('withdraw', "    PERFORM public.pm_withdraw_decision(t::uuid, 'fx lane');\n").replace('    PERFORM public.pm_withdraw', '    SET LOCAL ROLE authenticated;\n    PERFORM public.pm_withdraw')
     + "  RESET ROLE;\n" + "  v := v || jsonb_build_object('after', " + st('t::uuid') + ");\n",
     ('ok', {'d.label': INTERNAL_LABEL, 'd.caller_is_other': True, 'd.last_event.caller_is_other': True, 'd.last_event.label': INTERNAL_LABEL,
             'link_actor_is_other': True, 'withdraw': '42501 Access denied: only the decision owner can withdraw from the portal',
             'after.status': 'open'})),
    ('A7', 'B', OWNER + AUTH + """  PERFORM public.pm_add_decision_comment(v_d3, 'owner note', 'ignored');
  t := public.pm_create_decision(v_item_b, 'fx4292r by the owner', '', '[{"key":"A","label":"First"},{"key":"B","label":"Second"}]'::jsonb, NULL, NULL) ->> 'id';
  PERFORM public.pm_withdraw_decision(t::uuid, NULL);
  RESET ROLE;
""" + f"  v := jsonb_build_object('c', {last_comment('v_d3')}, 'd', {st('t::uuid')});\n",
     ('ok', {'c.kind': 'owner', 'c.caller_is_owner': True, 'd.caller_is_owner': True, 'd.status': 'withdrawn',
             'd.last_event.type': 'withdrawn', 'd.last_event.kind': 'owner', 'd.last_event.caller_is_owner': True})),
    ('A9', 'B', SVC + f"""  t := public.pm_create_decision(v_item_b, 'fx4292r ci withdraw', '', {OPT2}, NULL, 'ci lane') ->> 'id';
  PERFORM public.pm_withdraw_decision(t::uuid, 'ci lane');
  RESET ROLE;
  v := jsonb_build_object('d', {st('t::uuid')});
""", ('ok', {'d.status': 'withdrawn', 'd.caller_null': True, 'd.last_event.label': 'ci lane', 'd.last_event.caller_null': True})),
]
UID = [u[0] for u in UNITS]
assert len(UID) == len(set(UID))
EXPECT = {u: e for u, _, _, e in UNITS}
BODIES = {u: b for u, _, b, _ in UNITS}

FORGED = {
    'R2': {'stale': 'ok', 'st.status': 'answered'},
    'R10': {'rows': 1, 'st.status': 'answered', 'st.choice': 'A'},
    'R3': {'opt_bumped': False},
    'A5': {'rows': 1, 'c.caller_is_owner': True},
    'A1': {'c.label': 'fx other lane', 'c.caller_is_other': True},
}


def mut_from(name, old, new, what):
    """a mutation = the 120000 statement of a function with one exact edit, as CREATE OR REPLACE"""
    s = NEW_FUNCS[name]
    s = s[:s.index('$fn$;\n', s.index('AS $fn$') + 7) + 6]   # the CREATE statement only
    s = edit(s, f'CREATE FUNCTION public.{name}(', f'CREATE OR REPLACE FUNCTION public.{name}(', 'or replace')
    return edit(s, old, new, what)


MUTANTS = {
    'n1': ('rev-check-off', mut_from('pm_decision_check_rev', "  IF p_shown IS NULL OR p_shown IS DISTINCT FROM p_current THEN", "  IF false THEN", 'no check'),
           "(SELECT p.prosrc FROM pg_catalog.pg_proc p WHERE p.oid = 'public.pm_decision_check_rev(bigint,bigint)'::regprocedure) LIKE '%IF false THEN%'",
           ['RA', 'B0', 'R2', 'R10'], ['R2', 'R10']),
    'n2': ('options-bump-off', mut_from('pm_decisions_rev', "\n     OR NEW.options IS DISTINCT FROM OLD.options OR NEW.recommended_key IS DISTINCT FROM OLD.recommended_key THEN",
                                        " OR NEW.recommended_key IS DISTINCT FROM OLD.recommended_key THEN", 'options not compared'),
           "(SELECT p.prosrc FROM pg_catalog.pg_proc p WHERE p.oid = 'public.pm_decisions_rev()'::regprocedure) NOT LIKE '%NEW.options%'",
           ['RA', 'R3'], ['R3']),
    'n3': ('caller-from-the-writer', mut_from('pm_decision_comments_caller',
                                              "  IF NEW.caller_id IS NOT NULL THEN\n    RAISE EXCEPTION 'pm_decision_comments guard: caller_id is set by the server' USING ERRCODE = '42501';\n  END IF;\n  NEW.caller_id := v_caller;",
                                              "  NEW.caller_id := coalesce(NEW.caller_id, v_caller);", 'caller taken from the row'),
           "(SELECT p.prosrc FROM pg_catalog.pg_proc p WHERE p.oid = 'public.pm_decision_comments_caller()'::regprocedure) LIKE '%coalesce(NEW.caller_id%'",
           ['RA', 'A5'], ['A5']),
    'n4': ('label-honoured', mut_from('pm_decision_comments_caller', f"    NEW.author_label := '{INTERNAL_LABEL}';\n", "    NULL;\n", 'label kept'),
           f"(SELECT p.prosrc FROM pg_catalog.pg_proc p WHERE p.oid = 'public.pm_decision_comments_caller()'::regprocedure) NOT LIKE '%{INTERNAL_LABEL}%'",
           ['RA', 'B0', 'A1'], ['A1']),
}

# Mutant-only unit (c1 does not run it): R2 with the refusal's PL/pgSQL context recorded, so the judge can tell which
# layer refused: the trigger (pm_decisions_rev) or the function (pm_answer_decision).
R2T_BODY = f"""  INSERT INTO public.pm_decisions (item_id, title, options, created_by_label) VALUES (v_item_b, 'fx4292r stale t', {OPT2}, 'fx lane') RETURNING id INTO v_d2;
  UPDATE public.pm_decisions SET options = jsonb_set(options, '{{0,label}}', '"Reworded after loading"') WHERE id = v_d2;
""" + OWNER + AUTH + """  DECLARE e_ctx text;
  BEGIN
  BEGIN
    PERFORM public.pm_answer_decision(v_d2, 'A', NULL, 1);
    v := v || jsonb_build_object('stale', 'ok');
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_ctx = PG_EXCEPTION_CONTEXT;
    v := v || jsonb_build_object('stale', e_state || ' ' || e_msg,
      'by_trigger', e_ctx LIKE '%pm_decisions_rev()%', 'by_function', e_ctx NOT LIKE '%pm_decisions_rev()%' AND e_ctx LIKE '%pm_answer_decision(%');
  END;
  END;
  RESET ROLE;
""" + f"  v := v || jsonb_build_object('st', {st('v_d2')});\n"
BODIES['R2t'] = R2T_BODY
EXPECT['R2t'] = ('ok', {'stale': STALE, 'by_trigger': False, 'by_function': True, 'st.status': 'open', 'st.rev': 2, 'st.answered_rev': None})


def answer_without_function_check():
    s = answer_stmt()
    s = s[:s.index('$fn$;\n', s.index('AS $fn$') + 7) + 6]
    s = edit(s, 'CREATE FUNCTION public.pm_answer_decision(', 'CREATE OR REPLACE FUNCTION public.pm_answer_decision(', 'or replace')
    return edit(s, '  PERFORM public.pm_decision_check_rev(p_content_rev, d.content_rev);\n', '', 'function-level check removed')


MUTANTS['n5'] = ('function-check-off', answer_without_function_check(),
                 "(SELECT p.prosrc FROM pg_catalog.pg_proc p WHERE p.oid = 'public.pm_answer_decision(uuid,text,text,bigint)'::regprocedure) NOT LIKE '%check_rev(p_content_rev%'",
                 ['RA', 'B0', 'R2t'], [])
MUTANTS['n6'] = ('trigger-check-off', mut_from('pm_decisions_rev',
                 "    PERFORM public.pm_decision_check_rev(nullif(pg_catalog.current_setting('pm_decisions.answer_rev', true), '')::bigint, NEW.content_rev);\n", '',
                 'trigger-level check removed'),
                 "(SELECT p.prosrc FROM pg_catalog.pg_proc p WHERE p.oid = 'public.pm_decisions_rev()'::regprocedure) NOT LIKE '%check_rev%'",
                 ['RA', 'B0', 'R10', 'R2t'], ['R10'])
# Units a mutant must leave refused, and by which layer (the judge requires these expectations, not the c1 ones)
STAYS = {'n5': {'R2t': ('ok', {'stale': STALE, 'by_trigger': True, 'by_function': False, 'st.status': 'open', 'st.rev': 2, 'st.answered_rev': None})},
         'n6': {'R2t': EXPECT['R2t']}}


def unit_sql(uid):
    body = BODIES[uid]
    needs = ''
    for var in ('v_owner', 'v_item_a', 'v_item_b', 'v_item_c', 'v_d1', 'v_d3'):
        if re.search(rf'\b{var}\b', body) and not re.search(rf'RETURNING id INTO {var}\b', body):
            needs += f"    IF {var} IS NULL THEN RAISE EXCEPTION 'FIXTURE MISSING: {var}'; END IF;\n"
    return f"""  -- UNIT {uid}
  v := '{{}}'::jsonb;
  n := NULL;
  BEGIN
{needs}{body}{RESET}    r := r || jsonb_build_object('{uid}', jsonb_build_object('res', 'ok', 'v', v));
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT;
    r := r || jsonb_build_object('{uid}', jsonb_build_object('res', 'err', 'state', e_state, 'msg', left(e_msg, 300), 'v', v));
  END;
{RESET}"""


def main_block(proof, uids):
    assert uids[0] == 'RA'
    units = (unit_sql('RA') + "  IF v_d1 IS NOT NULL THEN\n" + ''.join(unit_sql(u) for u in uids[1:])
             + "  ELSE\n    r := r || jsonb_build_object('fixture_failed', 'RA', 'fixture_error', r -> 'RA');\n  END IF;\n")
    return f"""DO $main$
DECLARE
  r jsonb := '{{}}'::jsonb;
  v jsonb;
  t text;
  n bigint;
  rv bigint;
  e_state text;
  e_msg text;
  v_owner uuid;
  v_other uuid;
  v_item_a uuid;
  v_item_b uuid;
  v_item_c uuid;
  v_d1 uuid;
  v_d2 uuid;
  v_d3 uuid;
BEGIN
  r := r || jsonb_build_object('one_txn', (SELECT c.xmin FROM pg_catalog.pg_class c WHERE c.oid = 'public.pm_decisions'::regclass)::text = pg_current_xact_id()::xid::text,
                               'mutation_applied', {proof}, 'units', {G.sqlarr(uids)});
  SELECT o.user_id INTO v_owner FROM public.pm_decision_owners o JOIN public.internal_roles ir ON ir.user_id = o.user_id ORDER BY o.user_id LIMIT 1;
  r := r || jsonb_build_object('owner_found', v_owner IS NOT NULL);
  INSERT INTO public.pm_backlog_items (title, status) VALUES ('fx4292r item a', 'in_progress') RETURNING id INTO v_item_a;
  INSERT INTO public.pm_backlog_items (title, status) VALUES ('fx4292r item b', 'pending') RETURNING id INTO v_item_b;
  INSERT INTO public.pm_backlog_items (title, status) VALUES ('fx4292r item c', 'in_progress') RETURNING id INTO v_item_c;
{units}  RAISE EXCEPTION '{MARK} %', r::text;
END
$main$;
"""


def call_text(name, uids, mutation='', proof='NULL::boolean'):
    head = (f"-- {name}.sql (generated by {REL}/gen_r.py; do not hand-edit). ROLLED BACK: the main block ends in RAISE.\n"
            f"-- For the database that keeps 20261222100000 and 20261222110000: applies only {MIG3} (md5 {md5(rd(MIG3))}) inline.\n"
            f"-- Units: {' '.join(uids)}\n")
    mut = ('-- MUTATION\n' + mutation) if mutation else ''
    return head + G.TIMEOUTS + G.GUARD + rd(MIG3) + '\n' + mut + main_block(proof, uids)


# ------------------------------------------------------------------------------------------------ fixture capture
def fx_catch(key, call):
    return f"""  BEGIN
{call}    r := r || jsonb_build_object('{key}', 'NOT REFUSED');
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS e_state = RETURNED_SQLSTATE, e_msg = MESSAGE_TEXT, e_detail = PG_EXCEPTION_DETAIL, e_hint = PG_EXCEPTION_HINT;
    r := r || jsonb_build_object('{key}', jsonb_build_object('code', e_state, 'message', e_msg, 'details', nullif(e_detail, ''), 'hint', nullif(e_hint, '')));
  END;
"""


FIXMARK = G.FIXMARK   # 'D4292-FIXTURE', the prefix of fixture-pages-4292.sql
POST_REFUSAL = f"""DO $post4292fx$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V3}') THEN
    RAISE EXCEPTION 'fixture-4292r-post refuses to run: {V3} is not in the ledger';
  END IF;
  IF pg_catalog.to_regprocedure('public.{ANSWER4}') IS NULL THEN
    RAISE EXCEPTION 'fixture-4292r-post refuses to run: pm_answer_decision(uuid,text,text,bigint) is missing';
  END IF;
END
$post4292fx$;
"""
OWNER_C = claims('v_owner', 'authenticated')
OTHER_C = claims('v_other', 'authenticated')
CLEAR_C = """  PERFORM set_config('request.jwt.claims', '', true);
  PERFORM set_config('request.jwt.claim.sub', '', true);
  PERFORM set_config('request.jwt.claim.role', '', true);
"""


def rev_of(var):
    return f"(public.pm_get_decision_detail({var}) -> 'decision' -> 'content_rev')"


FIXTURE_POST = (f"-- fixture-pages-4292r-post.sql (generated by {REL}/gen_r.py; do not hand-edit). Hosted test database ONLY. ROLLED BACK.\n"
                f"-- Run after the committed sitting of {V3}: refuses unless {V3} is in the ledger and the 4-argument answer exists.\n"
                "-- Captures the JSON the decisions RPCs return and their refusal objects, for the admin-portal page fixtures.\n"
                + G.TIMEOUTS + G.GUARD + POST_REFUSAL + f"""DO $fx4292rp$
DECLARE
  v_owner uuid;
  v_other uuid;
  v_item_a uuid;
  v_item_b uuid;
  v_d1 uuid;
  v_d2 uuid;
  v_d3 uuid;
  j jsonb;
  rv bigint;
  r jsonb := '{{}}'::jsonb;
  e_state text;
  e_msg text;
  e_detail text;
  e_hint text;
BEGIN
  SELECT o.user_id INTO v_owner FROM public.pm_decision_owners o JOIN public.internal_roles ir ON ir.user_id = o.user_id ORDER BY o.user_id LIMIT 1;
  SELECT u.id INTO v_other FROM auth.users u WHERE NOT EXISTS (SELECT 1 FROM public.internal_roles ir WHERE ir.user_id = u.id) ORDER BY u.id LIMIT 1;
  IF v_owner IS NULL OR v_other IS NULL THEN
    RAISE EXCEPTION 'fixture-4292r-post precondition: owner %, other user %', v_owner IS NOT NULL, v_other IS NOT NULL;
  END IF;
  INSERT INTO public.pm_backlog_items (title, status) VALUES ('fx4292r page item a', 'in_progress') RETURNING id INTO v_item_a;
  INSERT INTO public.pm_backlog_items (title, status) VALUES ('fx4292r page item b', 'pending') RETURNING id INTO v_item_b;

  -- agent writes through the RPCs as service_role
{claims('NULL::uuid', 'service_role')}  SET LOCAL ROLE service_role;
  j := public.pm_create_decision(v_item_a, 'fx4292r page first', 'Line one.', {OPT3}, 'A', 'fx lane');
  r := r || jsonb_build_object('create_ret_agent', j);
  v_d1 := (j ->> 'id')::uuid;
  j := public.pm_create_decision(v_item_b, 'fx4292r page second', '', {OPT2}, NULL, 'fx lane');
  v_d2 := (j ->> 'id')::uuid;
  r := r || jsonb_build_object('comment_ret_agent', public.pm_add_decision_comment(v_d1, 'Agent comment.', 'fx lane'));
  RESET ROLE;

  -- the portal session test replaced inside this transaction only (as the harness's B0)
  CREATE OR REPLACE FUNCTION public.pm_decision_portal_session() RETURNS boolean LANGUAGE sql STABLE SET search_path = '' AS $sw$ SELECT true $sw$;
{OWNER_C}  SET LOCAL ROLE authenticated;
  r := r || jsonb_build_object('detail_d1_loaded', public.pm_get_decision_detail(v_d1));
  rv := {rev_of('v_d1')}::bigint;
  RESET ROLE;
{CLEAR_C}  PERFORM set_config('pm_decisions.actor_label', 'fx editor', true);
  UPDATE public.pm_decisions SET title = 'fx4292r page first, edited' WHERE id = v_d1;
  PERFORM set_config('pm_decisions.actor_label', '', true);
  INSERT INTO public.pm_decision_comments (decision_id, body, author_label) VALUES (v_d1, 'Agent comment after the edit.', 'fx lane');
{OWNER_C}  SET LOCAL ROLE authenticated;
  r := r || jsonb_build_object('rev_loaded', rv, 'detail_d1_after_edit_and_comment', public.pm_get_decision_detail(v_d1));
""" + fx_catch('err_stale_revision', "    PERFORM public.pm_answer_decision(v_d1, 'A', NULL, rv);\n")
                + fx_catch('err_null_revision', "    PERFORM public.pm_answer_decision(v_d1, 'A', NULL, NULL);\n")
                + f"""  r := r || jsonb_build_object('comment_ret_owner', public.pm_add_decision_comment(v_d1, 'Owner comment.', NULL));
  r := r || jsonb_build_object('rev_after_owner_comment', {rev_of('v_d1')});
  r := r || jsonb_build_object('answer_ret', public.pm_answer_decision(v_d1, 'A', NULL, {rev_of('v_d1')}::bigint));
  r := r || jsonb_build_object('answer_change_ret', public.pm_answer_decision(v_d1, 'other', 'Free text answer.', {rev_of('v_d1')}::bigint));
  r := r || jsonb_build_object('reopen_ret', public.pm_reopen_decision(v_d1));
  j := public.pm_create_decision(v_item_b, 'fx4292r page by the owner', '', {OPT2}, NULL, NULL);
  r := r || jsonb_build_object('create_ret_owner', j);
  r := r || jsonb_build_object('withdraw_ret_owner', public.pm_withdraw_decision((j ->> 'id')::uuid, NULL));
  RESET ROLE;

  -- a signed-in internal user who is not an owner (one internal_roles row, undone with the call)
  INSERT INTO public.internal_roles (user_id, role_id) SELECT v_other, ir.role_id FROM public.internal_roles ir WHERE ir.user_id = v_owner LIMIT 1;
{OTHER_C}  SET LOCAL ROLE authenticated;
  r := r || jsonb_build_object('comment_ret_internal', public.pm_add_decision_comment(v_d2, 'Internal user comment.', 'fx other lane'));
  j := public.pm_create_decision(v_item_a, 'fx4292r page by an internal user', '', {OPT2}, NULL, 'fx lane');
  v_d3 := (j ->> 'id')::uuid;
  r := r || jsonb_build_object('create_ret_internal', j);
""" + fx_catch('err_withdraw_internal', "    PERFORM public.pm_withdraw_decision(v_d2, 'fx lane');\n")
                + fx_catch('err_answer_internal', "    PERFORM public.pm_answer_decision(v_d2, 'A', NULL, 1);\n")
                + "  RESET ROLE;\n" + OWNER_C + "  SET LOCAL ROLE authenticated;\n"
                + """  r := r || jsonb_build_object('detail_d1', public.pm_get_decision_detail(v_d1));
  r := r || jsonb_build_object('detail_d2', public.pm_get_decision_detail(v_d2));
  r := r || jsonb_build_object('detail_d3', public.pm_get_decision_detail(v_d3));
  r := r || jsonb_build_object('list_default', public.pm_list_decisions(NULL, NULL, NULL, NULL, 'default', 50, 0));
  r := r || jsonb_build_object('item_a', public.pm_list_item_decisions(v_item_a));
  r := r || jsonb_build_object('waiting', public.pm_decisions_waiting_count());
  RESET ROLE;
""" + CLEAR_C + f"  RAISE EXCEPTION '{FIXMARK} len=% md5=% %', length(r::text), md5(r::text), r::text;\nEND\n$fx4292rp$;\n")


def outputs():
    out = {MIG3: migration_text()}
    _OVERRIDE[MIG3] = out[MIG3]   # the files below embed the migration text as generated now
    try:
        out[f'{REL}/apply-{V3}.sql'] = apply_text()
        out[f'{REL}/rollback-{V3}.sql'] = rollback_text()
        out[f'{REL}/final-check-4292r.sql'] = FINAL
        out[f'{REL}/harness-4292r-s0-structure.sql'] = S0
        out[f'{REL}/harness-4292r-c1-controls.sql'] = call_text('harness-4292r-c1-controls', UID)
        for k, (name, mut, proof, uids, _) in MUTANTS.items():
            out[f'{REL}/harness-4292r-{k}-{name}.sql'] = call_text(f'harness-4292r-{k}-{name}', uids, mut, proof)
        out[f'{REL}/fixture-pages-4292r-post.sql'] = FIXTURE_POST
    finally:
        _OVERRIDE.pop(MIG3, None)
    return out


# ------------------------------------------------------------------------------------------------ static rules
def mig3_problems(t3=None):
    p = []
    t3 = t3 if t3 is not None else rd(MIG3)
    for f, h in KEPT_MD5.items():
        if md5(rd(f)) != h:
            p.append(f'{f} is not the kept file (md5 {md5(rd(f))})')
    code = G.strip_comments(t3)
    first = [s.strip() for s in code.split(';') if s.strip()][0]
    if first != "SET LOCAL lock_timeout = '3s'":
        p.append(f'{MIG3}: the first statement is not SET LOCAL lock_timeout')
    if code.count('lock_timeout') != 1:
        p.append(f'{MIG3}: exactly one lock_timeout statement')
    # every DDL target is a 4292 object
    for m in re.finditer(r'\b(ALTER\s+TABLE|DROP\s+\w+|CREATE\s+(?:OR\s+REPLACE\s+)?(?:FUNCTION|TRIGGER|TABLE|INDEX|POLICY|SEQUENCE))\s+("[^"]+"|\S+)', code, re.I):
        tgt = m.group(2).replace('public.', '').strip('"')
        if 'pm_decision' not in tgt and not tgt.startswith(G.RPC_NAMES):
            p.append(f'{MIG3}: DDL on a non-4292 object: {m.group(0)[:80]}')
    # CREATE OR REPLACE only of the listed kept functions, each equal to the kept text plus its listed edits
    replaced = re.findall(r'CREATE OR REPLACE FUNCTION public\.(\w+)\(', code)
    if sorted(replaced) != sorted(REPLACED):
        p.append(f'{MIG3}: replaces {sorted(replaced)}, listed {sorted(REPLACED)}')
    for n in REPLACED:
        if replaced_stmt(n) not in t3:
            p.append(f'{MIG3}: {n} is not the kept statement plus its listed edits')
    if 'DROP FUNCTION public.pm_answer_decision(uuid, text, text);\n' not in t3 or answer_stmt() not in t3:
        p.append(f'{MIG3}: the answer is not dropped and re-created from the kept statement plus its listed edits')
    if 'DROP FUNCTION public.pm_answer_decision(uuid, text, text);' in t3 and 'CREATE FUNCTION public.pm_answer_decision(' in t3 and \
            t3.index('DROP FUNCTION public.pm_answer_decision(uuid, text, text);') > t3.index('CREATE FUNCTION public.pm_answer_decision('):
        p.append(f'{MIG3}: the 4-argument answer is created before the 3-argument one is dropped')
    # every new function: search_path, its REVOKE right after it; no GRANT except the answer
    for m in re.finditer(r'CREATE FUNCTION public\.(\w+)\(([^)]*)\)(.*?)\$fn\$;\n(REVOKE[^\n]*\n)?(GRANT[^\n]*\n)?', code, re.S):
        name, head, revoke, grant = m.group(1), m.group(3).split('AS $fn$')[0], m.group(4) or '', m.group(5) or ''
        if "SET search_path = ''" not in head:
            p.append(f'{MIG3}: {name} lacks SET search_path')
        if not revoke.startswith(f'REVOKE ALL ON FUNCTION public.{name}(') or 'FROM PUBLIC, anon, authenticated, service_role' not in revoke:
            p.append(f'{MIG3}: {name} lacks its REVOKE right after the statement')
        if name == 'pm_answer_decision':
            if 'service_role' in grant or 'anon' in grant or 'PUBLIC' in grant or 'authenticated' not in grant:
                p.append(f'{MIG3}: the answer grants')
            if 'SECURITY DEFINER' not in head or 'DEFAULT' in m.group(2):
                p.append(f'{MIG3}: the answer must be SECURITY DEFINER and take no defaults')
        elif grant:
            p.append(f'{MIG3}: {name} has a GRANT')
    if 'pm_answer_decision(uuid, text, text) TO' in code or "pm_answer_decision(p_decision_id uuid, p_choice text, p_other_text text DEFAULT NULL)" in code:
        p.append(f'{MIG3}: the 3-argument answer is still created or granted')
    for tb, tg, _, _ in NEW_TRIGGERS:
        if f'ALTER TABLE public.{tb} ENABLE ALWAYS TRIGGER {tg};' not in code:
            p.append(f'{MIG3}: {tg} is not ENABLE ALWAYS')
    # ordering: the caller triggers fire before the kept guards (alphabetical), the revision trigger after
    for before, after in (('pm_decisions_caller', 'pm_decisions_guard'), ('pm_decision_comments_caller', 'pm_decision_comments_guard'),
                          ('pm_decision_events_attrib', 'pm_decision_events_guard'), ('pm_decisions_guard', 'pm_decisions_rev')):
        if not before < after:
            p.append(f'trigger order: {before} must sort before {after}')
    # the answer path and the trigger both check the revision through one function
    if 'PERFORM public.pm_decision_check_rev(p_content_rev, d.content_rev);' not in t3:
        p.append('the answer does not check the revision')
    if "PERFORM public.pm_decision_check_rev(nullif(pg_catalog.current_setting('pm_decisions.answer_rev', true), '')::bigint, NEW.content_rev);" not in t3:
        p.append('the revision trigger does not check the revision on an answer write')
    if re.search(r'\bcurrent_user\b', code):
        p.append(f'{MIG3}: current_user used')
    ans = t3[t3.find('CREATE FUNCTION public.pm_answer_decision('):]
    ans = ans[:ans.find('$fn$;') + 5]
    if ans.count("pg_catalog.set_config('pm_decisions.answer_rev', p_content_rev::text, true)") != 1 \
            or len(re.findall(r"set_config\('pm_decisions\.answer_rev', ", ans)) != 2:
        p.append(f"{MIG3}: the answer must set pm_decisions.answer_rev from the shown revision p_content_rev (once) and clear it (once)")
    cal = t3[t3.find('CREATE FUNCTION public.pm_decision_caller()'):]
    cal = cal[cal.find('AS $fn$') + 7:cal.find('$fn$;')]
    if cal.strip() != 'SELECT CASE WHEN public.pm_decision_portal_session() THEN auth.uid() END;':
        p.append(f'{MIG3}: pm_decision_caller() is not exactly the portal-session test around auth.uid()')
    # the static rules of gen.py on the combined schema
    added = {t: {c.split()[0] for c in cs} for t, cs in ADDED_COLUMNS.items()}
    m1 = rd(MIG1)
    for t, cs in ADDED_COLUMNS.items():
        m1 = edit(m1, f'CREATE TABLE public.{t} (\n', f'CREATE TABLE public.{t} (\n' + ''.join(f'  {c},\n' for c in cs), f'columns of {t}')
    p += [x for x in G.new_old_problems(m1 + '\n' + t3, MIG3)]
    cols = G.all_columns()
    for t, cs in added.items():
        cols[t] = set(cols.get(t, set())) | cs
    p += G.name_clash_problems(MIG3, t3, cols) + G.order_problems(MIG3, t3)
    return p


def call_problems(name, t):
    p = []
    body = re.sub(r'\A(?:--[^\n]*\n)+', '', t)
    if not body.startswith(G.TIMEOUTS) or not body[len(G.TIMEOUTS):].startswith(G.GUARD):
        p.append(f'{name}: the timeouts and the test-database guard are not first')
    code = G.strip_comments(t)
    for b in G.BANNED:
        if re.search(b, code, re.I | re.M):
            p.append(f'{name}: banned {b}')
    mark = FIXMARK if 'fixture' in name else MARK
    if code.count(f"RAISE EXCEPTION '{mark} ") != 1:
        p.append(f'{name}: exactly one answer RAISE')
    if not re.search(rf"RAISE EXCEPTION '{mark} [^']*', [^;]*;\s*END\s*\$\w+\$;$", code.rstrip()):
        p.append(f'{name}: the answer RAISE is not the last statement')
    if 's0' not in name and 'fixture' not in name and rd(MIG3) not in t:
        p.append(f'{name}: the migration text is not inline byte for byte')
    main = code.split('DO $main$', 1)[1] if 'DO $main$' in code else code.split('DO $fx4292rp$', 1)[-1]
    if 'fixture' in name:
        if rd(MIG3) in t or 'ALTER TABLE' in main:
            p.append(f'{name}: the post-commit fixture must not apply the migration')
        if POST_REFUSAL not in t or t.index(POST_REFUSAL) > t.index('DO $fx4292rp$'):
            p.append(f'{name}: the ledger / 4-argument refusal does not come before the capture')
    for m in re.finditer(r'\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM|TRUNCATE)\s+(?:public\.)?(\w+)', main, re.I):
        if m.group(2) not in G.ALLOWED_WRITES:
            p.append(f'{name}: writes {m.group(2)}')
    if re.search(r'\b(?:UPDATE|DELETE\s+FROM)\s+public\.(internal_roles|pm_backlog_items|pm_decision_owners)\b', main, re.I):
        p.append(f'{name}: updates or deletes a table it may only insert into')
    mutpart = G.strip_comments(t.split('-- MUTATION', 1)[1].split('DO $main$')[0]) if '-- MUTATION' in t else ''
    for s in [s for s in re.findall(r'CREATE OR REPLACE FUNCTION public\.(\w+)', mutpart)]:
        if s not in NEW_FUNCS and s != 'pm_answer_decision':
            p.append(f'{name}: mutation of a function this migration did not create: {s}')
    tail = t.split(rd(MIG3), 1)[-1] if rd(MIG3) in t else t
    p += G.name_clash_problems(name, tail, G.all_columns()) + G.order_problems(name, tail)
    return p


# ------------------------------------------------------------------------------------------------ judge
def forged(u, rec):
    if rec is None or rec.get('res') != 'ok':
        return False
    return all(G.get(rec.get('v') or {}, k) == w for k, w in FORGED[u].items())


def judge(ans, call, accept_all=False):
    probs, lines = [], []
    if ans is None:
        return [f'{call}: no answer'], lines
    if call == 's0':
        for k in ('functions', 'columns', 'triggers', 'rows', 'ledger_4292', 'kept_pins', 'owner_internal', 'other_user_available', 'item_rows',
                  'authenticator_usage_public', 'added_columns_present', 'answer4_exists', 'answer3_authenticated'):
            lines.append(f'  {k}: {json.dumps(ans.get(k))[:300]}')
        if accept_all:
            return probs, lines
        want = {KEPT[n][1]: md5(prosrc(kept_stmt(n))) for n in KEPT}
        if ans.get('kept_pins') != want:
            probs.append(f"s0: kept bodies differ: {sorted(k for k in want if (ans.get('kept_pins') or {}).get(k) != want[k])}")
        if sorted(ans.get('ledger_4292') or []) != ['20261222100000', '20261222110000']:
            probs.append(f"s0: ledger {ans.get('ledger_4292')}")
        if not ans.get('owner_internal') or not ans.get('other_user_available'):
            probs.append('s0: an owner with an internal role and an auth user outside internal_roles are both needed')
        if (ans.get('item_rows') or 0) > 100:
            probs.append('s0: not the test database')
        if any(c in json.dumps(ans.get('columns')) for c in ('content_rev', 'caller_id')) or ans.get('added_columns_present') != []:
            probs.append(f's0: {V3} columns already exist')
        if ans.get('answer4_exists') is not False or ans.get('answer3_authenticated') is not True:
            probs.append('s0: the 4-argument answer exists, or the kept 3-argument one is not executable by authenticated')
        return probs, lines
    if ans.get('fixture_failed') and not accept_all:
        e = ans.get('fixture_error') or {}
        return [f"{call}: FIXTURE FAILED at RA: {e.get('state')} {e.get('msg')} (no other unit ran)"], lines
    if not accept_all:
        for k in ('owner_found', 'one_txn'):
            if ans.get(k) is not True:
                probs.append(f'{call}: {k} is not true')
    if call == 'c1':
        for u in UID:
            why = G.unit_verdict(u, ans.get(u), EXPECT[u], accept_all)
            lines.append(f"  {u}: {'pass' if why is None else 'FAIL ' + why}")
            if why:
                probs.append(f'c1 {u}: {why}')
        return probs, lines
    if call in MUTANTS:
        name, _, _, uids, reds = MUTANTS[call]
        if not accept_all:
            if ans.get('mutation_applied') is not True:
                probs.append(f'{call}: the mutation was not proven applied')
            for u in uids:
                if u not in reds:
                    stay = STAYS.get(call, {}).get(u)
                    why = G.unit_verdict(u, ans.get(u), stay or EXPECT[u])
                    if stay:
                        lines.append(f"  {u}: {'STILL REFUSED as required' if why is None else 'NOT as required: ' + why}")
                    if why:
                        probs.append(f"{call}: {'unit that must stay refused' if stay else 'setup unit'} {u}: {why}")
        for u in reds:
            red = forged(u, ans.get(u))
            lines.append(f"  {u}: {'RED as required (forged state observed)' if red else 'still green'}")
            if not red and not accept_all:
                probs.append(f'{call} ({name}): {u} stayed green ({json.dumps(ans.get(u))[:200]})')
        return probs, lines
    return [f'unknown call {call}'], lines


# ------------------------------------------------------------------------------------------------ selftest
def planted_c1():
    a = {'owner_found': True, 'one_txn': True, 'mutation_applied': None}
    for u in UID:
        a[u] = {'res': 'ok', 'v': G.nest(EXPECT[u][1])}
    return a


# ------------------------------------------------------------------------------------------------ QA rows (not sent yet)
QA_ROWS = f'{REL}/qa-rows-4292.sql'
QA_READ = f'{REL}/qa-read-4292.sql'
QA_TITLE = 'QA 4292: decisions preview item'
QA_LEDGER = ('20261222100000', '20261222110000', '20261222120000')


def qa_problems(rows, read):
    """qa-rows-4292.sql (committing) and qa-read-4292.sql (read only): hand-written, checked by rule, md5 not pinned yet"""
    p = []
    if rows is None or read is None:
        return [f'qa files missing: rows {rows is not None}, read {read is not None}']
    body = re.sub(r'\A(?:--[^\n]*\n)+', '', rows)
    if not body.startswith(G.TIMEOUTS) or not body[len(G.TIMEOUTS):].startswith(G.GUARD):
        p.append('qa-rows: the three SET LOCAL timeouts and the test-database guard are not first, byte for byte')
    code = G.strip_comments(rows)
    for b in G.BANNED:
        if re.search(b, code, re.I | re.M):
            p.append(f'qa-rows: banned {b}')
    for w in ('DELETE', 'UPDATE', 'TRUNCATE', 'ALTER', 'DROP', 'CREATE'):
        if re.search(rf'\b{w}\b', code, re.I):
            p.append(f'qa-rows: {w} is not allowed')
    rest = code.split(G.strip_comments(G.GUARD), 1)[-1]
    m = re.match(r'\s*DO \$qa4292pre\$(.*?)\$qa4292pre\$;', rest, re.S)
    if not m:
        p.append('qa-rows: the refusal block (DO $qa4292pre$) does not follow the guard')
    else:
        pre = m.group(1)
        for v in QA_LEDGER:
            if f"'{v}'" not in pre:
                p.append(f'qa-rows: the refusal block does not check ledger version {v}')
        if 'supabase_migrations.schema_migrations' not in pre or '<> 3' not in pre:
            p.append('qa-rows: the refusal block must require all three ledger rows')
        if 'FROM public.pm_backlog_items' not in pre or 'FROM public.pm_decisions' not in pre or pre.count('RAISE EXCEPTION') != 3:
            p.append('qa-rows: the refusal block must refuse on the ledger, an existing QA item and an existing QA decision (3 RAISEs)')
        after = rest[m.end():]
        if re.search(r'\bRAISE\b', after):
            p.append('qa-rows: a RAISE after the refusal block (the file must commit)')
    if not re.search(r"\bSELECT\b[^;]*;\s*\Z", code):
        p.append('qa-rows: the last statement is not a SELECT')
    for mm in re.finditer(r'\bINSERT\s+INTO\s+(?:public\.)?(\w+)', code, re.I):
        if mm.group(1) not in ('pm_backlog_items', 'pm_decisions'):
            p.append(f'qa-rows: writes {mm.group(1)}')
    n_items = len(re.findall(r'INSERT\s+INTO\s+public\.pm_backlog_items\b', code, re.I))
    n_dec = len(re.findall(r'INSERT\s+INTO\s+public\.pm_decisions\b', code, re.I))
    if (n_items, n_dec) != (1, 2):
        p.append(f'qa-rows: expected 1 item insert and 2 decision inserts, found {n_items} and {n_dec}')
    if code.count(QA_TITLE) < 1 or "'in_progress'" not in code:
        p.append('qa-rows: the QA item title or its in_progress status is missing')
    allowed_cols = {'item_id', 'title', 'context', 'options', 'recommended_key', 'created_by_label'}
    for mm in re.finditer(r'INSERT\s+INTO\s+public\.pm_decisions\s*\(([^)]*)\)', code, re.I):
        cols = {c.strip() for c in mm.group(1).split(',')}
        if not cols <= allowed_cols:
            p.append(f'qa-rows: a decision insert sets columns the guards own: {sorted(cols - allowed_cols)}')
    # read file
    rcode = G.strip_comments(read)
    if not re.match(r'\s*SET TRANSACTION READ ONLY;', rcode):
        p.append('qa-read: SET TRANSACTION READ ONLY is not the first statement')
    for w in ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'ALTER', 'DROP', 'CREATE', 'GRANT', 'REVOKE', 'COMMIT', 'ROLLBACK', 'RAISE', 'DO', 'set_config', 'nextval', 'email'):
        if re.search(rf'\b{w}\b', rcode, re.I):
            p.append(f'qa-read: {w} is not allowed')
    if 'auth.users' in rcode:
        p.append('qa-read: reads auth.users')
    if len(re.findall(r';', rcode)) != 2:
        p.append('qa-read: expected exactly two statements (SET TRANSACTION, one SELECT)')
    return p


# Files sent to the hosted test database (and the migration applied and kept there): pinned as sent. check fails when
# the generator's text OR the file on disk differs from its pin, so a sent file can never be regenerated differently.
SENT_MD5 = {
    MIG3: '594bab2b628650c92268f2374ab1836e',
    f'{REL}/apply-{V3}.sql': '2004ef968f37ffbf6d5c075a69797af5',
    f'{REL}/rollback-{V3}.sql': '389b3c0037c46d7544dc7d1599091206',
    f'{REL}/final-check-4292r.sql': '3fb65e37ba8a88a424fe5a51c1b38050',
    f'{REL}/harness-4292r-s0-structure.sql': '2e172379bcfe3ad4b011a668fd485bf2',
    f'{REL}/harness-4292r-c1-controls.sql': '441f6da85e86bff4eb5e021f09f82832',
    f'{REL}/harness-4292r-n1-rev-check-off.sql': '8281478fb15d7fc6ce7016150e287f8e',
    f'{REL}/harness-4292r-n2-options-bump-off.sql': '3de43d8c6780ba1314c46bb435ffd8b4',
    f'{REL}/harness-4292r-n3-caller-from-the-writer.sql': '25f59d505b43639b966456aac24660db',
    f'{REL}/harness-4292r-n4-label-honoured.sql': 'e9946008cb1a97e75b710d3a32073e50',
    f'{REL}/harness-4292r-n5-function-check-off.sql': '195ae56d5e4b4ef3edc826f84914bc7c',
    f'{REL}/harness-4292r-n6-trigger-check-off.sql': '27ce66f2c3fa42f4367327c547cc21b4',
    f'{REL}/fixture-pages-4292r-post.sql': '67bffe0c8fb4be5ed041958157b68df9',
}


# Hand-written files sent once to the hosted test database (not generator output): pinned by the bytes on disk.
HAND_SENT_MD5 = {
    QA_ROWS: '7b39e2d45df75623c218e7bcdd25be0d',
    QA_READ: 'c6e716dd3a29b0e41ce2f2b6d3a3e0cf',
}


def hand_sent_problems(disk):
    """each hand-written sent file on disk hashes to its pin"""
    p = []
    for f, h in HAND_SENT_MD5.items():
        t = disk(f)
        if t is None or md5(t) != h:
            p.append(f'{f}: the file on disk is md5 {md5(t) if t is not None else "missing"}, the sent file is {h}')
    return p


# The line-1 marker of an apply file was added for the production list; without it the file is the one that was sent.
sent_md5 = lambda f, t: md5(re.sub(r'\A([^\n]*) marker: pre4292d3\n', r'\1\n', t) if '/apply-' in f else t)


def sent_problems(out, disk=None):
    """every sent file: the generator's text and the file on disk both hash to the pin"""
    p = []
    if sorted(SENT_MD5) != sorted(out):
        p.append(f'sent pins {sorted(set(SENT_MD5) ^ set(out))} do not cover exactly the generated files')
    for f, h in SENT_MD5.items():
        if f in out and sent_md5(f, out[f]) != h:
            p.append(f'{f}: the generator now writes md5 {md5(out[f])}, the sent file is {h}')
        if disk is not None:
            t = disk(f)
            if t is None or sent_md5(f, t) != h:
                p.append(f'{f}: the file on disk is md5 {md5(t) if t is not None else "missing"}, the sent file is {h}')
    return p


def disk_text(f):
    fp = os.path.join(REPO, f)
    if not os.path.exists(fp):
        return None
    with open(fp, 'rb') as fh:
        return fh.read().decode('utf-8')


def selftest(control):
    fails = []
    out = outputs()
    fails += [f'sent pins on the real files: {x}' for x in sent_problems(out, disk_text)]
    sent_plants = {
        'generator template changed by one byte (the post fixture title)': (dict(out, **{f'{REL}/fixture-pages-4292r-post.sql': once(out[f'{REL}/fixture-pages-4292r-post.sql'], "'fx4292r page first'", "'fx4292r page First'")}), None),
        'one generated call changed by one byte (c1r)': (dict(out, **{f'{REL}/harness-4292r-c1-controls.sql': once(out[f'{REL}/harness-4292r-c1-controls.sql'], "SET LOCAL statement_timeout = '45s';", "SET LOCAL statement_timeout = '46s';")}), None),
        'the post fixture file on disk changed by one byte': (out, lambda f: (once(disk_text(f), "'fx4292r page first'", "'fx4292r page First'") if f.endswith('fixture-pages-4292r-post.sql') else disk_text(f))),
        'the migration file on disk changed by one byte': (out, lambda f: (once(disk_text(f), "SET LOCAL lock_timeout = '3s';", "SET LOCAL lock_timeout = '2s';") if f == MIG3 else disk_text(f))),
    }
    for what, (o, d) in sent_plants.items():
        print(f'MUTATION APPLIED: {what}')
        caught = bool(sent_problems(o, d))
        if control:
            caught = False
        if not caught:
            fails.append(f'sent-pin plant {what} not caught')
    fails += [f'hand-written sent pins on the real files: {x}' for x in hand_sent_problems(disk_text)]
    for what, fname in (('qa-rows', QA_ROWS), ('qa-read', QA_READ)):
        orig = disk_text(fname)
        mut = orig[:-1] + ('\n' if orig[-1] != '\n' else ' ')
        assert mut != orig
        print(f'MUTATION APPLIED: hand-written sent file {what} changed by one byte')
        caught = bool(hand_sent_problems(lambda f, fname=fname, mut=mut: mut if f == fname else disk_text(f)))
        if control:
            caught = False
        if not caught:
            fails.append(f'hand-written sent-pin plant {what} not caught')
    qr, qd = disk_text(QA_ROWS), disk_text(QA_READ)
    fails += [f'qa rule on the real files: {x}' for x in qa_problems(qr, qd)]
    if qr is not None and qd is not None:
        ref_start = qr.index('DO $qa4292pre$')
        ref_end = qr.index('$qa4292pre$;\n', ref_start + 20) + len('$qa4292pre$;\n')
        for what, (r2, d2) in {
            'the refusal block removed': (once(qr, qr[ref_start:ref_end], ''), qd),
            'an UPDATE added': (once(qr, "'in_progress') RETURNING id INTO v_item;", "'in_progress') RETURNING id INTO v_item;\n  UPDATE public.pm_backlog_items SET status = 'pending' WHERE id = v_item;"), qd),
            'a RAISE at the end': (once(qr, "ORDER BY d.decision_number;", "ORDER BY d.decision_number;\nDO $qa4292end$ BEGIN RAISE EXCEPTION 'x'; END $qa4292end$;"), qd),
            'a write to another table': (once(qr, "INSERT INTO public.pm_decisions (item_id, title, context, options, created_by_label)", "INSERT INTO public.pm_comments (item_id, title, context, options, created_by_label)"), qd),
            'a ledger version dropped from the refusal': (once(qr, "'20261222120000')) <> 3", "'20261222110000')) <> 3"), qd),
            'the read file not read only': (qr, once(qd, 'SET TRANSACTION READ ONLY;', 'SET TRANSACTION READ WRITE;')),
        }.items():
            print(f'MUTATION APPLIED: qa {what}')
            caught = bool(qa_problems(r2, d2))
            if control:
                caught = False
            if not caught:
                fails.append(f'qa plant {what} not caught')
    for f, t in out.items():
        if f.endswith('.sql') and '/harness-4292r-' in f or f.endswith('fixture-pages-4292r-post.sql'):
            _OVERRIDE[MIG3] = out[MIG3]
            try:
                fails += [f'static on the real files: {x}' for x in call_problems(os.path.basename(f), t)]
            finally:
                _OVERRIDE.pop(MIG3, None)
    fails += [f'migration rule on the real file: {x}' for x in mig3_problems(out[MIG3])]
    good = planted_c1()
    if judge(json.loads(json.dumps(good)), 'c1', control)[0]:
        fails.append('good planted c1 judged bad')
    for u in ('R2', 'R3', 'A1', 'A5', 'R10', 'R4', 'R5'):
        bad = json.loads(json.dumps(good))
        bad[u] = {'res': 'ok', 'v': {}}
        if not judge(bad, 'c1', control)[0]:
            fails.append(f'planted wrong {u} accepted')
    for k, (_, _, _, uids, reds) in MUTANTS.items():
        m = json.loads(json.dumps(good))
        m['mutation_applied'] = True
        for u in uids:
            if u not in m:
                m[u] = {'res': 'ok', 'v': G.nest(EXPECT[u][1])}
        for u, e in STAYS.get(k, {}).items():
            m[u] = {'res': 'ok', 'v': G.nest(e[1])}
            if STAYS[k][u] != EXPECT[u]:
                w = json.loads(json.dumps(m))
                w[u] = {'res': 'ok', 'v': G.nest(EXPECT[u][1])}
                if not judge(w, k, control)[0]:
                    fails.append(f'{k}: {u} refused by the wrong layer accepted')
        if not reds:
            if judge(m, k, control)[0]:
                fails.append(f'{k}: a correct stay-refused answer rejected')
            continue
        if not judge(m, k, control)[0]:
            fails.append(f'{k}: still-green mutant accepted')
        for u in reds:
            m[u] = {'res': 'ok', 'v': G.nest(FORGED[u])}
        if judge(m, k, control)[0]:
            fails.append(f'{k}: forged mutant rejected')
        for drop in ('mutation_applied', 'one_txn'):
            w = dict(m, **{drop: False})
            if not judge(w, k, control)[0]:
                fails.append(f'{k}: {drop} false accepted')
        if len([u for u in uids if u not in ('RA', 'B0')]) > 3:
            fails.append(f'{k}: more than three units after the gate')
    t3 = out[MIG3]
    plants = {
        'revision check dropped from the answer': once(t3, '  PERFORM public.pm_decision_check_rev(p_content_rev, d.content_rev);\n', ''),
        'revision check dropped from the trigger': once(t3, "    PERFORM public.pm_decision_check_rev(nullif(pg_catalog.current_setting('pm_decisions.answer_rev', true), '')::bigint, NEW.content_rev);\n", ''),
        'the 3-argument answer kept': once(t3, 'DROP FUNCTION public.pm_answer_decision(uuid, text, text);\n', ''),
        'the answer granted to service_role': once(t3, 'GRANT EXECUTE ON FUNCTION public.pm_answer_decision(uuid, text, text, bigint) TO authenticated;', 'GRANT EXECUTE ON FUNCTION public.pm_answer_decision(uuid, text, text, bigint) TO authenticated, service_role;'),
        'a replaced kept function with an extra change': once(t3, "  IF auth.uid() IS NOT NULL AND auth.role() = 'authenticated' AND NOT public.pm_decision_caller_is_owner() THEN", "  IF auth.uid() IS NOT NULL AND NOT public.pm_decision_caller_is_owner() THEN"),
        'a kept function replaced that is not listed': t3 + "\nCREATE OR REPLACE FUNCTION public.pm_reopen_decision(p_decision_id uuid) RETURNS jsonb LANGUAGE sql SET search_path = '' AS $fn$ SELECT NULL::jsonb $fn$;\n",
        'a new trigger not ALWAYS': once(t3, 'ALTER TABLE public.pm_decisions ENABLE ALWAYS TRIGGER pm_decisions_rev;\n', ''),
        'lock_timeout not first': once(t3, "SET LOCAL lock_timeout = '3s';\n\n", '') .replace('-- ---------------------------------------------------------------------------- columns\n', "SET LOCAL lock_timeout = '3s';\n-- ---------------------------------------------------------------------------- columns\n", 1),
        'a new function without its REVOKE': once(t3, "REVOKE ALL ON FUNCTION public.pm_decision_caller() FROM PUBLIC, anon, authenticated, service_role;\n", ''),
        'caller read from current_user': once(t3, "  SELECT CASE WHEN public.pm_decision_portal_session() THEN auth.uid() END;", "  SELECT CASE WHEN current_user = 'authenticator' THEN auth.uid() END;"),
        'q6: the setting fed from the current revision': once(t3, "  PERFORM pg_catalog.set_config('pm_decisions.answer_rev', p_content_rev::text, true);", "  PERFORM pg_catalog.set_config('pm_decisions.answer_rev', d.content_rev::text, true);"),
        'q4: caller from the claims without the portal test': once(t3, "  SELECT CASE WHEN public.pm_decision_portal_session() THEN auth.uid() END;", "  SELECT auth.uid();"),
        'the setting never cleared': once(t3, "  PERFORM pg_catalog.set_config('pm_decisions.answer_rev', '', true);\n", ''),
        'NEW column of another table in the events trigger': once(t3, "  IF NEW.caller_id IS NOT NULL AND NEW.actor_kind IS DISTINCT FROM 'owner' THEN", "  IF NEW.caller_id IS NOT NULL AND NEW.author_kind IS DISTINCT FROM 'owner' THEN"),
    }
    for what, text in plants.items():
        print(f'MUTATION APPLIED: {what}')
        caught = bool(mig3_problems(text))
        if control:
            caught = False
        if not caught:
            fails.append(f'migration plant {what} not caught')
    c1 = out[f'{REL}/harness-4292r-c1-controls.sql']
    _OVERRIDE[MIG3] = t3
    try:
        cplants = {
            'COMMIT': once(c1, '$main$;\n', '$main$;\nCOMMIT;\n'),
            'a write to another table': once(c1, "  INSERT INTO public.pm_backlog_items (title, status) VALUES ('fx4292r item c'", "  INSERT INTO public.organizations (title, status) VALUES ('fx4292r item c'"),
            'an internal_roles delete': once(c1, "  RAISE EXCEPTION 'D4292R-ANSWER %', r::text;", "  DELETE FROM public.internal_roles WHERE user_id = v_other;\n  RAISE EXCEPTION 'D4292R-ANSWER %', r::text;"),
            'migration text edited': c1.replace("ADD COLUMN content_rev bigint NOT NULL DEFAULT 1", "ADD COLUMN content_rev bigint NOT NULL DEFAULT 2", 1),
        }
        fx = out[f'{REL}/fixture-pages-4292r-post.sql']
        for what, text in {'post fixture without the ledger refusal': once(fx, POST_REFUSAL, ''),
                           'post fixture applying the migration': once(fx, POST_REFUSAL, POST_REFUSAL + t3 + '\n'),
                           'post fixture with a second raise': once(fx, "  RESET ROLE;\n\n  -- a signed-in internal user", "  RAISE EXCEPTION 'D4292-FIXTURE early';\n  RESET ROLE;\n\n  -- a signed-in internal user")}.items():
            print(f'MUTATION APPLIED: {what}')
            caught = bool(call_problems('fixture-pages-4292r-post.sql', text))
            if control:
                caught = False
            if not caught:
                fails.append(f'fixture plant {what} not caught')
        for what, text in cplants.items():
            print(f'MUTATION APPLIED: call {what}')
            caught = bool(call_problems('harness-4292r-c1-controls', text))
            if control:
                caught = False
            if not caught:
                fails.append(f'call plant {what} not caught')
    finally:
        _OVERRIDE.pop(MIG3, None)
    return fails


def once(hay, old, new):
    c = hay.count(old)
    if c != 1:
        raise AssertionError(f'plant did not match ({c}): {old[:60]}')
    return hay.replace(old, new)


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
        out = outputs()
        probs = []
        for p, t in out.items():
            fp = os.path.join(REPO, p)
            if not os.path.exists(fp) or open(fp, encoding='utf-8').read() != t:
                probs.append(f'{p} differs from the generator')
        probs += mig3_problems()
        probs += sent_problems(out, disk_text)
        probs += qa_problems(disk_text(QA_ROWS), disk_text(QA_READ))
        probs += hand_sent_problems(disk_text)
        for p, t in out.items():
            if '/harness-4292r-' in p or p.endswith('fixture-pages-4292r-post.sql'):
                probs += call_problems(os.path.basename(p), t)
        for x in probs:
            print('PROBLEM', x)
        print('check OK' if not probs else f'check: {len(probs)} problem(s)')
        return 1 if probs else 0
    if cmd == 'diff':
        import difflib
        for n in REPLACED:
            print(f'== {n}')
            sys.stdout.writelines(difflib.unified_diff(kept_stmt(n).splitlines(True), replaced_stmt(n).splitlines(True), 'kept', '120000', n=0))
        print('== pm_answer_decision (3 arguments, dropped) -> (4 arguments, created)')
        sys.stdout.writelines(difflib.unified_diff(kept_stmt('pm_answer_decision').splitlines(True), answer_stmt().splitlines(True), 'kept', '120000', n=0))
        return 0
    if cmd == 'footprint':
        print('s0r: reads only (catalog, counts).')
        print(f'c1r, n1-n4: {V3} inline (ALTER TABLE ADD COLUMN on pm_decisions, pm_decision_comments, pm_decision_events: ACCESS')
        print('  EXCLUSIVE on the three for the call; CREATE OR REPLACE of five kept functions; DROP + CREATE of the answer; new')
        print('  functions and triggers), then 3 fixture items, decisions, comments, events, holds, pm_events rows, and (c1 A1-A3,')
        print('  n4 A1) one internal_roles row. Locks also: SHARE ROW EXCLUSIVE on pm_decisions etc. by CREATE TRIGGER; ROW')
        print('  EXCLUSIVE on the tables the fixture writes. All undone by the RAISE except pm_backlog_items.item_number,')
        print('  the decisions identity and pm_decision_thread_seq advances (the last two are kept objects now).')
        print(f'  c1: {" ".join(UID)}')
        for k, (name, _, _, uids, reds) in MUTANTS.items():
            print(f'  {k} {name}: {" ".join(uids)}  (red: {" ".join(reds)})')
        for p, t in outputs().items():
            print(f'  {os.path.basename(p)}  md5 {md5(t)}  {len(t)} bytes')
        return 0
    if cmd == 'judge':
        raw = open(argv[2], encoding='utf-8').read()
        call = argv[3]
        probs, lines = judge(G.parse_answer(raw, MARK), call)
        print('\n'.join(lines))
        for x in probs:
            print('PROBLEM', x)
        print(f'{call}: OK' if not probs else f'{call}: NOT OK ({len(probs)})')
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
