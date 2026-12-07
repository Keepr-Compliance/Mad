#!/usr/bin/env python3
"""BACKLOG-4273 F2: a todo an AI app adds to a deal's My items list is stored required.

Writes, from supabase/migrations/20261118110000_backlog_4263_todo_server_core.sql alone:

  supabase/migrations/20261207100000_backlog_4273_ai_todo_required.sql   the migration
  apply-20261207100000.sql      the migration text unchanged, then its ledger row (one call)
  rollback-20261207100000.sql   puts the 20261118110000 statement back byte for byte, removes the ledger row
  harness-req-*.sql             the staged controls (each ends in RAISE: nothing persists)
  README.md

`python3 gen.py`            writes the files
`python3 gen.py check`      regenerates in memory and fails if any written file differs
`python3 gen.py bodies`     prints the old and new body md5 and the one-line diff

The function statement is copied from 20261118110000 as written (what PostgreSQL stores in pg_proc.prosrc is the text
between the $f$ quotes). One line is added, in the branch where an add by any actor other than the desktop picks the
deal's My items list. Every other byte is the 20261118110000 statement.
"""
import difflib
import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4273-req'
V = '20261207100000'
NAME = 'backlog_4273_ai_todo_required'
SRC = 'supabase/migrations/20261118110000_backlog_4263_todo_server_core.sql'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
HELPERS = 'supabase/tests/backlog-4263-sync2-t/lib/helpers.sql'
REGP = 'public._cloud_todo_apply_op(uuid,jsonb,text,uuid,jsonb,timestamp with time zone)'
OLD_MD5 = '5b0df6658b9681c281bc64fd8fbc7846'
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
lit = lambda s: s.replace("'", "''")


def once(hay, needle, what):
    n = hay.count(needle)
    assert n == 1, (what, n)
    return hay.index(needle)


# ------------------------------------------------------------------------------------------------ the statement
src = rd(SRC)
_start = once(src, 'CREATE OR REPLACE FUNCTION public._cloud_todo_apply_op(', 'old statement start')
_end = src.index('END $f$;', _start) + len('END $f$;')
OLD_STMT = src[_start:_end]
REVOKE = ('REVOKE ALL ON FUNCTION public._cloud_todo_apply_op(uuid, jsonb, text, uuid, jsonb, timestamptz) '
          'FROM PUBLIC, anon, authenticated, service_role;')
assert src[_end:_end + 1 + len(REVOKE)] == '\n' + REVOKE, 'the REVOKE no longer follows the statement'


def body(stmt):
    a = once(stmt, 'AS $f$', 'body open') + len('AS $f$')
    return stmt[a:stmt.rindex('$f$')]


assert md5(body(OLD_STMT)) == OLD_MD5, ('the 20261118110000 body moved', md5(body(OLD_STMT)))

ANCHOR = "      END IF;\n    END IF;\n    v_lid := CASE WHEN v_desk THEN op ->> 'local_id' END;\n"
LINE = "      IF v_ai THEN v_req := true; END IF;                                                    /*REQ:ai_my_items*/\n"
once(OLD_STMT, ANCHOR, 'fix anchor')
NEW_STMT = OLD_STMT.replace(ANCHOR, "      END IF;\n" + LINE + "    END IF;\n    v_lid := CASE WHEN v_desk THEN op ->> 'local_id' END;\n")
NEW_MD5 = md5(body(NEW_STMT))
_diff = [l for l in difflib.unified_diff(OLD_STMT.splitlines(True), NEW_STMT.splitlines(True), n=0)
         if l[:1] in '+-' and not l.startswith(('+++', '---'))]
assert _diff == ['+' + LINE], _diff

# mutants (each is created directly in its stage, after the migration text; the migration's post-check would refuse it)
M2_ANCHOR = "    -- the checklist: the desktop names it; every other actor adds to the deal's My items list\n"
once(OLD_STMT, M2_ANCHOR, 'M2 anchor')
MUTANTS = {
    # M1: the fix absent (the function as 20261118110000 wrote it): what a fix made only in the tool layer leaves here
    'm1': ('the added line deleted (the 20261118110000 body)', OLD_STMT, OLD_MD5),
    # M2: required for every actor that adds an item, set before the desktop's branch, instead of the fix
    'm2': ('v_req := true for every actor, before IF v_desk (no IF v_ai line)',
           OLD_STMT.replace(M2_ANCHOR, "    v_req := true;                                                                              /*M2*/\n" + M2_ANCHOR), None),
    # M3: the predicate widened from the AI app to every actor that is not the desktop
    'm3': ('IF v_ai -> IF NOT v_desk', NEW_STMT.replace('      IF v_ai THEN v_req := true; END IF;', '      IF NOT v_desk THEN v_req := true; END IF;'), None),
}
for _k, (_d, _s, _m) in MUTANTS.items():
    assert _s != NEW_STMT, _k
    MUTANTS[_k] = (_d, _s, md5(body(_s)))
assert MUTANTS['m1'][2] == OLD_MD5 and MUTANTS['m2'][2] not in (OLD_MD5, NEW_MD5) and MUTANTS['m3'][2] not in (OLD_MD5, NEW_MD5)

# ------------------------------------------------------------------------------------------------ catalogue checks
READ = (f"SELECT md5(x.prosrc) AS body, x.prosecdef, jsonb_build_object('proconfig', to_jsonb(x.proconfig), "
        f"'proowner', x.proowner::regrole::text, 'proacl', to_jsonb(x.proacl::text[])) AS meta\n"
        f"    INTO p FROM pg_catalog.pg_proc x WHERE x.oid = to_regprocedure('{REGP}');")
NO_EXEC = ' AND '.join(f"NOT has_function_privilege('{r}', to_regprocedure('{REGP}'), 'EXECUTE')"
                       for r in ('public', 'anon', 'authenticated', 'service_role'))
PRE_KEY = 'keepr.m' + V + '_pre'


def pre_check(tag, want_md5, label):
    return f"""DO ${tag}$
DECLARE p record;
BEGIN
  {READ}
  IF NOT FOUND OR p.body IS DISTINCT FROM '{want_md5}' OR p.prosecdef IS NOT FALSE THEN
    RAISE EXCEPTION '{label + " " if label else ""}PRE-CHECK {V} FAILED, nothing changed: body %, security definer %', p.body, p.prosecdef;
  END IF;
  PERFORM set_config('{PRE_KEY}', p.meta::text, true);
END
${tag}$;
"""


def post_check(tag, want_md5, label, extra=''):
    return f"""DO ${tag}$
DECLARE p record; pre jsonb := nullif(current_setting('{PRE_KEY}', true), '')::jsonb; bad text[];
BEGIN
  {READ}
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
    ('pre_read', pre IS NOT NULL AND pre ? 'proconfig' AND pre ? 'proowner' AND pre ? 'proacl'),
    ('body', p.body = '{want_md5}'),
    ('not_security_definer', p.prosecdef IS FALSE),
    ('proconfig', p.meta -> 'proconfig' IS NOT DISTINCT FROM pre -> 'proconfig'),
    ('proowner', p.meta -> 'proowner' IS NOT DISTINCT FROM pre -> 'proowner'),
    ('proacl', p.meta -> 'proacl' IS NOT DISTINCT FROM pre -> 'proacl'),
    ('no_execute', {NO_EXEC}){extra}) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION '{label}POST-CHECK {V} FAILED: % (now %, before %)', bad, p.meta, pre;
  END IF;
END
${tag}$;
"""


# ------------------------------------------------------------------------------------------------ the migration
MIGRATION = f"""-- Migration {V}: a todo an AI app adds to a deal's My items list is stored required (BACKLOG-4273)
-- Generated by {REL}/gen.py; do not hand-edit.
--
-- Replaces public._cloud_todo_apply_op(uuid, jsonb, text, uuid, jsonb, timestamptz), last written by 20261118110000.
-- One statement is added, in the branch where an add by any actor other than the desktop picks the deal's My items
-- list:   IF v_ai THEN v_req := true; END IF;
-- Every other byte is the 20261118110000 statement: same signature, LANGUAGE plpgsql VOLATILE, SET search_path = '',
-- not SECURITY DEFINER. The REVOKE names the same four roles; there is no GRANT. A desktop add keeps the value it sends
-- (default false); edits, removals and restores do not touch the value. Rows already stored are not changed.
-- Pre-check: the body is the 20261118110000 one (md5 {OLD_MD5}) and the function is not SECURITY DEFINER;
--   its proconfig, proowner and proacl are read and kept in a transaction-local setting for the post-check.
-- Post-check: the body md5 is {NEW_MD5}; not SECURITY DEFINER; proconfig, proowner and proacl equal what the
--   pre-check read; no EXECUTE for PUBLIC, anon, authenticated or service_role.
-- Locks until commit: the pg_proc row of the function. lock_timeout 3s first.
SET LOCAL lock_timeout = '3s';
{pre_check('pre4273r', OLD_MD5, '')}
{NEW_STMT}
{REVOKE}

{post_check('post4273r', NEW_MD5, '')}"""

APPLY = f"""-- apply-{V}.sql (generated by {REL}/gen.py; do not hand-edit)
-- Migration: {MIG}  file md5 {md5(MIGRATION)}
-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.
-- Re-run: the pre-check refuses (the body is no longer the 20261118110000 one) and the whole call rolls back.

{MIGRATION}
INSERT INTO supabase_migrations.schema_migrations (version, name, statements)
VALUES ('{V}', '{NAME}', ARRAY[]::text[]);
"""

LEDGER_GONE = ",\n    ('ledger', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations WHERE version = '" + V + "'))"
ROLLBACK = f"""-- rollback-{V}.sql (generated by {REL}/gen.py; do not hand-edit)
-- Undoes {MIG}: puts back the public._cloud_todo_apply_op statement of 20261118110000 byte for byte (its REVOKE too)
-- and removes the ledger row. Items stored required while {V} was live stay required (data is not rolled back).
-- Pre-check: the body is the one {V} wrote (md5 {NEW_MD5}) and the function is not SECURITY DEFINER; else nothing
-- changes. Post-check: the body md5 is {OLD_MD5}; proconfig, proowner, proacl as before; no EXECUTE for the four
-- roles; no ledger row.
-- Locks until commit: the pg_proc row of the function; one ledger row. lock_timeout 3s first.
SET LOCAL lock_timeout = '3s';
{pre_check('pre4273rr', NEW_MD5, 'ROLLBACK')}
{OLD_STMT}
{REVOKE}

DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';

{post_check('post4273rr', OLD_MD5, 'ROLLBACK ', LEDGER_GONE)}"""

# ------------------------------------------------------------------------------------------------ stages
HEAD = f"""-- (generated by {REL}/gen.py; do not hand-edit). One call. Ends in RAISE: the transaction rolls back, nothing persists.
-- A call that answers HTTP 200 COMMITTED: stop and report.
SET LOCAL statement_timeout = '90s';
"""

BASELINE = f"""DO $base$
DECLARE v jsonb;
BEGIN
  SELECT jsonb_build_object(
    'apply_op', (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('{REGP}')),
    'apply_op_meta', (SELECT jsonb_build_object('prosecdef', x.prosecdef, 'proconfig', to_jsonb(x.proconfig), 'proowner', x.proowner::regrole::text,
                                                'proacl', to_jsonb(x.proacl::text[]))
                        FROM pg_catalog.pg_proc x WHERE x.oid = to_regprocedure('{REGP}')),
    'pull', (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('public.cloud_todo_pull(uuid,uuid,bigint,integer,bigint)')),
    'item_json', (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('public._cloud_todo_item_json(public.cloud_deal_checklist_items)')),
    'apply', (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('public._cloud_todo_apply(uuid,jsonb,jsonb)')),
    'mcp_todo_call', (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('public._mcp_todo_call(text,bytea,text,text,jsonb)')),
    'mcp_add_todo', (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('public.mcp_add_todo(text,bytea,text,text,text,text,text,text)')),
    'push', (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('public.cloud_todo_push(uuid,uuid,text,jsonb)')),
    'ledger', (SELECT jsonb_agg(version ORDER BY version) FROM supabase_migrations.schema_migrations WHERE version >= '20261118110000'),
    'switches', jsonb_build_object(
       'writes_enabled', (SELECT to_jsonb(writes_enabled) FROM public.mcp_write_settings WHERE id),
       'one_computer', (SELECT to_jsonb(one_computer) FROM public.cloud_release_switches WHERE id),
       'mcp_enabled', (SELECT to_jsonb(enabled) FROM public.mcp_settings WHERE id),
       'portal_secret_prev_is_null', (SELECT to_jsonb(portal_secret_prev_sha256 IS NULL) FROM public.mcp_settings WHERE id)),
    'fixture_rows', jsonb_build_object(
       'users', (SELECT count(*) FROM auth.users WHERE email LIKE 'fx4273%@example.test'),
       'items', (SELECT count(*) FROM public.cloud_deal_checklist_items),
       'history', (SELECT count(*) FROM public.cloud_todo_history),
       'ops', (SELECT count(*) FROM public.cloud_todo_ops),
       'connections', (SELECT count(*) FROM public.mcp_connections),
       'call_log', (SELECT count(*) FROM public.mcp_call_log)),
    'message_tables', (SELECT jsonb_agg(c ORDER BY c) FROM unnest(ARRAY['cloud_messages', 'cloud_message_links', 'cloud_message_files']) c
                        WHERE to_regclass('public.' || c) IS NOT NULL)
  ) INTO v;
  RAISE EXCEPTION 'R0-ANSWER %', v::text;
END
$base$;
"""

REDIR_C = 'https://claude.ai/api/mcp/auth_callback'
REDIR_G = 'https://chatgpt.com/connector_platform_oauth_redirect'


def connect(k, redir):
    """one connection of user A through the real OAuth path: begin (anon), view and approve (A), exchange (anon)"""
    begin = (f"SELECT public.mcp_authorize_begin(current_setting('fx.secret'), current_setting('fx.client'), '{redir}', "
             f"current_setting('fx.chal'), 'S256', current_setting('fx.res'), 'mcp:todos', NULL, decode(current_setting('fx.bind'), 'hex'), "
             "decode(current_setting('fx.ip'), 'hex'))")
    exch = (f"SELECT public.mcp_exchange_code(current_setting('fx.secret'), decode(current_setting('fx.code_{k}'), 'hex'), current_setting('fx.verifier'), "
            f"current_setting('fx.client'), '{redir}', current_setting('fx.res'), decode(current_setting('fx.at_{k}'), 'hex'), "
            f"decode(current_setting('fx.rt_{k}'), 'hex'))")
    return f"""  PERFORM set_config('fx.code_{k}', encode(sha256(convert_to('fx4273q-code-{k}-' || pg_temp.s('RUN'), 'UTF8')), 'hex'), true);
  PERFORM set_config('fx.at_{k}', encode(pg_temp.dg('{k}'), 'hex'), true);
  PERFORM set_config('fx.rt_{k}', encode(sha256(convert_to('fx4273q-rt-{k}-' || pg_temp.s('RUN'), 'UTF8')), 'hex'), true);
  r := pg_temp.j(pg_temp.call_as(NULL, '{lit(begin)}', 'anon'));
  PERFORM pg_temp.fx_check('begin {k}', r ->> 'ok' = 'true', r);
  w := pg_temp.as_user('A', 'mcp_authorize_view', '%L, %L::bytea', r ->> 'request_id', '\\x' || current_setting('fx.bind'));
  PERFORM pg_temp.fx_check('view {k}', w ->> 'ok' = 'true', w);
  w := pg_temp.as_user('A', 'mcp_authorize_approve', '%L, %L::bytea, %L, %L::bytea', r ->> 'request_id', '\\x' || current_setting('fx.bind'),
                       w ->> 'nonce', '\\x' || current_setting('fx.code_{k}'));
  PERFORM pg_temp.fx_check('approve {k}', w ->> 'ok' = 'true', w);
  r := pg_temp.j(pg_temp.call_as(NULL, '{lit(exch)}', 'anon'));
  PERFORM pg_temp.fx_check('exchange {k}', r ->> 'ok' = 'true', r);
  PERFORM pg_temp.put('{k}', (SELECT c.id FROM public.mcp_connections c WHERE c.user_id = pg_temp.f('A') AND c.redirect_uri = '{redir}' AND c.status = 'active'));
  PERFORM pg_temp.fx_check('connection {k} active', pg_temp.f('{k}') IS NOT NULL, NULL);
"""


ASSIGN = "SELECT public.assign_member_addon(current_setting('fx.O')::uuid, current_setting('fx.u')::uuid, 'cloud_autosave', true, NULL::timestamptz)"
REGISTER = ("SELECT public.mcp_register_client(current_setting('fx.secret'), current_setting('fx.client'), 'Fixture app', "
            f"ARRAY['{REDIR_C}', '{REDIR_G}'], decode(current_setting('fx.ip'), 'hex'))")


def op_cl(lid, tid, name):
    return (f"jsonb_build_object('op_id', gen_random_uuid(), 'kind', 'create_checklist', 'deal_id', pg_temp.s('dD'), "
            f"'local_id', 'fx4273q-{lid}', 'template_id', '{tid}', 'template_name', '{name}')")


def op_it(lid, cll, title, req):
    """a desktop create as wire.ts sends it; req: 'true' | 'false' | None (key omitted)"""
    r = '' if req is None else f", 'is_required', {req}"
    return (f"jsonb_build_object('op_id', gen_random_uuid(), 'kind', 'create_item', 'deal_id', pg_temp.s('dD'), "
            f"'checklist_local_id', 'fx4273q-{cll}', 'local_id', 'fx4273q-{lid}', 'title', '{title}'{r})")


FIXTURE = f"""CREATE FUNCTION pg_temp.fx_check(what text, ok boolean, detail jsonb) RETURNS void LANGUAGE plpgsql AS $h$
BEGIN
  IF ok IS NOT TRUE THEN RAISE EXCEPTION 'FIXTURE % failed: %', what, left(coalesce(detail::text, '-'), 400); END IF;
END $h$;
-- a desktop push from IA (cloud_todo_push as the user)
CREATE FUNCTION pg_temp.push(ops jsonb) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.as_user('A', 'cloud_todo_push', '%L::uuid, %L::uuid, %L, %L::jsonb', pg_temp.s('A'), pg_temp.s('IA'), NULL, ops::text)
$h$;
-- the stored row of item x (VOLATILE: sees the writes of the statement before)
CREATE FUNCTION pg_temp.row_of(x uuid) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT jsonb_build_object('is_required', t.is_required, 'is_checked', t.is_checked, 'removed', t.removed_at IS NOT NULL, 'title', t.title,
                            'my_items', c.template_id = 'keepr:my-items', 'created_by_kind', t.created_by_kind, 'change_seq', t.change_seq)
    FROM public.cloud_deal_checklist_items t JOIN public.cloud_deal_checklists c ON c.id = t.cloud_checklist_id WHERE t.id = x
$h$;
CREATE FUNCTION pg_temp.head() RETURNS bigint LANGUAGE sql VOLATILE AS $h$
  SELECT h.last_seq FROM public.cloud_todo_feed_head h WHERE h.owner_user_id = pg_temp.f('A')
$h$;
CREATE FUNCTION pg_temp.add(k text, title text, req text) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.j(pg_temp.tool('mcp_add_todo', k, format('%L, %L, %L, %L, %L', pg_temp.s('dD'), title, NULL, NULL, req)))
$h$;
CREATE FUNCTION pg_temp.upd(k text, item text, changes jsonb) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.j(pg_temp.tool('mcp_update_todo', k, format('%L, %L::jsonb, %L', item, changes::text, NULL)))
$h$;
CREATE FUNCTION pg_temp.rem(k text, item text) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.j(pg_temp.tool('mcp_remove_todo', k, format('%L, %L', item, NULL)))
$h$;
CREATE FUNCTION pg_temp.rst(k text, item text) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.j(pg_temp.tool('mcp_restore_todo', k, format('%L, %L', item, NULL)))
$h$;
CREATE FUNCTION pg_temp.list_deals(k text) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.j(pg_temp.tool('mcp_list_deals', k, format('%L, %L, %L::integer, %L', NULL, NULL, 50, NULL)))
$h$;
CREATE FUNCTION pg_temp.checklists(k text) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.j(pg_temp.tool('mcp_get_deal_checklists', k, format('%L, %L::boolean, %L', pg_temp.s('dD'), false, NULL)))
$h$;
DO $fx$
DECLARE r jsonb; w jsonb;
BEGIN
  PERFORM pg_temp.put('RUN', gen_random_uuid());
  PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY['A', 'O', 'IA']) x;
  -- DIRECT (as the kit's BASE): user, organization, membership, plan (GoTrue and the billing flows write them)
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  VALUES (pg_temp.f('A'), 'fx4273q-' || left(pg_temp.s('RUN'), 8) || '-a@example.test', 'authenticated', 'authenticated',
          '00000000-0000-0000-0000-000000000000', '{{"provider":"email"}}', '{{}}', now(), now());
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  VALUES (pg_temp.f('A'), 'fx4273q-' || left(pg_temp.s('RUN'), 8) || '-a@example.test', 'email', pg_temp.s('A'), 'Fixture 4273 A') ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug) VALUES (pg_temp.f('O'), 'Fixture 4273 req', 'fx4273q-' || left(pg_temp.s('RUN'), 12));
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status)
  VALUES (gen_random_uuid(), pg_temp.f('O'), pg_temp.f('A'), 'agent', 'active');
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (pg_temp.f('O'), (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1), '{{"cloud_autosave_assignable":{{"enabled":true}}}}');
  SET LOCAL session_replication_role = origin;
  -- DIRECT: the release switch, the MCP settings (the portal secret for this call only) and the write switch
  UPDATE public.cloud_release_switches SET one_computer = false WHERE id;
  UPDATE public.mcp_settings SET portal_secret_prev_sha256 = sha256(convert_to(pg_temp.secret(), 'UTF8')), enabled = true WHERE id;
  UPDATE public.mcp_write_settings SET writes_enabled = true WHERE id;
  PERFORM set_config('fx.secret', pg_temp.secret(), true);
  PERFORM set_config('fx.client', pg_temp.client(), true);
  PERFORM set_config('fx.res', pg_temp.res(), true);
  PERFORM set_config('fx.verifier', 'fx4273q-verifier-' || replace(pg_temp.s('RUN'), '-', ''), true);
  PERFORM set_config('fx.chal', public._mcp_b64url(sha256(convert_to(current_setting('fx.verifier'), 'UTF8'))), true);
  PERFORM set_config('fx.bind', encode(sha256(convert_to('fx4273q-bind-' || pg_temp.s('RUN'), 'UTF8')), 'hex'), true);
  PERFORM set_config('fx.ip', encode(sha256(convert_to('fx4273q-client-ip', 'UTF8')), 'hex'), true);
  -- entitlement (assign_member_addon as service_role) and Keepr Cloud on (set_my_cloud_autosave as the user)
  PERFORM set_config('fx.O', pg_temp.s('O'), true);
  PERFORM set_config('fx.u', pg_temp.s('A'), true);
  r := pg_temp.j(pg_temp.call_as(NULL, '{lit(ASSIGN)}', 'service_role'));
  PERFORM pg_temp.fx_check('assign', r ->> 'state' = 'assigned', r);
  r := pg_temp.as_user('A', 'set_my_cloud_autosave', '%L::uuid, %L::boolean, %L::integer, %L::uuid', pg_temp.s('A'), 'true',
                       (SELECT public._cloud_autosave_current_notice_version())::text, NULL);
  PERFORM pg_temp.fx_check('enable', r ->> 'success' = 'true', r);
  -- the deal (cloud_upsert_deal), the desktop's My items list with one item and a brokerage list with one item, as
  -- the desktop pushes them (wire.ts: is_required true on both)
  PERFORM pg_temp.deal('A', 'IA', 'dD', 'active');
  r := pg_temp.push(jsonb_build_array({op_cl('LM', 'keepr:my-items', 'My items')}, {op_cl('LT', 'fx4273q-tpl', 'Brokerage list')},
         {op_it('iM1', 'LM', 'Call the lender', 'true')}, {op_it('iT1', 'LT', 'Signed disclosure', 'true')}));
  PERFORM pg_temp.fx_check('push', r ->> 'ok' = 'true' AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(r -> 'results') e WHERE e ->> 'status' <> 'added'), r);
  PERFORM pg_temp.put(x, (SELECT t.id FROM public.cloud_deal_checklist_items t WHERE t.owner_user_id = pg_temp.f('A') AND t.local_item_id = 'fx4273q-' || x))
     FROM unnest(ARRAY['iM1', 'iT1']) x;
  -- the OAuth client and two connections through the real path: KC (claude.ai) and KG (chatgpt), both mcp:todos
  r := pg_temp.j(pg_temp.call_as(NULL, '{lit(REGISTER)}', 'anon'));
  PERFORM pg_temp.fx_check('register client', r ->> 'ok' = 'true', r);
{connect('KC', REDIR_C)}{connect('KG', REDIR_G)}  PERFORM pg_temp.fx_check('fixture rows',
    (SELECT scope = 'mcp:todos' AND provider = 'anthropic' FROM public.mcp_connections WHERE id = pg_temp.f('KC'))
    AND (SELECT scope = 'mcp:todos' AND provider = 'openai' FROM public.mcp_connections WHERE id = pg_temp.f('KG'))
    AND pg_temp.f('iM1') IS NOT NULL AND pg_temp.f('iT1') IS NOT NULL
    AND (SELECT is_required FROM public.cloud_deal_checklist_items WHERE id = pg_temp.f('iM1'))
    AND (SELECT is_required FROM public.cloud_deal_checklist_items WHERE id = pg_temp.f('iT1')), NULL);
END
$fx$;
"""

APPLY_FN = lambda stmt: f"{stmt}\n{REVOKE}\n"


def mutant_block(k):
    d, stmt, m = MUTANTS[k]
    return (f"-- MUTANT {k.upper()}: {d}. Created directly after the migration text (its post-check would refuse it).\n"
            + APPLY_FN(stmt)
            + f"""DO $mut$
BEGIN
  IF (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('{REGP}')) IS DISTINCT FROM '{m}' THEN
    RAISE EXCEPTION 'MUTANT {k.upper()} NOT APPLIED';
  END IF;
END
$mut$;
""")


PROBE = HEAD + rd(HELPERS) + FIXTURE + """DO $probe$
DECLARE a jsonb; l jsonb; c jsonb;
BEGIN
  a := pg_temp.add('KC', 'Probe add', NULL);
  l := pg_temp.list_deals('KC');
  c := pg_temp.checklists('KC');
  RAISE EXCEPTION 'PROBE-ANSWER %', jsonb_build_object('add', a, 'list_deals', l, 'checklists', c,
    'row', pg_temp.row_of(nullif(a -> 'result' -> 'item' ->> 'item_id', '')::uuid))::text;
END
$probe$;
"""


# the units. Each runs in its own subtransaction and is undone (RAISE 'undo-unit'); its verdict is kept in a variable.
def unit(name, decl, stmts, cond, detail):
    return f"""  BEGIN
    DECLARE {decl}
    BEGIN
{stmts}      res := res || jsonb_build_object('{name}', pg_temp.pass({cond}, left(({detail})::text, 900)));
      RAISE EXCEPTION 'undo-unit';
    END;
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-unit' THEN res := res || jsonb_build_object('{name}', 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300)); END IF;
  END;
"""


ADDED = "(a -> 'result' -> 'item' ->> 'item_id')::uuid"
OPEN_REQ = ("(SELECT (d ->> 'todos_open_required')::int FROM jsonb_array_elements(pg_temp.list_deals('KC') -> 'result' -> 'deals') d"
            " WHERE d ->> 'deal_id' = pg_temp.s('dD'))")
CL_REQ = "(pg_temp.checklists('KC') -> 'result' ->> 'items_open_required')::int"
UNITS = [
    # R1: the AI app's add through the real tool: stored required; the answer says required
    unit('R1_ai_add_required', 'a jsonb;',
         "      a := pg_temp.add('KC', 'Order the appraisal', NULL);\n",
         f"a ->> 'ok' = 'true' AND a -> 'result' -> 'item' ->> 'required' = 'true' AND (pg_temp.row_of({ADDED}) ->> 'is_required')::boolean"
         f" AND (pg_temp.row_of({ADDED}) ->> 'my_items')::boolean AND pg_temp.row_of({ADDED}) ->> 'created_by_kind' = 'ai_app'",
         f"jsonb_build_object('a', a, 'row', pg_temp.row_of({ADDED}))"),
    # R2: both counters the AI app reads move +1 with the add and -1 when it is marked done
    unit('R2_open_required_counters', 'a jsonb; l0 int; c0 int; l1 int; c1 int; u jsonb; l2 int; c2 int;',
         f"      l0 := {OPEN_REQ}; c0 := {CL_REQ};\n"
         "      a := pg_temp.add('KC', 'Book the movers', NULL);\n"
         f"      l1 := {OPEN_REQ}; c1 := {CL_REQ};\n"
         "      u := pg_temp.upd('KC', a -> 'result' -> 'item' ->> 'item_id', '{\"done\": true}');\n"
         f"      l2 := {OPEN_REQ}; c2 := {CL_REQ};\n",
         "l0 = 2 AND c0 = 2 AND l1 = 3 AND c1 = 3 AND u ->> 'ok' = 'true' AND l2 = 2 AND c2 = 2",
         "jsonb_build_object('l', jsonb_build_array(l0, l1, l2), 'c', jsonb_build_array(c0, c1, c2), 'a', a, 'u', u)"),
    # R3 (pin): the same request_id replayed returns the stored result: the same item, required, one row, one history row
    unit('R3_replay_same_request', 'a jsonb; b jsonb; n int; h int;',
         "      a := pg_temp.add('KC', 'Replayed add', 'fx4273q-req-1');\n"
         "      b := pg_temp.add('KC', 'Replayed add', 'fx4273q-req-1');\n"
         "      n := (SELECT count(*) FROM public.cloud_deal_checklist_items t WHERE t.owner_user_id = pg_temp.f('A') AND t.title = 'Replayed add');\n"
         f"      h := (SELECT count(*) FROM public.cloud_todo_history x WHERE x.entity_id = {ADDED});\n",
         "a ->> 'ok' = 'true' AND b ->> 'ok' = 'true' AND a -> 'result' -> 'item' ->> 'item_id' = b -> 'result' -> 'item' ->> 'item_id'"
         " AND a -> 'result' -> 'item' ->> 'required' = 'true' AND b -> 'result' -> 'item' ->> 'required' = 'true' AND n = 1 AND h = 1",
         "jsonb_build_object('a', a, 'b', b, 'n', n, 'h', h)"),
    # R4: desktop adds keep what the desktop sends: brokerage list false/true/omitted, My items true/omitted
    unit('R4_desktop_adds_unchanged', 'r jsonb; v jsonb;',
         "      r := pg_temp.push(jsonb_build_array(" + ', '.join([
             op_it('d1', 'LT', 'Tpl false', 'false'), op_it('d2', 'LT', 'Tpl true', 'true'), op_it('d3', 'LT', 'Tpl omitted', None),
             op_it('d4', 'LM', 'Mine true', 'true'), op_it('d5', 'LM', 'Mine omitted', None)]) + "));\n"
         "      v := (SELECT jsonb_object_agg(substr(t.local_item_id, 9), t.is_required) FROM public.cloud_deal_checklist_items t\n"
         "             WHERE t.owner_user_id = pg_temp.f('A') AND t.local_item_id IN ('fx4273q-d1', 'fx4273q-d2', 'fx4273q-d3', 'fx4273q-d4', 'fx4273q-d5'));\n",
         "r ->> 'ok' = 'true' AND v = '{\"d1\": false, \"d2\": true, \"d3\": false, \"d4\": true, \"d5\": false}'::jsonb",
         "jsonb_build_object('v', v, 'r', r)"),
    # R5 (pin): removed and restored by the AI app: still required
    unit('R5_remove_restore_keeps_required', 'a jsonb; x jsonb; y jsonb;',
         "      a := pg_temp.add('KC', 'Removed then restored', NULL);\n"
         "      x := pg_temp.rem('KC', a -> 'result' -> 'item' ->> 'item_id');\n"
         "      y := pg_temp.rst('KC', a -> 'result' -> 'item' ->> 'item_id');\n",
         f"x ->> 'ok' = 'true' AND y ->> 'ok' = 'true' AND (pg_temp.row_of({ADDED}) ->> 'is_required')::boolean"
         f" AND NOT (pg_temp.row_of({ADDED}) ->> 'removed')::boolean AND y -> 'result' -> 'item' ->> 'required' = 'true'",
         f"jsonb_build_object('x', x, 'y', y, 'row', pg_temp.row_of({ADDED}))"),
    # R6: the desktop's pull from its own computer carries is_required true
    unit('R6_pull_row_required', 'a jsonb; s0 bigint; p jsonb; row jsonb;',
         "      s0 := pg_temp.head();\n"
         "      a := pg_temp.add('KC', 'Pulled add', NULL);\n"
         "      p := pg_temp.as_user('A', 'cloud_todo_pull', '%L::uuid, %L::uuid, %L::bigint, %L::integer, %L::bigint', pg_temp.s('A'), pg_temp.s('IA'), s0::text, '500', s0::text);\n"
         "      row := (SELECT e FROM jsonb_array_elements(p -> 'rows') e WHERE e ->> 'cloud_id' = a -> 'result' -> 'item' ->> 'item_id');\n",
         "p ->> 'ok' = 'true' AND row ->> 'is_required' = 'true' AND row ->> 'created_by' LIKE 'ai_app:%'",
         "jsonb_build_object('row', row, 'p_ok', p -> 'ok', 'a', a)"),
    # R7: the ChatGPT connection's add: required too
    unit('R7_chatgpt_add_required', 'a jsonb;',
         "      a := pg_temp.add('KG', 'Added from ChatGPT', NULL);\n",
         f"a ->> 'ok' = 'true' AND a -> 'result' -> 'item' ->> 'required' = 'true' AND (pg_temp.row_of({ADDED}) ->> 'is_required')::boolean",
         f"jsonb_build_object('a', a, 'row', pg_temp.row_of({ADDED}))"),
    # R8 (pin): a locked deal refuses the add and writes no row
    unit('R8_locked_deal_no_row', 'r jsonb; a jsonb; n0 int; n1 int;',
         "      r := pg_temp.as_user('A', 'cloud_upsert_deal', '%L::uuid, %L::jsonb', pg_temp.s('A'),\n"
         "             jsonb_build_object('source_install_id', pg_temp.s('IA'), 'local_id', 'p4263t-dD', 'content_hash', pg_temp.h('d:dD:locked'),\n"
         "                                'property_address', 'Fixture dD Street', 'status', 'active', 'lock_reason', 'submitted')::text);\n"
         "      n0 := (SELECT count(*) FROM public.cloud_deal_checklist_items t WHERE t.owner_user_id = pg_temp.f('A'));\n"
         "      a := pg_temp.add('KC', 'On a locked deal', NULL);\n"
         "      n1 := (SELECT count(*) FROM public.cloud_deal_checklist_items t WHERE t.owner_user_id = pg_temp.f('A'));\n",
         "(SELECT lock_reason FROM public.cloud_deals WHERE id = pg_temp.f('dD')) = 'submitted' AND a ->> 'ok' = 'true'"
         " AND a -> 'result' ->> 'status' = 'locked' AND n1 = n0",
         "jsonb_build_object('r', r, 'a', a, 'n0', n0, 'n1', n1)"),
    # R9 (pin, DIRECT core call, no product path): a cloud_user create_item is not required (the rule is the AI app's)
    unit('R9_cloud_user_direct_not_required', 'w jsonb;',
         "      PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', pg_temp.s('A'), 'role', 'authenticated')::text, true);\n"
         "      PERFORM set_config('request.jwt.claim.sub', pg_temp.s('A'), true);\n"
         "      w := public._cloud_todo_apply(pg_temp.f('A'), jsonb_build_object('kind', 'cloud_user', 'ref', pg_temp.s('A'), 'label', 'Keepr Cloud'),\n"
         "             jsonb_build_array(jsonb_build_object('op_id', gen_random_uuid(), 'kind', 'create_item', 'deal_id', pg_temp.f('dD'), 'title', 'Direct cloud_user add')));\n"
         "      PERFORM pg_temp.clear_claims();\n",
         "w ->> 'ok' = 'true' AND w -> 'results' -> 0 ->> 'status' = 'added'"
         " AND NOT (pg_temp.row_of((w -> 'results' -> 0 ->> 'cloud_id')::uuid) ->> 'is_required')::boolean",
         "jsonb_build_object('w', w, 'row', pg_temp.row_of((w -> 'results' -> 0 ->> 'cloud_id')::uuid))"),
    # ACID-A: the item, its history row and its change sequence are written by one call; undone together
    unit('ACID_A_add_history_seq_together', 'a jsonb; s0 bigint; s1 bigint; i uuid; inner_ok boolean; gone boolean; parts jsonb;',
         "      s0 := pg_temp.head();\n"
         "      BEGIN\n"
         "        a := pg_temp.add('KC', 'Atomic add', NULL);\n"
         f"        i := {ADDED};\n"
         "        s1 := pg_temp.head();\n"
         "        -- the feed numbers come from one global sequence; the item and its history row each take one, inside (s0, s1]\n"
         "        parts := jsonb_build_object('item_seq', pg_temp.row_of(i) -> 'change_seq',\n"
         "                   'hist_seq', (SELECT jsonb_agg(x.change_seq) FROM public.cloud_todo_history x WHERE x.entity_id = i AND x.part = 'created'),\n"
         "                   'ops', (SELECT count(*) FROM public.cloud_todo_ops o WHERE o.owner_user_id = pg_temp.f('A') AND o.result ->> 'cloud_id' = i::text));\n"
         "        inner_ok := (parts ->> 'item_seq')::bigint > s0 AND (parts ->> 'item_seq')::bigint <= s1\n"
         "                    AND jsonb_array_length(parts -> 'hist_seq') = 1 AND (parts -> 'hist_seq' ->> 0)::bigint > s0 AND (parts -> 'hist_seq' ->> 0)::bigint <= s1\n"
         "                    AND (parts ->> 'ops')::int = 1;\n"
         "        RAISE EXCEPTION 'undo-inner';\n"
         "      EXCEPTION WHEN OTHERS THEN IF SQLERRM <> 'undo-inner' THEN RAISE; END IF;\n"
         "      END;\n"
         "      gone := pg_temp.row_of(i) IS NULL AND NOT EXISTS (SELECT 1 FROM public.cloud_todo_history x WHERE x.entity_id = i)\n"
         "              AND NOT EXISTS (SELECT 1 FROM public.cloud_todo_ops o WHERE o.owner_user_id = pg_temp.f('A') AND o.result ->> 'cloud_id' = i::text)\n"
         "              AND pg_temp.head() = s0;\n",
         "a -> 'result' -> 'item' ->> 'required' = 'true' AND inner_ok AND gone",
         "jsonb_build_object('s0', s0, 's1', s1, 'parts', parts, 'inner_ok', inner_ok, 'gone', gone, 'a', a)"),
    # ACID-B (one transaction, sequential; a two-session lock wait is not run here): the AI app adds, then the
    # desktop renames the same item: one consistent row, still required, both changes in its history
    unit('ACID_B_desktop_edit_after_ai_add', 'a jsonb; i uuid; r jsonb; s1 bigint; ts text;',
         "      a := pg_temp.add('KC', 'Edited by the desktop', NULL);\n"
         f"      i := {ADDED};\n"
         "      s1 := (pg_temp.row_of(i) ->> 'change_seq')::bigint;\n"
         "      ts := to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"Z\"');\n"
         "      r := pg_temp.as_user('A', 'cloud_todo_push', '%L::uuid, %L::uuid, %L, %L::jsonb', pg_temp.s('A'), pg_temp.s('IA'), ts,\n"
         "             jsonb_build_array(jsonb_build_object('op_id', gen_random_uuid(), 'kind', 'set', 'entity', 'item', 'id', i, 'deal_id', pg_temp.s('dD'),\n"
         "               'part', 'title', 'value', 'Renamed on the desktop', 'base_rev', 1, 'edited_at', ts, 'clock_stepped', false))::text);\n",
         "r ->> 'ok' = 'true' AND pg_temp.row_of(i) ->> 'title' = 'Renamed on the desktop' AND (pg_temp.row_of(i) ->> 'is_required')::boolean"
         " AND (pg_temp.row_of(i) ->> 'change_seq')::bigint > s1 AND (SELECT count(*) FROM public.cloud_todo_history x WHERE x.entity_id = i) >= 2",
         "jsonb_build_object('r', r, 'row', pg_temp.row_of(i), 's1', s1)"),
]


def controls(mode):
    mig = MIGRATION if mode != 'none' else ''
    mut = mutant_block(mode) if mode in MUTANTS else ''
    applied = ('' if mode == 'none' else
               f"  meta := meta || jsonb_build_object('apply_op_md5', (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('{REGP}')));\n")
    return (HEAD + f"-- controls, mode {mode}: " + {'fix': 'the migration text', 'none': 'no migration text (today\'s function)'}.get(
        mode, f'the migration text, then mutant {mode.upper()}') + '\n' + rd(HELPERS) + FIXTURE + mig + '\n' + mut
            + "DO $units$\nDECLARE res jsonb := '{}'::jsonb; meta jsonb := jsonb_build_object('mode', '" + mode + "');\nBEGIN\n" + applied
            + ''.join(UNITS)
            + "  RAISE EXCEPTION 'CONTROLS-ANSWER %', jsonb_build_object('meta', meta, 'units', res)::text;\nEND\n$units$;\n")


# C6: the migration's own checks, broken one at a time. Each is its own call; the clean text must pass its post-check.
def c6(variant):
    text = MIGRATION
    if variant == 'clean':
        return HEAD + text + "DO $c6$ BEGIN RAISE EXCEPTION 'C6-ANSWER clean: post-check passed, body %', (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('" + REGP + "')); END $c6$;\n"
    if variant == 'no_search_path':
        a = "LANGUAGE plpgsql VOLATILE SET search_path = '' AS $f$"
        once(NEW_STMT, a, 'search_path')
        text = text.replace(a, "LANGUAGE plpgsql VOLATILE AS $f$")
    elif variant == 'security_definer':
        a = "LANGUAGE plpgsql VOLATILE SET search_path = '' AS $f$"
        text = text.replace(a, "LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $f$")
    elif variant == 'grant_added':
        text = text.replace(REVOKE + '\n', REVOKE + '\nGRANT EXECUTE ON FUNCTION public._cloud_todo_apply_op(uuid, jsonb, text, uuid, jsonb, timestamptz) TO authenticated;\n')
    elif variant == 'owner_changed':
        text = text.replace(REVOKE + '\n', REVOKE + '\nGRANT CREATE ON SCHEMA public TO service_role;\nALTER FUNCTION public._cloud_todo_apply_op(uuid, jsonb, text, uuid, jsonb, timestamptz) OWNER TO service_role;\n')
    elif variant == 'pre_read_not_kept':
        a = f"  PERFORM set_config('{PRE_KEY}', p.meta::text, true);\n"
        text = text.replace(a, '')
    elif variant == 'run_twice':
        text = text + '\n' + text
    else:
        raise KeyError(variant)
    assert text != MIGRATION
    return (HEAD + f"-- C6 control '{variant}': the migration text with one change; expected: the migration refuses\n" + text
            + "DO $c6$ BEGIN RAISE EXCEPTION 'C6-ANSWER " + variant + ": NOT REFUSED (the migration accepted the change)'; END $c6$;\n")


C6_VARIANTS = ['clean', 'no_search_path', 'security_definer', 'grant_added', 'owner_changed', 'pre_read_not_kept', 'run_twice']

ROLLBACK_STAGE = (HEAD + "-- the apply file, then the rollback file, then a read; and the rollback alone refuses when the fix is not there\n"
                  + APPLY + '\n' + ROLLBACK + f"""
DO $rb$
BEGIN
  RAISE EXCEPTION 'ROLLBACK-ANSWER %', jsonb_build_object(
    'body', (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('{REGP}')),
    'ledger', EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations WHERE version = '{V}'),
    'meta', (SELECT jsonb_build_object('prosecdef', x.prosecdef, 'proconfig', to_jsonb(x.proconfig), 'proowner', x.proowner::regrole::text,
                                        'proacl', to_jsonb(x.proacl::text[])) FROM pg_catalog.pg_proc x WHERE x.oid = to_regprocedure('{REGP}')))::text;
END
$rb$;
""")
ROLLBACK_ALONE = (HEAD + "-- the rollback file alone, on the function as it is today: its pre-check must refuse\n" + ROLLBACK
                  + "DO $rb$ BEGIN RAISE EXCEPTION 'ROLLBACK-ALONE-ANSWER NOT REFUSED'; END $rb$;\n")

README = f"""# BACKLOG-4273 F2 — a todo an AI app adds to My items is stored required

Generated by `gen.py` (do not hand-edit any file here or the migration). `python3 gen.py check` regenerates in memory and
fails on any difference.

| File | What |
|---|---|
| `../../migrations/{V}_{NAME}.sql` | the migration: the 20261118110000 `_cloud_todo_apply_op` statement with one added line, guarded pre-check, post-check |
| `apply-{V}.sql` | the migration text unchanged, then its ledger row (one call) |
| `rollback-{V}.sql` | the 20261118110000 statement back byte for byte, its REVOKE, the ledger row removed |
| `harness-req-r0.sql` | read only: bodies, function settings and ACL, ledger, switches, row counts (also the final baseline read) |
| `harness-req-probe.sql` | fixture plus one add through the real tool and two reads, no migration text (answer shapes) |
| `harness-req-controls-<mode>.sql` | fixture, the migration text (not in mode `none`), a mutant (modes `m1`..`m3`), units R1..R9, ACID-A, ACID-B |
| `harness-req-c6-<variant>.sql` | the migration text with one change; the migration must refuse it (`clean` must pass) |
| `harness-req-rollback.sql`, `harness-req-rollback-alone.sql` | apply then rollback, then a read; the rollback alone must refuse |

Every stage is one call and ends in RAISE: the transaction rolls back and nothing persists. A call that answers
success committed: stop and report.

Body md5: old (20261118110000) `{OLD_MD5}`, new `{NEW_MD5}`.

Mutants (`MUTANTS` in gen.py): {'; '.join(f'{k.upper()} {d} (md5 {m})' for k, (d, _, m) in MUTANTS.items())}.

Units: R1 the AI app's add is required (real `mcp_add_todo`); R2 `todos_open_required` and `items_open_required` +1
then -1 on done; R3 (pin) the same request_id replays the same required item, one row, one history row; R4 desktop
adds keep what they send (brokerage list false/true/omitted, My items true/omitted); R5 (pin) remove then restore keeps
it required; R6 the desktop's pull row carries `is_required: true`; R7 the ChatGPT connection's add is required; R8
(pin) a locked deal refuses the add and writes no row; R9 (pin, a direct core call with no product path) a `cloud_user`
create is not required; ACID-A the item, its history row, its ops row and the feed sequence are written and undone
together; ACID-B (one transaction, sequential) a desktop rename after the AI add leaves one consistent required row.
"""

# ------------------------------------------------------------------------------------------------ outputs
OUTS = {
    MIG: MIGRATION,
    f'{REL}/apply-{V}.sql': APPLY,
    f'{REL}/rollback-{V}.sql': ROLLBACK,
    f'{REL}/harness-req-r0.sql': HEAD + BASELINE,
    f'{REL}/harness-req-probe.sql': PROBE,
    f'{REL}/harness-req-rollback.sql': ROLLBACK_STAGE,
    f'{REL}/harness-req-rollback-alone.sql': ROLLBACK_ALONE,
    f'{REL}/README.md': README,
}
for _m in ['fix', 'm1', 'm2', 'm3']:
    OUTS[f'{REL}/harness-req-controls-{_m}.sql'] = controls(_m)
for _v in C6_VARIANTS:
    OUTS[f'{REL}/harness-req-c6-{_v}.sql'] = c6(_v)

if __name__ == '__main__':
    cmd = sys.argv[1:2]
    if cmd == ['bodies']:
        print('old', OLD_MD5, 'new', NEW_MD5)
        print(''.join(_diff), end='')
        for k, (d, _, m) in MUTANTS.items():
            print(k, m, d)
        sys.exit(0)
    if cmd == ['check']:
        bad = [p for p, t in OUTS.items() if not os.path.exists(os.path.join(REPO, p)) or rd(p) != t]
        print('check: OK' if not bad else f'check: {len(bad)} FILE(S) DIFFER: {bad}')
        sys.exit(1 if bad else 0)
    if cmd:
        print(__doc__)
        sys.exit(2)
    for p, t in OUTS.items():
        with open(os.path.join(REPO, p), 'w', encoding='utf-8') as fh:
            fh.write(t)
    print(f'wrote {len(OUTS)} files')
