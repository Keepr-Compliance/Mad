#!/usr/bin/env python3
"""BACKLOG-4295 PR-1: migration 20261231100000 "web read wrappers" and its rolled-back controls.

Writes (python3 -I gen.py):
  supabase/migrations/20261231100000_backlog_4295_web_read_wrappers.sql   the migration
  supabase/tests/backlog-4295/apply-20261231100000.sql                    the migration text unchanged, then its ledger row
  supabase/tests/backlog-4295/rollback-20261231100000.sql                 drops the four wrappers, deletes the ledger row
  supabase/tests/backlog-4295/postcheck-20261231100000.sql                read-only, one row, after the apply commits
  supabase/tests/backlog-4295/harness-4295-s0-structure.sql               ONE rolled-back call: every mechanism once
  supabase/tests/backlog-4295/harness-4295-controls-<n>.sql               rolled-back calls: clean + named mutations
                                                                          (WRITTEN, NOT SENT)

What the migration does: four new functions for the broker portal's "My deals" pages, so a signed-in person with Keepr
Cloud reads their own saved deals through the same readers the AI connection uses (no reader is changed):
  web_list_deals(p_status, p_address_contains, p_limit, p_cursor)          -> _mcp_r_list_deals
  web_get_deal(p_deal_id, p_checklist_id)                                  -> _mcp_r_get_deal + _mcp_r_deal_checklists
  web_list_deal_messages(p_deal_id, p_channel, p_review, p_limit, p_cursor) -> _mcp_r_list_deal_messages
  web_get_message(p_message_id, p_part)                                    -> _mcp_r_get_message
Each: VOLATILE SECURITY DEFINER, search_path '', owner postgres. EXECUTE authenticated only. The owner is auth.uid()
(the caller's own JWT; no claim is set and no owner parameter exists). Refused, in this order: not signed in, a support
session (_mcp_impersonating), Keepr Cloud not entitled (cloud_autosave_entitled(): licence, on, current notice), bad
input, the read budget (120 calls a minute and 10000 a UTC day per person, buckets web_read_min:/web_read_day:, not the
AI connection's). Then the reader(s) in a read-only block that is always undone; the reader frame is returned unchanged
as {ok: true, result: <frame>} (web_get_deal: result {deal, checklists}). A refusal is {ok: false, error: <code>}.
The two message readers are the ones 20261221100000 (BACKLOG-4275) leaves: their last argument p_files is always the literal
false here, so the answers name no file (files [], files_more 0) whatever the files switch or the person's setting is.

  python3 -I gen.py                          write the files
  python3 -I gen.py check                    regenerate in memory; fail if a written file differs or a static rule is red
  python3 -I gen.py bodies                   every body md5 (dependencies and the four new bodies)
  python3 -I gen.py footprint                what the harness calls write, for the send note
  python3 -I gen.py judge <answers> [s0]     verdict on saved kt-sql answers (s0: the structure stage only); exit 0 only when OK
  python3 -I gen.py selftest [--control-green-ok]   planted answers, every mutation proven to apply, every static rule
                                             red on a plant (--control-green-ok: the negative control, must exit 1)
"""
import hashlib
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4295'
MIGDIR = os.path.join(REPO, 'supabase', 'migrations')
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
lit = lambda s: "'" + s.replace("'", "''") + "'"

V = '20261231100000'
NAME = 'backlog_4295_web_read_wrappers'
MIG = f'supabase/migrations/{V}_{NAME}.sql'


def once(hay, needle, what):
    n = hay.count(needle)
    if n != 1:
        raise SystemExit(f'{what}: the anchor matches {n} times, not once: STOP')
    return hay.index(needle)


def edit(text, old, new, what):
    once(text, old, what)
    return text.replace(old, new)


def prosrc(stmt, dollar='$fn$'):
    a = stmt.index(dollar) + len(dollar)
    b = stmt.rindex(dollar)
    return stmt[a:b]


# ------------------------------------------------------------------------------------------------ dependencies (pinned)
def latest_body(fn):
    """prosrc of the last definition of public.<fn>( in the migrations before V (its own dollar tag)"""
    hits = []
    for f in sorted(os.listdir(MIGDIR)):
        if not f.endswith('.sql') or f[:14] >= V:
            continue
        t = open(os.path.join(MIGDIR, f), encoding='utf-8').read()
        for m in re.finditer(r'^CREATE OR REPLACE FUNCTION public\.' + re.escape(fn) + r'\(', t, re.M):
            hits.append((f, t, m.start()))
    assert hits, (fn, 'no definition')
    f, t, i = hits[-1]
    m = re.compile(r'\bAS (\$[a-z0-9_]*\$)').search(t, i)
    tag = m.group(1)
    a = m.end()
    b = t.index(tag, a)
    return f, t[a:b]


DEPS = {  # signature -> function name
    'public._mcp_r_list_deals(text,text,integer,timestamptz,uuid)': '_mcp_r_list_deals',
    'public._mcp_r_get_deal(uuid)': '_mcp_r_get_deal',
    'public._mcp_r_deal_checklists(uuid,boolean,uuid)': '_mcp_r_deal_checklists',
    'public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamptz,uuid,boolean)': '_mcp_r_list_deal_messages',
    'public._mcp_r_get_message(uuid,integer,boolean)': '_mcp_r_get_message',
    'public._mcp_bump(text,interval,integer)': '_mcp_bump',
    'public._mcp_impersonating(uuid)': '_mcp_impersonating',
    'public._mcp_reader_ok(regprocedure)': '_mcp_reader_ok',
    'public._mcp_refuse(text)': '_mcp_refuse',
    'public.cloud_autosave_entitled()': 'cloud_autosave_entitled',
}
DEP_FILES = {}
DEP_PINS = {}
for _sig, _fn in DEPS.items():
    DEP_FILES[_sig], _b = latest_body(_fn)
    DEP_PINS[_sig] = md5(_b)
# the extraction agrees with pins other migrations already hold and with the bodies read on the hosted test database
assert DEP_PINS['public._mcp_impersonating(uuid)'] == '4acea2daf391be7e3d2e5d7cca11c069', DEP_PINS['public._mcp_impersonating(uuid)']
LIST_READER = 'public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamptz,uuid,boolean)'
GET_READER = 'public._mcp_r_get_message(uuid,integer,boolean)'
assert DEP_PINS[LIST_READER] == '36065e57b3f93b6ec34372cc09ebf766', DEP_PINS[LIST_READER]
assert DEP_PINS[GET_READER] == '1e8c464d936c49fd88cdeba720f87aa2', DEP_PINS[GET_READER]
# no migration at or after V writes a dependency or a web_ function (another lane would have to re-pin), except the two
# message readers in BACKLOG-4294 phase 2: same signature, owner and answer keys, and this kit is valid only before it
LATER = {('20270108100000', '_mcp_r_list_deal_messages'), ('20270108100000', '_mcp_r_get_message')}
for _f in sorted(os.listdir(MIGDIR)):
    if _f.endswith('.sql') and _f[:14] > V:
        for _fn in list(DEPS.values()) + ['web_list_deals', 'web_get_deal', 'web_list_deal_messages', 'web_get_message']:
            assert (_f[:14], _fn) in LATER or f'FUNCTION public.{_fn}(' not in open(os.path.join(MIGDIR, _f), encoding='utf-8').read(), (_f, _fn)

# ------------------------------------------------------------------------------------------------ the four wrappers
UUID_RE = "'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'"
CURSOR_RE = r"'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z\|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'"

GUARD_SIGNED_IN = ("  IF v_uid IS NULL THEN\n"
                   "    RETURN public._mcp_refuse('not_signed_in');                                             /*WEB:signed_in*/\n"
                   "  END IF;\n")
GUARD_SUPPORT = ("  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN                                         /*WEB:support*/\n"
                 "    RETURN public._mcp_refuse('impersonating');\n"
                 "  END IF;\n")
GUARD_ENTITLED = ("  IF public.cloud_autosave_entitled() IS NOT TRUE THEN                                          /*WEB:entitled*/\n"
                  "    RETURN public._mcp_refuse('not_entitled');\n"
                  "  END IF;\n")
BUDGET = ("  v_b := public._mcp_bump('web_read_min:' || v_uid::text, interval '1 minute', 120);           /*WEB:budget_min*/\n"
          "  IF v_b IS NOT DISTINCT FROM 'ok' THEN\n"
          "    v_b := public._mcp_bump('web_read_day:' || v_uid::text, interval '1 day', 10000);         /*WEB:budget_day*/\n"
          "  END IF;\n"
          "  IF v_b IS DISTINCT FROM 'ok' THEN\n"
          "    RETURN public._mcp_refuse(CASE WHEN v_b = 'rate_limited' THEN 'rate_limited' ELSE 'busy' END);\n"
          "  END IF;\n")
BAD_INPUT = "    RETURN public._mcp_refuse('invalid_input');\n  END IF;\n"
READ_ONLY = "      PERFORM set_config('transaction_read_only', 'on', true);                                 /*WEB:read_only*/\n"
READ_END = ("      RAISE EXCEPTION USING ERRCODE = 'MC000', MESSAGE = 'web read block done';\n"
            "    EXCEPTION\n"
            "      WHEN SQLSTATE 'MC000' THEN NULL;\n"
            "      WHEN query_canceled THEN v_out := 'timeout'; v_res := NULL;\n"
            "      WHEN OTHERS THEN v_out := 'error'; v_res := NULL;\n"
            "    END;\n"
            "  END IF;\n")
OUTCOME = ("  IF v_out = 'ok' THEN\n"
           "    v_out := CASE WHEN v_res IS NULL THEN 'error'\n"
           "                  WHEN v_res ? 'not_entitled' THEN 'not_entitled'\n"
           "                  WHEN v_res ? 'not_found' THEN 'not_found'\n"
           "                  WHEN v_res ? 'too_large' OR octet_length(v_res::text) > 500000 THEN 'too_large'\n"
           "                  ELSE 'ok' END;\n"
           "  END IF;\n"
           "  IF v_out IS DISTINCT FROM 'ok' THEN\n"
           "    RETURN public._mcp_refuse(v_out);\n"
           "  END IF;\n")
RETURN_OK = "  RETURN jsonb_build_object('ok', true, 'result', v_res);                                     /*WEB:frame*/\n"


def reader_ok(sigs):
    return ("  IF " + "\n     OR ".join(f"public._mcp_reader_ok({lit(s)}::regprocedure) IS NOT TRUE" for s in sigs) + " THEN\n"
            "    v_out := 'error';\n"
            "  ELSE\n"
            "    BEGIN\n" + READ_ONLY)


def wrapper(name, params, sig_types, declare, args, read, readers):
    sig = f'public.{name}({sig_types})'
    head = (f"CREATE OR REPLACE FUNCTION public.{name}({params})\n"
            "RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$\n"
            "DECLARE\n"
            "  v_uid uuid := auth.uid();\n"
            "  v_res jsonb;\n"
            "  v_out text := 'ok';\n"
            "  v_b   text;\n" + declare +
            "BEGIN\n")
    body = (GUARD_SIGNED_IN + GUARD_SUPPORT + GUARD_ENTITLED + args + BUDGET + reader_ok(readers) + read + READ_END
            + OUTCOME + RETURN_OK + "END\n$fn$;\n")
    grants = (f"REVOKE ALL ON FUNCTION {sig} FROM PUBLIC, anon, authenticated, service_role;\n"
              f"GRANT EXECUTE ON FUNCTION {sig} TO authenticated;\n")
    return sig, head + body + grants


W = {}
W['web_list_deals'] = wrapper(
    'web_list_deals', 'p_status text, p_address_contains text, p_limit integer, p_cursor text', 'text, text, integer, text',
    "  v_lim integer := coalesce(p_limit, 20);\n  v_ts  timestamptz;\n  v_id  uuid;\n",
    "  IF (p_status IS NULL OR p_status IN ('active', 'pending', 'closed')) IS NOT TRUE                 /*ARG:status*/\n"
    "     OR (p_address_contains IS NULL OR char_length(p_address_contains) BETWEEN 2 AND 100) IS NOT TRUE /*ARG:address*/\n"
    "     OR (v_lim BETWEEN 1 AND 50) IS NOT TRUE                                                     /*ARG:limit*/\n"
    f"     OR (p_cursor IS NULL OR (char_length(p_cursor) <= 80 AND p_cursor ~ {CURSOR_RE})) IS NOT TRUE /*ARG:cursor*/ THEN\n"
    + BAD_INPUT +
    "  IF p_cursor IS NOT NULL THEN\n"
    "    BEGIN\n"
    "      v_ts := split_part(p_cursor, '|', 1)::timestamptz;\n"
    "      v_id := split_part(p_cursor, '|', 2)::uuid;\n"
    "    EXCEPTION WHEN OTHERS THEN\n"
    "      RETURN public._mcp_refuse('invalid_input');\n"
    "    END;\n"
    "  END IF;\n",
    "      v_res := public._mcp_r_list_deals(p_status, p_address_contains, v_lim, v_ts, v_id);\n",
    ['public._mcp_r_list_deals(text,text,integer,timestamptz,uuid)'])
W['web_get_deal'] = wrapper(
    'web_get_deal', 'p_deal_id text, p_checklist_id text', 'text, text',
    "  v_deal jsonb;\n  v_cl   jsonb;\n",
    f"  IF (p_deal_id ~* {UUID_RE}) IS NOT TRUE                                                         /*ARG:deal_id*/\n"
    f"     OR (p_checklist_id IS NULL OR p_checklist_id ~* {UUID_RE}) IS NOT TRUE THEN               /*ARG:checklist_id*/\n"
    + BAD_INPUT,
    "      v_deal := public._mcp_r_get_deal(lower(p_deal_id)::uuid);\n"
    "      v_cl := CASE WHEN v_deal IS NULL OR v_deal ?| ARRAY['not_entitled', 'not_found'] THEN NULL\n"
    "                   ELSE public._mcp_r_deal_checklists(lower(p_deal_id)::uuid, false, lower(p_checklist_id)::uuid) END;\n"
    "      v_res := CASE WHEN v_deal IS NULL THEN NULL\n"
    "                    WHEN v_deal ?| ARRAY['not_entitled', 'not_found'] THEN v_deal\n"
    "                    WHEN v_cl IS NULL THEN NULL\n"
    "                    WHEN v_cl ?| ARRAY['not_entitled', 'not_found', 'too_large'] THEN v_cl\n"
    "                    ELSE jsonb_build_object('deal', v_deal, 'checklists', v_cl) END;               /*WEB:deal_frame*/\n",
    ['public._mcp_r_get_deal(uuid)', 'public._mcp_r_deal_checklists(uuid,boolean,uuid)'])
W['web_list_deal_messages'] = wrapper(
    'web_list_deal_messages', 'p_deal_id text, p_channel text, p_review text, p_limit integer, p_cursor text',
    'text, text, text, integer, text',
    "  v_key timestamptz;\n  v_id  uuid;\n",
    f"  IF (p_deal_id ~* {UUID_RE}) IS NOT TRUE                                                         /*ARG:deal_id*/\n"
    "     OR (p_channel IS NULL OR p_channel IN ('email', 'text')) IS NOT TRUE                         /*ARG:channel*/\n"
    "     OR (p_review IS NULL OR p_review IN ('all', 'linked_only')) IS NOT TRUE                      /*ARG:review*/\n"
    "     OR (p_limit IS NULL OR p_limit BETWEEN 1 AND 50) IS NOT TRUE                                 /*ARG:limit*/\n"
    f"     OR (p_cursor IS NULL OR (char_length(p_cursor) <= 80 AND p_cursor ~ {CURSOR_RE})) IS NOT TRUE /*ARG:cursor*/ THEN\n"
    + BAD_INPUT +
    "  IF p_cursor IS NOT NULL THEN\n"
    "    BEGIN\n"
    "      v_key := split_part(p_cursor, '|', 1)::timestamptz;\n"
    "      v_id := split_part(p_cursor, '|', 2)::uuid;\n"
    "    EXCEPTION WHEN OTHERS THEN\n"
    "      RETURN public._mcp_refuse('invalid_input');\n"
    "    END;\n"
    "  END IF;\n",
    "      v_res := public._mcp_r_list_deal_messages(lower(p_deal_id)::uuid, p_channel, p_review IS NOT DISTINCT FROM 'linked_only',   /*WEB:review*/\n"
    "                                                coalesce(p_limit, 20), v_key, v_id, false);               /*WEB:files*/\n",
    [LIST_READER])
W['web_get_message'] = wrapper(
    'web_get_message', 'p_message_id text, p_part integer', 'text, integer', '',
    f"  IF (p_message_id ~* {UUID_RE}) IS NOT TRUE                                                      /*ARG:message_id*/\n"
    "     OR (p_part IS NULL OR p_part BETWEEN 1 AND 100000) IS NOT TRUE THEN                          /*ARG:part*/\n"
    + BAD_INPUT,
    "      v_res := public._mcp_r_get_message(lower(p_message_id)::uuid, coalesce(p_part, 1), false);   /*WEB:files*/\n",
    [GET_READER])

SIGS = {k: s for k, (s, _) in W.items()}
STMTS = {k: t for k, (_, t) in W.items()}
POST_PINS = {k: md5(prosrc(t)) for k, t in STMTS.items()}
# signature as to_regprocedure reads it (no spaces)
REGP = {k: s.replace(' ', '') for k, s in SIGS.items()}


def pins_values(d):
    return ',\n'.join(f"      ({lit(sig)}, {lit(v)})" for sig, v in d.items())


NEW_VALUES = ',\n'.join(f"      ({lit(s)})" for s in REGP.values())


HEADER = f"""-- ============================================================================
-- Migration {V}: web read wrappers for the portal's My deals pages (BACKLOG-4295 PR-1)
--
-- New (no existing function is replaced or changed): four functions that read the signed-in person's own Keepr Cloud
-- deals through the readers the AI connection uses:
--   web_list_deals(p_status, p_address_contains, p_limit, p_cursor)           reader _mcp_r_list_deals
--   web_get_deal(p_deal_id, p_checklist_id)                                   readers _mcp_r_get_deal, _mcp_r_deal_checklists
--   web_list_deal_messages(p_deal_id, p_channel, p_review, p_limit, p_cursor) reader _mcp_r_list_deal_messages
--   web_get_message(p_message_id, p_part)                                     reader _mcp_r_get_message
-- Each: VOLATILE SECURITY DEFINER, search_path '', owner postgres; EXECUTE authenticated only. The owner is auth.uid()
--   from the caller's own JWT: no claim is set and no parameter names an owner. Refusals ({{ok: false, error}}) in this
--   order: not_signed_in; impersonating (a support session); not_entitled (cloud_autosave_entitled(): licence, Keepr
--   Cloud on, current notice); invalid_input; rate_limited or busy (read budget: 120 calls a minute and 10000 a UTC day
--   per person, buckets web_read_min:<user> and web_read_day:<user> in mcp_rate_counters, not the AI connection's);
--   then the reader's not_entitled / not_found / too_large, timeout, error.
-- The reader runs in a read-only block that is always undone (as the MCP tools run it); its frame is returned unchanged
--   as {{ok: true, result: <frame>}}. web_get_deal answers result {{deal: <get_deal frame>, checklists: <checklists frame>}}.
--   Message frames keep review_state and hidden_from_export as the AI app gets them. They name no file: the readers'
--   last argument p_files is false in both message functions (files [] and files_more 0, the keys stay).
-- Writes: mcp_rate_counters only (the two budget rows). No call-log row, no message-read row.
-- Callers must use POST (supabase.rpc default): a GET request runs read-only and the budget write fails.
-- Order: pre-check (ledger row absent, the four functions absent, ten dependencies at their pinned bodies); the four
--   functions; post-check. No lock beyond the catalog's.
-- Rollback: {REL}/rollback-{V}.sql (drops the four functions).
-- Generated by {REL}/gen.py; do not hand-edit.
-- ============================================================================

SET LOCAL lock_timeout = '3s';
"""

PRE = f"""DO $pre4295w1$
DECLARE bad text[] := '{{}}'; v text; r record;
BEGIN
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}') THEN
    bad := bad || 'ledger {V} already present'::text;
  END IF;
  FOR r IN SELECT * FROM (VALUES
{NEW_VALUES}) x(fn) LOOP
    IF pg_catalog.to_regprocedure(r.fn) IS NOT NULL THEN
      bad := bad || (r.fn || ' already present');
    END IF;
  END LOOP;
  FOR r IN SELECT * FROM (VALUES
{pins_values(DEP_PINS)}) x(fn, want) LOOP
    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.fn));
    IF v IS DISTINCT FROM r.want THEN
      bad := bad || (r.fn || ' is ' || coalesce(v, 'missing') || ', expected ' || r.want);
    END IF;
  END LOOP;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'MIGRATION {V} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4295w1$;
"""


def post_rows(pins):
    rows = []
    for k, sig in REGP.items():
        q = f"pg_catalog.to_regprocedure({lit(sig)})"
        rows.append(f"    ('{k} body', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {q}) IS NOT DISTINCT FROM {lit(pins[k])})")
        rows.append(f"    ('{k} owner definer volatile config', (SELECT p.prosecdef AND p.provolatile = 'v' AND pg_catalog.pg_get_userbyid(p.proowner) = 'postgres'"
                    f" AND p.proconfig = ARRAY['search_path=\"\"'] FROM pg_catalog.pg_proc p WHERE p.oid = {q}) IS TRUE)")
        for role in ('public', 'anon', 'authenticated', 'service_role'):
            want = 'true' if role == 'authenticated' else 'false'
            rows.append(f"    ('{k} execute {role}', has_function_privilege({lit(role)}, {q}, 'EXECUTE') = {want})")
    return rows


POST = f"""DO $post4295w1$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
{(',' + chr(10)).join(post_rows(POST_PINS))}
  ) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK {V} FAILED: %', bad;
  END IF;
END
$post4295w1$;
"""

FN_COMMENT = {
    'web_list_deals': '-- My deals list: the signed-in person\'s saved, confirmed, live deals (frame of list_deals). Caller check inside.\n',
    'web_get_deal': '-- One deal: details and people (frame of get_deal) and its checklists and todos (frame of get_deal_checklists).\n'
                    '-- Caller check inside.\n',
    'web_list_deal_messages': '-- The emails and texts on one deal (frame of list_deal_messages; review_state, hidden_from_export). Caller check inside.\n',
    'web_get_message': '-- One email or text in full, in parts (frame of get_message; labels per deal in message.deals). Caller check inside.\n',
}


def migration(stmts=None):
    s = stmts or STMTS
    return (HEADER + '\n' + PRE + '\n'
            + '-- ============================================================================ new: the web read wrappers (owner postgres)\n'
            + '\n'.join(FN_COMMENT[k] + s[k] for k in W) + '\n'
            + '-- ============================================================================ post-check\n' + POST)


MIGRATION = migration()
MIG_MD5 = md5(MIGRATION)

APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen.py; do not hand-edit) marker: pre4295w1\n"
         f"-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n"
         "-- Re-run: the pre-check refuses (the ledger row and the four functions are present).\n\n"
         + MIGRATION + "\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
         f"VALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

# ------------------------------------------------------------------------------------------------ rollback
RB_PRE = f"""DO $pre4295w1rb$
DECLARE bad text[] := '{{}}'; v text; r record;
BEGIN
  FOR r IN SELECT * FROM (VALUES
{pins_values({REGP[k]: POST_PINS[k] for k in W})}) x(fn, want) LOOP
    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.fn));
    IF v IS DISTINCT FROM r.want THEN
      bad := bad || (r.fn || ' is ' || coalesce(v, 'missing') || ', expected ' || r.want);
    END IF;
  END LOOP;
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}') THEN
    bad := bad || ('later version in the ledger: ' || (SELECT min(m.version) FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}'));
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4295w1rb$;
"""
RB_DROP = ''.join(f"DROP FUNCTION public.{k}({SIGS[k].split('(', 1)[1]};   /*RB:drop*/\n" for k in W)
RB_POST = f"""DO $post4295w1rb$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
""" + ',\n'.join([f"    ('{k} gone', pg_catalog.to_regprocedure({lit(REGP[k])}) IS NULL)" for k in W]
                 + [f"    ('{DEPS[s]} unchanged', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(s)})) IS NOT DISTINCT FROM {lit(v)})"
                    for s, v in DEP_PINS.items() if DEPS[s].startswith('_mcp_r_')]
                 + [f"    ('no ledger row', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}'))"]) + f"""
  ) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK ROLLBACK {V} FAILED: %', bad;
  END IF;
END
$post4295w1rb$;
"""
ROLLBACK = (f"-- rollback-{V}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
            f"-- Undoes {MIG}: drops the four web_ functions and deletes the ledger row. The readers are untouched.\n"
            "-- Budget rows the wrappers wrote (mcp_rate_counters, buckets web_read_min:/web_read_day:) stay; _mcp_bump prunes them\n"
            "-- after a day.\n"
            "-- Pre-check: the four bodies are the ones this migration wrote; no later version in the ledger. Else nothing changes.\n"
            "-- Deploy order: first a portal that no longer calls them (PR-2 pages fail closed to an error card).\n"
            "SET LOCAL lock_timeout = '3s';\n" + RB_PRE + '\n' + RB_DROP
            + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';\n\n" + RB_POST)

# ------------------------------------------------------------------------------------------------ read-only post-check
# Run after apply commits: the migration's own post-check rows, the exact grants (any grantee), the ten dependencies at
# their pins and the ledger row. ../backlog-4263-prod/postcheck-<V>.sql (generated from the migrations) covers the four
# functions too, but not the dependencies, and only reports a grant to a role other than the API roles and mcp_reader.
PC_P = f'{REL}/postcheck-{V}.sql'
fnproc = lambda sig: f"pg_catalog.to_regprocedure({lit(sig)})"
LEDGER_ROW = f"    ('ledger {V} present', EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}'))"


def exact_grants(sig, want):
    """the grants beside the owner's are exactly `want` (role:privilege); a NULL acl counts as its built-in default"""
    return (f"{fnproc(sig)} IS NOT NULL AND (SELECT coalesce(array_agg(g.x ORDER BY g.x COLLATE \"C\"), ARRAY[]::text[]) FROM (SELECT (CASE WHEN a.grantee = 0 THEN 'PUBLIC'"
            " ELSE pg_catalog.pg_get_userbyid(a.grantee)::text END) || ':' || a.privilege_type AS x FROM pg_catalog.pg_proc o"
            " CROSS JOIN LATERAL pg_catalog.aclexplode(coalesce(o.proacl, pg_catalog.acldefault('f', o.proowner))) a"
            f" WHERE o.oid = {fnproc(sig)} AND a.grantee <> o.proowner) g) = ARRAY[{', '.join(lit(w) for w in sorted(want))}]::text[]")


def dep_row(sig, pin):
    return (f"    ('dependency {sig.split('(')[0].removeprefix('public.')} body', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {fnproc(sig)})"
            f" IS NOT DISTINCT FROM {lit(pin)})")


POSTCHECK = (f"-- postcheck-{V}.sql (generated by {REL}/gen.py; do not hand-edit). Read-only; run right after apply-{V}.sql commits.\n"
             "-- One row. Pass: all_ok = true and failed = {}.\n"
             "SELECT bool_and(c.ok IS TRUE) AS all_ok,\n  count(*) AS checks,\n"
             "  coalesce(array_agg(c.k ORDER BY c.k) FILTER (WHERE c.ok IS NOT TRUE), ARRAY[]::text[]) AS failed\n"
             "FROM (VALUES\n"
             + ',\n'.join(post_rows(POST_PINS)
                          + [f"    ('{k} exact grants', {exact_grants(s, ['authenticated:EXECUTE'])})" for k, s in REGP.items()]
                          + [dep_row(s, v) for s, v in DEP_PINS.items()] + [LEDGER_ROW])
             + "\n) c(k, ok);\n")


def postcheck_problems(pc, mig):
    """the read-only file against the migration text: its own checks, its GRANT lines, its dependency pins, the ledger row"""
    bad = []
    code = '\n'.join(l for l in pc.split('\n') if not l.startswith('--'))
    bare = re.sub(r"'(?:[^']|'')*'", "''", code)
    if not code.startswith('SELECT ') or bare.count(';') != 1 or not bare.endswith(';\n'):
        bad.append('postcheck: not one SELECT statement')
    if re.search(r'\b(INSERT|UPDATE|DELETE|TRUNCATE|CREATE|ALTER|DROP|GRANT|REVOKE|DO|SET|CALL|LOCK|COPY|INTO|EXECUTE)\b', bare):
        bad.append('postcheck: not read-only')
    lines = [l.rstrip(',') for l in code.split('\n') if l.startswith("    ('")]
    own = mig.split('DO $post4295w1$')[1].split('(VALUES\n')[1].split('\n  ) c(k, ok)')[0].split('\n')
    want = [l.rstrip(',') for l in own]
    for fn, _ in re.findall(r'^REVOKE ALL ON FUNCTION (public\.\w+)(\([^)]*\)) FROM ', mig, re.M):
        roles = re.findall(r'^GRANT EXECUTE ON FUNCTION ' + re.escape(fn) + r'\([^)]*\) TO ([\w, ]+);$', mig, re.M)
        grants = [f'{r.strip()}:EXECUTE' for x in roles for r in x.split(',')]
        sig = next((s for s in REGP.values() if s.startswith(fn + '(')), fn)
        want.append(f"    ('{fn.removeprefix('public.')} exact grants', {exact_grants(sig, grants)})")
    pins = re.findall(r"^      \('(public\.[^']+)', '([0-9a-f]{32})'\)", mig.split('$pre4295w1$')[1], re.M)
    if len(pins) != len(DEPS):
        bad.append(f'postcheck: the migration pins {len(pins)} dependencies, not {len(DEPS)}')
    want += [dep_row(s, v) for s, v in pins] + [LEDGER_ROW]
    bad += [f'postcheck: lacks the check {w.strip()[:90]}' for w in want if w not in lines]
    bad += [f'postcheck: a check the migration does not back {l.strip()[:90]}' for l in lines if l not in want]
    if len(lines) != len(want) or len({re.match(r"    \('([^']+)'", l).group(1) for l in lines}) != len(lines):
        bad.append(f'postcheck: {len(lines)} checks, expected {len(want)}, each with its own name')
    return bad


# ------------------------------------------------------------------------------------------------ the harness
sys.path.insert(0, HERE)
import harness as H  # noqa: E402

FILES = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK, PC_P: POSTCHECK}


def all_files():
    out = dict(FILES)
    out.update(H.files(sys.modules[__name__]))
    return out


def stmt_in(mig, k):
    i = mig.index(f'CREATE OR REPLACE FUNCTION public.{k}(')
    j = mig.index('\n$fn$;\n', i) + 7
    tail = ''
    for line in mig[j:].split('\n'):
        if line.startswith('REVOKE ') or line.startswith('GRANT '):
            tail += line + '\n'
        else:
            break
    return mig[i:j] + tail


# versions of other lanes the README names (their files are on other branches)
OTHER_LANES = {'20261228100000', '20261229100000', '20261229110000', '20261230100000', '20261230110000'}


def version_problems(files):
    """one version everywhere: the migration's file name, the ledger insert, the rollback's delete and later-version rule, and
    no kit file naming a version that is neither V, a migration in this tree, nor a named lane (a renumber left half done)"""
    bad = []
    names = [f for f in os.listdir(MIGDIR) if f.endswith(f'_{NAME}.sql')]
    if names != [f'{V}_{NAME}.sql']:
        bad.append(f'version: migration files {names}, the kit is at {V}')
    ap, rb = files.get(f'{REL}/apply-{V}.sql', ''), files.get(f'{REL}/rollback-{V}.sql', '')
    for what, got in (('ledger insert', re.findall(r"^VALUES \('(\d{14})', '", ap, re.M)),
                      ('rollback delete', re.findall(r"^DELETE FROM supabase_migrations\.schema_migrations WHERE version = '(\d{14})';", rb, re.M)),
                      ('rollback later-version rule', re.findall(r"^  IF EXISTS \(SELECT 1 FROM supabase_migrations\.schema_migrations m WHERE m\.version > '(\d{14})'\) THEN", rb, re.M))):
        if got != [V]:
            bad.append(f'version: the {what} names {got}, not {V}')
    known = {f[:14] for f in os.listdir(MIGDIR)} | {V} | OTHER_LANES
    texts = {**{f'{REL}/{f}': rd(f'{REL}/{f}') for f in ('gen.py', 'harness.py', 'README.md')}, **files}
    for p, t in sorted(texts.items()):
        odd = sorted(set(re.findall(r'(?<!\d)20261[0-9]{9}(?!\d)', t)) - known)
        if odd:
            bad.append(f'version: {p} names {odd}, no migration in this tree')
    return bad


def static_problems(files):
    """text rules on the generated files (the migration, the rollback, the harness)"""
    bad = version_problems(files)
    mig, rb = files[MIG], files[f'{REL}/rollback-{V}.sql']
    if len(re.findall(r'^CREATE OR REPLACE FUNCTION ', mig, re.M)) != len(W):
        bad.append('migration: a function other than the four web_ wrappers')
    for k in W:
        try:
            g = stmt_in(mig, k)
        except ValueError:
            bad.append(f'{k}: missing')
            continue
        if g != STMTS[k] or md5(prosrc(g)) != POST_PINS[k]:
            bad.append(f'{k}: the statement in the migration is not the generated one')
        head = g.split('\n')[1]
        if head != "RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$":
            bad.append(f'{k}: not VOLATILE SECURITY DEFINER with an empty search_path')
        sig = SIGS[k]
        grants = [l for l in g.split('\n') if l.startswith('REVOKE ') or l.startswith('GRANT ')]
        if grants != [f"REVOKE ALL ON FUNCTION {sig} FROM PUBLIC, anon, authenticated, service_role;",
                      f"GRANT EXECUTE ON FUNCTION {sig} TO authenticated;"]:
            bad.append(f'{k}: grants are not REVOKE ALL from every API role, then EXECUTE to authenticated only')
        # the owner is the caller's own JWT: no claim set, no owner argument
        if 'request.jwt' in g or re.search(r'set_config\(\s*\'(request|role)', g):
            bad.append(f'{k}: sets a JWT claim (the owner must come from the caller\'s own JWT)')
        params = g.split('(', 1)[1].split(')', 1)[0]
        if re.search(r'(owner|user)', params):
            bad.append(f'{k}: a parameter names an owner or user')
        if 'v_uid uuid := auth.uid();' not in g:
            bad.append(f'{k}: the owner is not auth.uid()')
        # guards, in order, before the budget and the read
        try:
            order = [g.index(GUARD_SIGNED_IN), g.index(GUARD_SUPPORT), g.index(GUARD_ENTITLED), g.index(BAD_INPUT),
                     g.index(BUDGET), g.index(READ_ONLY), re.search(r'\n      v_\w+ := public\._mcp_r_', g).start(), g.index(READ_END), g.index(OUTCOME),
                     g.index(RETURN_OK)]
            if order != sorted(order):
                bad.append(f'{k}: the refusals, the budget and the read are not in order')
        except ValueError as e:
            bad.append(f'{k}: a guard or step is missing ({e})')
        if g.count('public._mcp_bump(') != 2 or 'web_read_min:' not in g or 'web_read_day:' not in g or 'call_user:' in g:
            bad.append(f'{k}: the budget is not the two web_ buckets')
        for word in ('INSERT ', 'UPDATE ', 'DELETE ', 'ALTER ', 'DROP ', '_mcp_enter', '_mcp_finish', 'mcp_message_reads'):
            if word in g:
                bad.append(f'{k}: writes or logs ({word.strip()})')
        for line in g.split('\n'):
            if "'ok', false" in line or ("_mcp_refuse(" in line and 'RETURN' in line and 'v_out' not in line and 'CASE' not in line
                                         and not re.search(r"_mcp_refuse\('[a-z_]+'\);", line)):
                bad.append(f'{k}: a refusal answers more than ok and error: {line.strip()[:80]}')
        # the reader frame goes back unchanged
        if g.count(RETURN_OK) != 1 or re.search(r"v_res\s*(-|#-)", g):
            bad.append(f'{k}: the reader frame is not returned unchanged')
    if "p_review IS NOT DISTINCT FROM 'linked_only'" not in STMTS['web_list_deal_messages'] or \
            "p_review IS NOT DISTINCT FROM 'linked_only'" not in mig:
        bad.append('web_list_deal_messages: needs-review messages are not listed by default')
    # files stay closed: the readers' last argument is the literal false (not true, not a switch, not a setting)
    for k in ('web_list_deal_messages', 'web_get_message'):
        g = stmt_in(mig, k) if f'CREATE OR REPLACE FUNCTION public.{k}(' in mig else ''
        reads = re.findall(r':= public\._mcp_r_(?:list_deal_messages|get_message)\((.*?)\);', g, re.S)
        if len(reads) != 1 or not re.search(r',\s*false$', reads[0]):
            bad.append(f'{k}: the reader is not called with p_files false')
    if len([l for l in mig.split('\n') if l.startswith('GRANT ')]) != len(W):
        bad.append('migration: a GRANT other than the four wrappers\'')
    if not mig.startswith('-- ====') or "\nSET LOCAL lock_timeout = '3s';\n" not in mig[:mig.index('DO $pre4295w1$')]:
        bad.append('migration: lock_timeout is not set before the first statement')
    if RB_DROP not in rb or rb.index('$pre4295w1rb$;') > rb.index(RB_DROP):
        bad.append('rollback: the drops do not come after the pre-check')
    bad += postcheck_problems(files[PC_P], mig)
    bad += H.static_problems(files, sys.modules[__name__])
    return bad


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'write'
    if cmd == 'write':
        files = all_files()
        for p, t in files.items():
            with open(os.path.join(REPO, p), 'w', encoding='utf-8') as f:
                f.write(t)
            print(f'wrote {p} ({md5(t)})')
        bad = static_problems(files)
        print('\n'.join(bad) if bad else 'static rules: OK')
        return 1 if bad else 0
    if cmd == 'check':
        files = all_files()
        bad = []
        for p, t in files.items():
            fp = os.path.join(REPO, p)
            if not os.path.exists(fp) or open(fp, encoding='utf-8').read() != t:
                bad.append(f'{p} differs from what gen.py writes')
        on_disk = sorted(f for f in os.listdir(HERE) if f.endswith('.sql'))
        extra = [f for f in on_disk if f'{REL}/{f}' not in files]
        if extra:
            bad.append(f'.sql files gen.py does not write: {extra}')
        bad += static_problems(files)
        print('\n'.join(bad) if bad else f'all generated files match; static rules OK ({len(files)} files)')
        return 1 if bad else 0
    if cmd == 'bodies':
        for k in W:
            print(f'{k:24} post {POST_PINS[k]}')
        for sig, v in DEP_PINS.items():
            print(f'{sig:80} dep {v} ({DEP_FILES[sig]})')
        print(f'migration file md5 {MIG_MD5}')
        return 0
    if cmd == 'footprint':
        print(H.footprint(sys.modules[__name__]))
        return 0
    if cmd == 'judge' and len(argv) in (3, 4):
        probs = H.judge(open(argv[2], encoding='utf-8').read(), sys.modules[__name__], argv[3] if len(argv) == 4 else None)
        print('\n'.join(probs) if probs else ('s0: structure OK' if len(argv) == 4 else
                                              'controls: OK (clean all PASS; every mutation unit red on its checks)'))
        return 1 if probs else 0
    if cmd == 'selftest':
        return H.selftest(sys.modules[__name__], green_ok='--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
