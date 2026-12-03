#!/usr/bin/env python3
"""BACKLOG-4263 sync 2.49, P9 follow-up (W): long whitespace runs in shown email text, read time only. Writes:

  supabase/migrations/20261123180000_backlog_4263_mcp_message_whitespace.sql
                                 lock_timeout first, a pg_catalog-only pre-check, two new helpers (_mcp_unjoin,
                                 _mcp_squeeze), the two readers of 20261123140000 re-created with the edits in EDITS,
                                 a post-check
  apply-20261123180000.sql       the migration text unchanged, then its ledger row (one call)
  rollback-20261123180000.sql    lock_timeout first, pre-check, the two reader statements of 20261123140000 extracted
                                 byte for byte, the two helpers dropped, the ledger row removed, a post-check
  catalog-facts.json             md5s of the bodies and of every generated file

The readers are not typed: both are extracted from the frozen 20261123140000 file (between its GRANT CREATE ON SCHEMA
and REVOKE CREATE ON SCHEMA lines) and edited by exact-string replacements, each of which must match exactly once in
its reader statement or this script stops. C16: the new reader text equals the old text with exactly those edits, and
the access-marker multiset (OWN/HIDE/LIVE/STATE/CONF/ENT/PERM/FILE) is unchanged.

Every regular-expression class is built here from chr(92) escapes, so the written SQL holds no raw invisible
character. Generated SQL is ASCII-only except U+2026, which occurs only where the 20261123140000 reader text carries it
(two per copy of the two readers); the check below counts it per file.

  python3 gen.py              write the files
  python3 gen.py check        regenerate in memory; exit 1 if any written file differs
  python3 gen.py selftest     the static checks (C16, ASCII) against mutated texts; each mutation must turn them red
"""
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4263-sync2-w'
VERSION, NAME = '20261123180000', 'backlog_4263_mcp_message_whitespace'
MIG_PATH = f'supabase/migrations/{VERSION}_{NAME}.sql'
OLD_VERSION = '20261123140000'
OLD_PATH = f'supabase/migrations/{OLD_VERSION}_backlog_4263_mcp_message_tools.sql'
OLD_FILE_MD5 = '0ca12e1e52d34001fe6ef644f17828d0'
OLD_LIST_MD5, OLD_GET_MD5 = 'edc8c35f58ec8c3e01d786083a107f61', 'c0b20b62a1b35b0661eebe9c19d717ba'
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
LIST_SIG = 'public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamp with time zone,uuid)'
GET_SIG = 'public._mcp_r_get_message(uuid,integer)'
UNJOIN_SIG, SQUEEZE_SIG = 'public._mcp_unjoin(text)', 'public._mcp_squeeze(text)'
ELLIPSIS = chr(0x2026)


def one(text, old, new, what):
    n = text.count(old)
    if n != 1:
        raise SystemExit(f'EDIT NOT APPLIED {what}: fragment matched {n} times: {old[:120]!r}')
    return text.replace(old, new)


def body(s):
    m = re.findall(r'AS \$fn\$(.*?)\$fn\$;', s, re.S)
    assert len(m) == 1, len(m)
    return m[0]


# ------------------------------------------------------------------------------------------------ the frozen 140000 text
OLD_MIG = rd(OLD_PATH)
assert md5(OLD_MIG) == OLD_FILE_MD5, ('the 20261123140000 file changed', md5(OLD_MIG))
GRANT_LINE, REVOKE_LINE = 'GRANT CREATE ON SCHEMA public TO mcp_reader;\n', 'REVOKE CREATE ON SCHEMA public FROM mcp_reader;\n'
assert OLD_MIG.count(GRANT_LINE) == 1 and OLD_MIG.count(REVOKE_LINE) == 1
OLD_BLOCK = OLD_MIG[OLD_MIG.index(GRANT_LINE):OLD_MIG.index(REVOKE_LINE) + len(REVOKE_LINE)]
_stmts = [m.group(1) for m in re.finditer(r'((?:--[^\n]*\n)*CREATE OR REPLACE FUNCTION public\.(?:_mcp_r_list_deal_messages|_mcp_r_get_message)\(.*?\$fn\$;\n(?:(?:REVOKE|GRANT)[^\n]*\n)*)', OLD_BLOCK, re.S)]
assert len(_stmts) == 2, len(_stmts)
OLD_LIST, OLD_GET = _stmts
assert 'public._mcp_r_list_deal_messages(' in OLD_LIST and 'public._mcp_r_get_message(' in OLD_GET
assert md5(body(OLD_LIST)) == OLD_LIST_MD5, md5(body(OLD_LIST))
assert md5(body(OLD_GET)) == OLD_GET_MD5, md5(body(OLD_GET))
assert OLD_LIST.endswith('TO postgres;\n') and OLD_GET.endswith('TO postgres;\n')
# the block is: grant line, SET ROLE, blank, list statement, blank, get statement, blank, RESET ROLE, revoke line
assert OLD_BLOCK == GRANT_LINE + 'SET ROLE mcp_reader;\n\n' + OLD_LIST + '\n' + OLD_GET + '\nRESET ROLE;\n' + REVOKE_LINE, 'block layout'
ELL_PER_READERS = OLD_LIST.count(ELLIPSIS) + OLD_GET.count(ELLIPSIS)
assert ELL_PER_READERS == 2 and OLD_MIG.count(ELLIPSIS) == 2
assert not [c for c in OLD_LIST + OLD_GET if ord(c) > 126 and c != ELLIPSIS]

# ------------------------------------------------------------------------------------------------ the rule (one source)
BS = chr(92)


def u(cp):
    return BS + 'u%04X' % cp


# H: tab, space, no-break space, ogham space, U+2000-U+200A, narrow no-break, medium mathematical, ideographic space
H = u(0x09) + u(0x20) + u(0xA0) + u(0x1680) + u(0x2000) + '-' + u(0x200A) + u(0x202F) + u(0x205F) + u(0x3000)
CRLF = BS + 'r' + BS + 'n'
J_CALL = "' || public._mcp_ign_kept() || '"
# step 1 (unjoin): kept joiners with H, a line break or the text edge on both sides join nothing
P_UNJOIN = "'(?:^|(?<=[" + H + CRLF + "]))[" + J_CALL + "]+(?=[" + H + CRLF + "]|$)'"
# step 2 (mid-line): a run of 16 or more H after a visible character on the same line
P_MID = "'(?<=[^" + H + CRLF + "])[" + H + "]{16,}'"
# step 3 (whole line): a run of 16 or more H that fills a line
P_LINE = "'(?:^|(?<=[" + CRLF + "]))[" + H + "]{16,}(?=[" + CRLF + "]|$)'"
# snippet: every run of H, line feed, carriage return, U+2028, U+2029, U+0085 becomes one space
P_COLLAPSE = "'[" + H + CRLF + u(0x2028) + u(0x2029) + u(0x85) + "]+'"
for _p in (P_UNJOIN, P_MID, P_LINE, P_COLLAPSE):
    assert all(32 <= ord(c) <= 126 for c in _p), _p

HELPERS = f"""-- ============================================================================ helpers (owner postgres; EXECUTE mcp_reader only)
-- H below: U+0009, U+0020, U+00A0, U+1680, U+2000-U+200A, U+202F, U+205F, U+3000 (written as regular-expression
-- escapes). Line breaks (LF, CR, U+2028, U+2029, U+0085) are not in H.
-- Step 1: the characters of _mcp_ign_kept() (joiners U+200C, U+200D, variation selectors U+FE00-U+FE0F) removed where
-- the run of them has H, a line break or the start or end of the text on both sides (they join nothing there).
CREATE OR REPLACE FUNCTION public._mcp_unjoin(p text)
RETURNS text LANGUAGE sql IMMUTABLE SECURITY INVOKER SET search_path = '' AS $fn$
  SELECT regexp_replace(p, {P_UNJOIN}, '', 'g')
$fn$;
REVOKE ALL ON FUNCTION public._mcp_unjoin(text) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public._mcp_unjoin(text) TO mcp_reader;

-- Step 1, then step 2: a run of 16 or more H that follows a visible character on the same line becomes one space; then
-- step 3: a run of 16 or more H that fills a whole line becomes one space. A run at the start of a line (or of the text)
-- followed by visible text is kept (indentation); runs of 15 or fewer are kept; line breaks are kept.
CREATE OR REPLACE FUNCTION public._mcp_squeeze(p text)
RETURNS text LANGUAGE sql IMMUTABLE SECURITY INVOKER SET search_path = '' AS $fn$
  SELECT regexp_replace(regexp_replace(public._mcp_unjoin(p), {P_MID}, ' ', 'g'), {P_LINE}, ' ', 'g')
$fn$;
REVOKE ALL ON FUNCTION public._mcp_squeeze(text) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public._mcp_squeeze(text) TO mcp_reader;
"""
UNJOIN_MD5 = md5(re.findall(r'_mcp_unjoin\(p text\)\n.*?AS \$fn\$(.*?)\$fn\$;', HELPERS, re.S)[0])
SQUEEZE_MD5 = md5(re.findall(r'_mcp_squeeze\(p text\)\n.*?AS \$fn\$(.*?)\$fn\$;', HELPERS, re.S)[0])

# ------------------------------------------------------------------------------------------------ the edits (C16's list)
SNIP_OLD = "          'snippet', public._mcp_clean(regexp_replace(left(m.body_text, 2000), '\\s+', ' ', 'g'), 300),\n"
SNIP_NEW = ("          'snippet', public._mcp_clean(btrim(regexp_replace(public._mcp_squeeze(public._mcp_strip(left(m.body_text, 2000))),\n"
            f"                       {P_COLLAPSE}, ' ', 'g'), ' '), 300),   /*SNIPPET:strip_first*/\n"
            )
# the flag of one listed row, on the whole stored body. Computed in the row object of CTE r, so only for the rows of m
# (ORDER BY ... LIMIT p_limit + 1); the subquery is reached only for an email with a body (CASE), and OFFSET 0 keeps
# the planner from pulling it up, so _mcp_strip runs once per such row.
FLAG_KEY = ("          'body_spaces_shortened', CASE WHEN m.body_text IS NULL THEN NULL   /*FLAG:null_body:list*/\n"
            "                                        WHEN m.channel_kind = 'email' THEN (SELECT public._mcp_unjoin(x.s) IS DISTINCT FROM public._mcp_squeeze(x.s)\n"
            "                                                                              FROM (SELECT public._mcp_strip(m.body_text) AS s OFFSET 0) x)   /*FLAG:whole_body*/\n"
            "                                        ELSE false END,   /*FLAG:list*/\n")
LIST_ABOUT_OLD = 'Use get_message for the full text.'
LIST_ABOUT_NEW = ('snippet: the start of the body with invisible characters removed and whitespace collapsed to single spaces. '
                  'body_spaces_shortened: see get_message. Use get_message for the full text.')
GET_ABOUT_OLD = 'body_text is the stored text with invisible characters removed; a long body comes in parts'
GET_ABOUT_NEW = ('body_text is the stored text with invisible characters removed; in emails, long runs of spaces are shortened '
                 '(body_spaces_shortened); a long body comes in parts')
STRIP_LINE = "  v_text := public._mcp_strip(m.body_text);                                                    /*BODY:strip*/\n"
SQUEEZE_LINES = ("  v_short := CASE WHEN v_text IS NULL THEN NULL ELSE false END;                                 /*FLAG:null_body:get*/\n"
                 "  IF v_text IS NOT NULL AND m.channel_kind = 'email' THEN                                       /*BODY:squeeze_email*/\n"
                 "    v_sq := public._mcp_squeeze(v_text);\n"
                 "    v_short := public._mcp_unjoin(v_text) IS DISTINCT FROM v_sq;                                /*FLAG:get*/\n"
                 "    v_text := v_sq;\n"
                 "  END IF;\n")
LIST_EDITS = [
    ('L1 body marker', 'AS $fn$\n/*BODY:4263-T*/\n', 'AS $fn$\n/*BODY:4263-W*/\n'),
    ('L2 snippet: strip, squeeze, collapse, trim; then _mcp_clean (was: collapse, then _mcp_clean)', SNIP_OLD, SNIP_NEW),
    ('L3 flag of each row, on the whole stored body (emails only, rows of the page bound only)', SNIP_NEW, SNIP_NEW + FLAG_KEY),
    ('L4 frame v 2', "      'kind', 'keepr.list_deal_messages',\n      'v', 1,\n", "      'kind', 'keepr.list_deal_messages',\n      'v', 2,\n"),
    ('L5 about: snippet and flag', LIST_ABOUT_OLD, LIST_ABOUT_NEW),
]
GET_EDITS = [
    ('G1 body marker', 'AS $fn$\n/*BODY:4263-T*/\n', 'AS $fn$\n/*BODY:4263-W*/\n'),
    ('G2 two variables', '  v_text   text;\n', '  v_text   text;\n  v_sq     text;\n  v_short  boolean;\n'),
    ('G3 emails: body squeezed, flag set; texts: strip only', STRIP_LINE, STRIP_LINE + SQUEEZE_LINES),
    ('G4 frame v 2', "    'kind', 'keepr.get_message',\n    'v', 1,\n", "    'kind', 'keepr.get_message',\n    'v', 2,\n"),
    ('G5 about: body', GET_ABOUT_OLD, GET_ABOUT_NEW),
    ('G6 flag in message', "      'body_cut_at_source', m.body_truncated),\n",
     "      'body_cut_at_source', m.body_truncated,\n      'body_spaces_shortened', v_short),\n"),
]


def apply_edits(stmt, edits, what):
    for name, o_, n_ in edits:
        stmt = one(stmt, o_, n_, f'{what} {name}')
    return stmt


NEW_LIST = apply_edits(OLD_LIST, LIST_EDITS, 'list')
NEW_GET = apply_edits(OLD_GET, GET_EDITS, 'get')
NEW_LIST_MD5, NEW_GET_MD5 = md5(body(NEW_LIST)), md5(body(NEW_GET))
NEW_BLOCK = GRANT_LINE + 'SET ROLE mcp_reader;\n\n' + NEW_LIST + '\n' + NEW_GET + '\nRESET ROLE;\n' + REVOKE_LINE
ACCESS_MARKER = re.compile(r'/\*(?:OWN|HIDE|LIVE|STATE|CONF|ENT|PERM|FILE):[^*]*\*/')


def markers(s):
    return sorted(ACCESS_MARKER.findall(s))


# ------------------------------------------------------------------------------------------------ the migration
FN_FACTS = """(SELECT md5(p.prosrc) = '{md5}' AND p.prosecdef = {secdef} AND p.provolatile = '{vol}'
                    AND array_to_string(p.proconfig, ',') = 'search_path=""' AND p.proowner = '{owner}'::regrole::oid
                    AND (SELECT array_agg(DISTINCT a.grantee::regrole::text ORDER BY a.grantee::regrole::text) FROM pg_catalog.aclexplode(p.proacl) a
                          WHERE a.privilege_type = 'EXECUTE') = ARRAY['mcp_reader', 'postgres']
                    AND NOT EXISTS (SELECT 1 FROM pg_catalog.aclexplode(p.proacl) a WHERE a.grantee = 0)
               FROM pg_catalog.pg_proc p WHERE p.oid = '{sig}'::regprocedure)"""


def facts(sig, m, owner, secdef, vol):
    return FN_FACTS.format(sig=sig, md5=m, owner=owner, secdef=secdef, vol=vol)


MIG = f"""-- ============================================================================
-- Migration: shown email text, long whitespace runs (BACKLOG-4263 sync 2.49, P9 follow-up W)
--
-- New:
--   helper    _mcp_unjoin(text), _mcp_squeeze(text) (owner postgres, IMMUTABLE, empty search_path, EXECUTE mcp_reader
--             only). _mcp_squeeze: kept joiners with whitespace, a line break or the text edge on both sides removed
--             (_mcp_unjoin), then a run of 16 or more spaces, tabs or other horizontal space characters becomes one space
--             when it follows a visible character on the same line or fills a whole line. Line breaks, indentation
--             (a run at the start of a line followed by text) and runs of 15 or fewer are kept.
-- Replaced (re-created from the 20261123140000 text; owner mcp_reader, STABLE, SECURITY DEFINER, empty search_path,
--   EXECUTE postgres, as before): _mcp_r_list_deal_messages, _mcp_r_get_message. Their edits (and nothing else):
--   - get_message: the body of an email is _mcp_squeeze(_mcp_strip(body)); a text's body is _mcp_strip(body) as
--     before. Parts are counted on that text and join back to it.
--   - list_deal_messages: the snippet is the first 2000 characters, _mcp_strip, then _mcp_squeeze, then every run of
--     whitespace or line breaks one space, trimmed, then _mcp_clean (before: whitespace collapsed first).
--   - body_spaces_shortened, on every listed row and on the opened message: null when the stored body is null; for
--     an email, true when _mcp_squeeze changed the text by more than step 1 (on the whole stored body, also in the
--     list); otherwise false (always false for a text).
--   - frames v 2 (the key above added); the about texts name the snippet and the flag; body markers 4263-W.
-- Unchanged: stored rows, _mcp_strip and every other helper, the tools (mcp_list_deal_messages, mcp_get_message) and
--   their read log, body_cut_at_source, the 90000-byte limit.
-- Locks: CREATE OR REPLACE FUNCTION locks the four functions' pg_proc rows until commit; no table is locked.
--   lock_timeout 3s is the first statement: if a lock is not obtained within 3 seconds the migration fails and nothing
--   is applied.
-- Pre-check (catalogue only): both readers at the 20261123140000 bodies (list md5 {OLD_LIST_MD5}, get md5
--   {OLD_GET_MD5}) or both already at this file's bodies (list md5 {NEW_LIST_MD5}, get md5
--   {NEW_GET_MD5}); _mcp_strip, _mcp_ign_kept and _mcp_clean present. Otherwise nothing is applied.
-- Deploy order: the portal that accepts message frames v 1 and v 2 first, then this migration. Rolling back: this
--   migration first (rollback below), then the portal.
-- Re-runnable: CREATE OR REPLACE.
-- Rollback: {REL}/rollback-{VERSION}.sql (puts back both 20261123140000 reader bodies, drops the two helpers).
-- ============================================================================

SET LOCAL lock_timeout = '3s';

DO $pre4263w$
DECLARE v_list text; v_get text;
BEGIN
  SELECT md5(p.prosrc) INTO v_list FROM pg_catalog.pg_proc p WHERE p.oid = to_regprocedure('{LIST_SIG}');
  SELECT md5(p.prosrc) INTO v_get FROM pg_catalog.pg_proc p WHERE p.oid = to_regprocedure('{GET_SIG}');
  IF NOT ((v_list = '{OLD_LIST_MD5}' AND v_get = '{OLD_GET_MD5}')
          OR (v_list = '{NEW_LIST_MD5}' AND v_get = '{NEW_GET_MD5}'))
     OR to_regprocedure('public._mcp_strip(text)') IS NULL OR to_regprocedure('public._mcp_ign_kept()') IS NULL
     OR to_regprocedure('public._mcp_clean(text,integer)') IS NULL THEN
    RAISE EXCEPTION 'BACKLOG-4263 W: the readers are not at the expected bodies (list md5 %, get md5 %)', coalesce(v_list, 'missing'), coalesce(v_get, 'missing');
  END IF;
END
$pre4263w$;

{HELPERS}
-- ============================================================================ readers (owner mcp_reader)
{NEW_BLOCK}
-- Post-check: bodies, owners, volatility, SECURITY DEFINER, search_path and EXECUTE grants of the four functions;
-- mcp_reader holds no CREATE on schema public.
DO $post4263w$
DECLARE v jsonb;
BEGIN
  SELECT jsonb_build_object(
    'list', {facts(LIST_SIG, NEW_LIST_MD5, 'mcp_reader', 'true', 's')},
    'get', {facts(GET_SIG, NEW_GET_MD5, 'mcp_reader', 'true', 's')},
    'unjoin', {facts(UNJOIN_SIG, UNJOIN_MD5, 'postgres', 'false', 'i')},
    'squeeze', {facts(SQUEEZE_SIG, SQUEEZE_MD5, 'postgres', 'false', 'i')},
    'reader_create', has_schema_privilege('mcp_reader', 'public', 'CREATE')) INTO v;
  IF (v ->> 'list')::boolean IS NOT TRUE OR (v ->> 'get')::boolean IS NOT TRUE OR (v ->> 'unjoin')::boolean IS NOT TRUE
     OR (v ->> 'squeeze')::boolean IS NOT TRUE OR (v ->> 'reader_create')::boolean IS NOT FALSE THEN
    RAISE EXCEPTION 'BACKLOG-4263 W: post-check failed: %', v;
  END IF;
END
$post4263w$;
"""

APPLY = f"""-- apply-{VERSION}.sql (generated by {REL}/gen.py; do not hand-edit)
-- Migration: {MIG_PATH}  file md5 {md5(MIG)}
-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call. If the apply tool
-- writes the ledger row itself, remove the INSERT below.
-- Re-run: the migration text is re-runnable; the INSERT is not. When the ledger row already exists the INSERT fails
-- (duplicate version) and the whole call rolls back, so nothing changes.
-- Then run supabase/tests/backlog-4263-prod/postcheck-{VERSION}.sql (read-only; it requires this ledger row).

{MIG}
INSERT INTO supabase_migrations.schema_migrations (version, name, statements)
VALUES ('{VERSION}', '{NAME}', ARRAY[]::text[]);
"""

ROLLBACK = f"""-- rollback-{VERSION}.sql (generated by {REL}/gen.py; do not hand-edit)
-- Undoes {MIG_PATH}: puts back the _mcp_r_list_deal_messages and _mcp_r_get_message
-- statements of {OLD_PATH} byte for byte (created as mcp_reader, their REVOKE and GRANT
-- as written there; body md5 {OLD_LIST_MD5} and {OLD_GET_MD5}), drops _mcp_unjoin and _mcp_squeeze,
-- and removes the ledger row. One transaction; RAISEs (nothing changed) unless the pre-check and the post-check hold.
-- Order: run this BEFORE rollback-{OLD_VERSION}.sql (backlog-4263-sync2-t), whose pre-check requires the readers at the
-- {OLD_VERSION} bodies. Database first, then the portal.
-- Locks: CREATE OR REPLACE / DROP FUNCTION lock the four functions' pg_proc rows; the DELETE locks one ledger row; all
-- until commit. lock_timeout 3s is set before the first statement.
SET LOCAL lock_timeout = '3s';
DO $pre4263wr$
DECLARE v_list text; v_get text;
BEGIN
  SELECT md5(p.prosrc) INTO v_list FROM pg_catalog.pg_proc p WHERE p.oid = to_regprocedure('{LIST_SIG}');
  SELECT md5(p.prosrc) INTO v_get FROM pg_catalog.pg_proc p WHERE p.oid = to_regprocedure('{GET_SIG}');
  IF v_list IS DISTINCT FROM '{NEW_LIST_MD5}' OR v_get IS DISTINCT FROM '{NEW_GET_MD5}' THEN
    RAISE EXCEPTION 'ROLLBACK {VERSION}: the readers are not at the bodies {VERSION} wrote (list md5 %, get md5 %)', coalesce(v_list, 'missing'), coalesce(v_get, 'missing');
  END IF;
END
$pre4263wr$;

{OLD_BLOCK}
DROP FUNCTION public._mcp_squeeze(text);
DROP FUNCTION public._mcp_unjoin(text);
DELETE FROM supabase_migrations.schema_migrations WHERE version = '{VERSION}';

DO $post4263wr$
DECLARE v jsonb;
BEGIN
  SELECT jsonb_build_object(
    'list', {facts(LIST_SIG, OLD_LIST_MD5, 'mcp_reader', 'true', 's')},
    'get', {facts(GET_SIG, OLD_GET_MD5, 'mcp_reader', 'true', 's')},
    'helpers', (SELECT count(*) FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname IN ('_mcp_unjoin', '_mcp_squeeze')),
    'reader_create', has_schema_privilege('mcp_reader', 'public', 'CREATE'),
    'ledger', (SELECT count(*) FROM supabase_migrations.schema_migrations WHERE version = '{VERSION}')) INTO v;
  IF (v ->> 'list')::boolean IS NOT TRUE OR (v ->> 'get')::boolean IS NOT TRUE OR (v ->> 'helpers')::int IS DISTINCT FROM 0
     OR (v ->> 'reader_create')::boolean IS NOT FALSE OR (v ->> 'ledger')::int IS DISTINCT FROM 0 THEN
    RAISE EXCEPTION 'ROLLBACK POST-CHECK {VERSION} FAILED, nothing changed: %', v;
  END IF;
END
$post4263wr$;
"""


# ------------------------------------------------------------------------------------------------ static checks
def static_problems(mig, rollback, apply_):
    """C16 and the file rules, on the texts given. Returns a list of problems ([] = green)."""
    p = []
    if mig.count(NEW_BLOCK) != 1:
        p.append('C16: the migration does not hold the derived reader block exactly once')
    blk = mig[mig.find(GRANT_LINE):mig.find(REVOKE_LINE) + len(REVOKE_LINE)] if GRANT_LINE in mig and REVOKE_LINE in mig else ''
    if blk != NEW_BLOCK:
        p.append('C16: the reader block in the migration differs from the 20261123140000 block with the listed edits')
    if markers(blk) != markers(OLD_BLOCK):
        p.append(f'C16: access markers differ ({len(markers(blk))} vs {len(markers(OLD_BLOCK))})')
    if mig.count(GRANT_LINE) != 1 or mig.count(REVOKE_LINE) != 1:
        p.append('the migration must grant and revoke CREATE once each')
    if [m.group(1) for m in re.finditer(r'CREATE (?:OR REPLACE )?FUNCTION public\.(\w+)\(', mig)] != ['_mcp_unjoin', '_mcp_squeeze', '_mcp_r_list_deal_messages', '_mcp_r_get_message']:
        p.append('the migration creates other functions than the two helpers and the two readers')
    if not re.search(r"\A(?:--[^\n]*\n|\n)*SET LOCAL lock_timeout = '3s';\n", mig):
        p.append('lock_timeout is not the first statement of the migration')
    if not re.search(r"\A(?:--[^\n]*\n|\n)*SET LOCAL lock_timeout = '3s';\n", rollback):
        p.append('lock_timeout is not the first statement of the rollback')
    if re.search(r'DROP |CREATE TABLE|ALTER |CREATE POLICY|TO PUBLIC|TO authenticated|TO service_role|TO anon|cron\.|net\.|vault\.|INSERT |UPDATE |DELETE ', mig):
        p.append('the migration holds a statement kind it must not')
    for sig in ('public._mcp_unjoin(text)', 'public._mcp_squeeze(text)'):
        if mig.count(f'REVOKE ALL ON FUNCTION {sig} FROM PUBLIC, anon, authenticated, service_role;\nGRANT EXECUTE ON FUNCTION {sig} TO mcp_reader;\n') != 1:
            p.append(f'{sig}: REVOKE from PUBLIC, anon, authenticated, service_role then GRANT to mcp_reader only, once')
    pre = re.findall(r'DO \$pre4263w\$.*?\$pre4263w\$;', mig, re.S)
    if len(pre) != 1 or f"(v_list = '{OLD_LIST_MD5}' AND v_get = '{OLD_GET_MD5}')" not in pre[0] \
            or f"(v_list = '{NEW_LIST_MD5}' AND v_get = '{NEW_GET_MD5}')" not in pre[0]:
        p.append('the pre-check does not accept exactly the 20261123140000 reader md5s or this file\'s')
    if rollback.count(OLD_BLOCK) != 1:
        p.append('the rollback does not hold the 20261123140000 reader block byte for byte')
    if apply_.split(mig) != [apply_[:apply_.find(mig)], f"\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\nVALUES ('{VERSION}', '{NAME}', ARRAY[]::text[]);\n"]:
        p.append('the apply file is not: comments, the migration once, the ledger INSERT')
    for name, t in (('migration', mig), ('rollback', rollback), ('apply', apply_)):
        bad = sorted({hex(ord(c)) for c in t if ord(c) > 126 and c != ELLIPSIS} | {hex(ord(c)) for c in t if ord(c) < 32 and c not in '\n'})
        if bad:
            p.append(f'{name}: characters outside printable ASCII: {bad}')
        if t.count(ELLIPSIS) != ELL_PER_READERS:
            p.append(f'{name}: U+2026 count {t.count(ELLIPSIS)}, expected {ELL_PER_READERS} (the reader text of {OLD_VERSION} only)')
    return p


PROBLEMS = static_problems(MIG, ROLLBACK, APPLY)
if PROBLEMS:
    raise SystemExit('STATIC CHECKS RED:\n' + '\n'.join(PROBLEMS))
assert md5(body(NEW_LIST)) != OLD_LIST_MD5 and md5(body(NEW_GET)) != OLD_GET_MD5

FACTS = {'migration': MIG_PATH, 'migration_md5': md5(MIG), 'old_migration': OLD_PATH, 'old_migration_md5': OLD_FILE_MD5,
         'list': LIST_SIG, 'get': GET_SIG,
         'list_md5_before': OLD_LIST_MD5, 'list_md5_after': NEW_LIST_MD5, 'get_md5_before': OLD_GET_MD5, 'get_md5_after': NEW_GET_MD5,
         'unjoin_md5': UNJOIN_MD5, 'squeeze_md5': SQUEEZE_MD5, 'access_markers': len(markers(OLD_BLOCK)),
         'edits': [e[0] for e in LIST_EDITS] + [e[0] for e in GET_EDITS],
         'apply_md5': md5(APPLY), 'rollback_md5': md5(ROLLBACK)}
OUTS = {MIG_PATH: MIG, f'{REL}/apply-{VERSION}.sql': APPLY, f'{REL}/rollback-{VERSION}.sql': ROLLBACK}
FACTS['files'] = {k: md5(v) for k, v in OUTS.items()}
OUTS[f'{REL}/catalog-facts.json'] = json.dumps(FACTS, indent=2) + '\n'


def selftest():
    """each mutation of a written text must turn the static checks red"""
    cases = [
        ('C16: an access predicate dropped from get', 'mig', '   WHERE x.id = p_message_id AND x.owner_user_id = v_uid /*OWN:gm_msg*/\n', '   WHERE x.id = p_message_id\n'),
        ('C16: a reader edit beyond the list (texts squeezed too)', 'mig', "  IF v_text IS NOT NULL AND m.channel_kind = 'email' THEN", '  IF v_text IS NOT NULL THEN'),
        ('C16: a predicate weakened but its marker kept', 'mig', 'AND d.is_confirmed /*CONF:gm_deal*/', 'AND true /*CONF:gm_deal*/'),
        ('helper granted to PUBLIC', 'mig', 'GRANT EXECUTE ON FUNCTION public._mcp_squeeze(text) TO mcp_reader;\n', 'GRANT EXECUTE ON FUNCTION public._mcp_squeeze(text) TO mcp_reader, PUBLIC;\n'),
        ('helper REVOKE missing', 'mig', 'REVOKE ALL ON FUNCTION public._mcp_unjoin(text) FROM PUBLIC, anon, authenticated, service_role;\n', ''),
        ('raw invisible character in the migration', 'mig', u(0x200A), chr(0x200A)),
        ('pre-check without the 140000 md5s', 'mig', f"(v_list = '{OLD_LIST_MD5}' AND v_get = '{OLD_GET_MD5}')", "(false)"),
        ('rollback restores a retyped body (one character)', 'rb', 'The body, subject, senders', 'The body, subject,  senders'),
        ('rollback: ellipsis dropped', 'rb', ELLIPSIS, '...'),
        ('apply: INSERT removed', 'ap', "INSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n", ''),
        ('lock_timeout not first in the rollback', 'rb', "SET LOCAL lock_timeout = '3s';\nDO $pre4263wr$", "DO $x$ BEGIN END $x$;\nSET LOCAL lock_timeout = '3s';\nDO $pre4263wr$"),
    ]
    fails = 0
    base = static_problems(MIG, ROLLBACK, APPLY)
    print(('ok   ' if not base else 'FAIL ') + f'unmutated texts green ({len(base)} problems)')
    fails += 1 if base else 0
    for name, which, o_, n_ in cases:
        texts = {'mig': MIG, 'rb': ROLLBACK, 'ap': APPLY}
        t = texts[which]
        c = t.count(o_)
        if c < 1:
            print(f'FAIL MUTATION NOT APPLIED {name}: fragment matched {c} times')
            fails += 1
            continue
        texts[which] = t.replace(o_, n_, 1)
        if which == 'mig':
            texts['ap'] = APPLY.replace(MIG, texts['mig'])
        print(f'MUTATION APPLIED {name}')
        pr = static_problems(texts['mig'], texts['rb'], texts['ap'])
        ok = bool(pr)
        fails += 0 if ok else 1
        print(('ok   red: ' if ok else 'FAIL stayed green: ') + name + (f' -> {pr[0]}' if pr else ''))
    print('selftest: OK' if fails == 0 else f'selftest: {fails} FAILED')
    return 1 if fails else 0


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[:1] == ['check']:
        bad = [k for k, v in OUTS.items() if not os.path.exists(os.path.join(REPO, k)) or open(os.path.join(REPO, k), encoding='utf-8').read() != v]
        print('differs: ' + ', '.join(bad) if bad else 'all generated files match')
        sys.exit(1 if bad else 0)
    if a[:1] == ['selftest']:
        sys.exit(selftest())
    for k, v in OUTS.items():
        with open(os.path.join(REPO, k), 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(v)
    print(json.dumps(FACTS, indent=1))
