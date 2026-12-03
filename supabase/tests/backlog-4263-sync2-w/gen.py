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
  python3 gen.py selftest     the static checks (C16, ASCII), the stage rules and the mutants partition against mutated
                              texts; each mutation must turn them red; then the reporter and the verdict on canned outputs
  python3 gen.py report <out> <mode>         one call's output (modes: fixtures, structure, controls, mutants-1 ...
                                             mutants-4, cap; 'mutants' is refused, the stage is split)
  python3 gen.py verdict <out>...            the mutants stage over all its parts' outputs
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

# Not applicable after 20261203100000 (declared): every stage file's guard gains ONE refusal once the ledger holds
# that version (the message layout replaced what these stages test). M1_HUNK is the only difference from the files as
# they ran; selftest proves new bytes minus the hunk = OLD_MD5.
M1_VERSION = '20261203100000'
M1_MARKER = 'H4263W_LATER'
M1_HUNK = (f"  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{M1_VERSION}') THEN\n"
           f"    RAISE EXCEPTION '{M1_MARKER} %', jsonb_build_object('later_version', '{M1_VERSION}');\n  END IF;\n")
# md5 of each stage file at d36c2966c (its run record for the files that ran), before the guard refusal was added
M1_OLD_MD5 = {
    "harness-w-bound-probe.sql": "2ce44d673bfb3bfbb07b2ef1ed8473a7",
    "harness-w-cap.sql": "eabf8224a0c5e03597eb0a24aadeacce",
    "harness-w-controls.sql": "73e4a7db27786b091a08549ab35e9730",
    "harness-w-fixtures.sql": "16b5e6ab25bc86de9bb3f3aee0706146",
    "harness-w-mutants-1.sql": "5eb4392408c10bd6ae079112e07754a2",
    "harness-w-mutants-2.sql": "b9c0c70cad70fdf714928aeade6666b0",
    "harness-w-mutants-3.sql": "839ed455a053e10e33263acd6a36632d",
    "harness-w-mutants-4.sql": "55ff577ed86313255fa0d644d002550f",
    "harness-w-structure.sql": "26789a58e9291915cd958abf75a8bc9f",
}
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
LIST_ABOUT_OLD = 'Use get_message for the full text.'
LIST_ABOUT_NEW = ('snippet: the start of the body with invisible characters removed and whitespace collapsed to single spaces. '
                  'Use get_message for the full text.')
GET_ABOUT_OLD = 'body_text is the stored text with invisible characters removed; a long body comes in parts'
GET_ABOUT_NEW = 'body_text is the stored text with invisible characters removed; see body_spaces_shortened; a long body comes in parts'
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
    ('L5\' about: the snippet', LIST_ABOUT_OLD, LIST_ABOUT_NEW),
]
GET_EDITS = [
    ('G1 body marker', 'AS $fn$\n/*BODY:4263-T*/\n', 'AS $fn$\n/*BODY:4263-W*/\n'),
    ('G2 two variables', '  v_text   text;\n', '  v_text   text;\n  v_sq     text;\n  v_short  boolean;\n'),
    ('G3 emails: body squeezed, flag set; texts: strip only', STRIP_LINE, STRIP_LINE + SQUEEZE_LINES),
    ('G4 frame v 2', "    'kind', 'keepr.get_message',\n    'v', 1,\n", "    'kind', 'keepr.get_message',\n    'v', 2,\n"),
    ('G5\' about: names body_spaces_shortened', GET_ABOUT_OLD, GET_ABOUT_NEW),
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
--   - get_message only: body_spaces_shortened on the message: null when the stored body is null; for an email, true
--     when _mcp_squeeze changed the text by more than step 1; otherwise false (always false for a text). List rows
--     carry no such key.
--   - get_message frame v 2 (the key above added); list_deal_messages frame stays v 1 (same keys); the about texts
--     name the snippet (list) and the key (get); body markers 4263-W.
-- Unchanged: stored rows, _mcp_strip and every other helper, the tools (mcp_list_deal_messages, mcp_get_message) and
--   their read log, body_cut_at_source, the 90000-byte limit.
-- Locks: CREATE OR REPLACE FUNCTION locks the four functions' pg_proc rows until commit; no table is locked.
--   lock_timeout 3s is the first statement: if a lock is not obtained within 3 seconds the migration fails and nothing
--   is applied.
-- Pre-check (catalogue only): both readers at the 20261123140000 bodies (list md5 {OLD_LIST_MD5}, get md5
--   {OLD_GET_MD5}) or both already at this file's bodies (list md5 {NEW_LIST_MD5}, get md5
--   {NEW_GET_MD5}); _mcp_strip, _mcp_ign_kept and _mcp_clean present. Otherwise nothing is applied.
-- Deploy order: the portal that accepts get_message frames v 1 and v 2 first, then this migration. Rolling back: this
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

# ================================================================================================ the harness
# Staged rolled-back calls (each ends in its result RAISE, so nothing persists). Expected values come from model.py
# (character loops written from the plan, not from the patterns above). Fixture rows are invented; results carry
# keys, booleans, counts, SQLSTATEs, md5s and milliseconds of the fixture's own rows only.
import importlib.util as _ilu  # noqa: E402

_ms = _ilu.spec_from_file_location('model4263w', os.path.join(HERE, 'model.py'))
M = _ilu.module_from_spec(_ms)
_ms.loader.exec_module(M)
_cs0 = _ilu.spec_from_file_location('call_shape4263w', os.path.join(HERE, '..', 'backlog-4263-sync2-t', 'call_shape.py'))
call_shape = _ilu.module_from_spec(_cs0)
_cs0.loader.exec_module(call_shape)
LIB ={n: rd(f'{REL}/lib/{n}.sql') for n in ('fixtures', 'controls', 'cap')}
HELPERS_T_PATH = 'supabase/tests/backlog-4263-sync2-t/lib/helpers.sql'
HELPERS_T = rd(HELPERS_T_PATH)
POSTCHECK_PATH = f'supabase/tests/backlog-4263-prod/postcheck-{VERSION}.sql'
POSTCHECK = rd(POSTCHECK_PATH)
GUARD_B = "md5(u.id::text) = '53a385187695375e2e8695625a20a77a'"  # the reserved test account (same marker as backlog-4263-sync2-t)
SIGS = {'list': LIST_SIG, 'get': GET_SIG, 'squeeze': SQUEEZE_SIG, 'unjoin': UNJOIN_SIG,
        'wlist': 'public.mcp_list_deal_messages(text,bytea,text,text,text,text,integer,text)',
        'wget': 'public.mcp_get_message(text,bytea,text,text,integer)'}


def dq(s, tag):
    assert tag not in s, tag
    return tag + s + tag


def lit(s):
    """an SQL expression for s: printable ASCII runs quoted, every other character chr(n), runs of one character
    longer than 8 as repeat(); so the harness text holds no raw invisible character"""
    if s is None:
        return 'NULL'
    out, i = [], 0
    while i < len(s):
        k = i
        while k < len(s) and s[k] == s[i]:
            k += 1
        ch, n = s[i], k - i
        e = ("'" + ch.replace("'", "''") + "'") if 0x20 <= ord(ch) <= 0x7E else 'chr(%d)' % ord(ch)
        out.append(f'repeat({e}, {n})' if n > 8 else ' || '.join([e] * n))
        i = k
    return '(' + ' || '.join(out) + ')' if out else "''"


# ------------------------------------------------------------------------------------------------ fixture messages
U = chr
NB, TAB = U(0xA0), '\t'
SWEEP_RUNS = [' ' * 15, ' ' * 16, NB * 15, NB * 16, TAB * 15, TAB * 16, U(0x3000) * 15, U(0x3000) * 16, U(0x2007) * 15, U(0x2007) * 16,
              (' ' + NB + TAB + U(0x2007)) * 4, '  ']
FX = [  # key, channel, subject, body (all invented)
    ('w_p1', 'email', 'Plain subject', 'First sentence.' + (' ' + U(0xAD) + ' ' + U(0x34F)) * 138 + 'More text.'),
    ('w_r2', 'email', 'Joiner padding', 'First sentence.' + (' ' + U(0x200C)) * 100 + ' More text.'),
    ('w_two', 'email', 'Two joiners', 'First sentence.' + (' ' + U(0x200C) + U(0x200D)) * 50 + ' More text.'),
    ('w_p4', 'email', 'Wide spaces', 'First sentence.' + U(0x2007) * 40 + 'More text.'),
    ('w_clean', 'email', 'Clean', 'Hello there.\nSecond line.  Two spaces.\n    Indented four.'),
    ('w_emoji', 'email', 'Joiners', 'a' + U(0x200C) + 'b ' + U(0x1F469) + U(0x200D) + U(0x1F4BB) + ' c' + U(0xFE0F) + ' 1' + U(0xFE0F) + U(0x20E3)),
    ('w_nobody', 'email', 'No body', None),
    ('w_txt', 'text', None, 'Hi' + (' ' + U(0xAD)) * 50 + ' there,' + ' ' * 30 + 'more\r\n' + ' ' * 20 + '\r\nend'),
    ('w_txt_nobody', 'text', None, None),
    ('w_crlf', 'email', 'Line breaks', 'Line1\r\n' + ' ' * 20 + '\r\nLine2\n' + ' ' * 20 + 'indented\na' + ' ' * 20 + '\r\nb\n\n' + U(0x200C) + '\nc'),
    ('w_lfblank', 'email', 'Blank lines', 'Line1\n' + ' ' * 20 + '\n\n\nLine2'),
    ('w_indent', 'email', 'Indent', U(0x200C) + ' ' * 20 + 'x\n' + ' ' * 20 + 'y\n' + TAB * 20 + 'z'),
    ('w_orphan', 'email', 'Orphan', 'a ' + U(0x200C) + ' b'),
    ('w_late', 'email', 'Late padding', 'x' * 2100 + ' ' * 40 + 'end'),
    ('w_sweep', 'email', 'Sweep', '\n'.join('a' + r + 'b' for r in SWEEP_RUNS)),
    ('w_big', 'email', 'Big', 'a' * 59990 + ' ' * 100 + 'b' * 30000 + ' ' * 70000 + 'c' * 10),
    ('w_cut', 'email', 'Cut', 'Cut body.' + ' ' * 30 + 'tail'),
    ('w_subj', 'email', 'Sub' + ' ' * 40 + 'ject', 'Body.'),
]
BD = {f[0]: f[3] for f in FX}
EXP = {}
for _k, _ch, _subj, _b in FX:
    _sh = M.shown(_b, _ch)
    EXP[_k] = {'channel': _ch, 'body_md5': None if _b is None else md5(_b), 'shown_md5': None if _sh is None else md5(_sh),
               'shown_len': None if _sh is None else len(_sh), 'flag': json.dumps(M.flag(_b, _ch)), 'snip_pre': M.snippet_pre(_b),
               'parts': M.parts(_sh) if _sh else 1}
# hand-read expectations (the plan's stated outcomes), checked against the model
assert M.shown(BD['w_p1'], 'email') == 'First sentence. More text.' and M.longest_h(M.strip(BD['w_p1'])) == 276
for _k in ('w_r2', 'w_two', 'w_p4'):
    assert M.shown(BD[_k], 'email') == 'First sentence. More text.', _k
assert EXP['w_big']['parts'] == 2 and M.parts(M.strip(BD['w_big'])) == 3
assert M.shown(BD['w_orphan'], 'email') == 'a  b' and EXP['w_orphan']['flag'] == 'false'
assert EXP['w_late']['flag'] == 'true' and M.flag(BD['w_late'][:2000], 'email') is False
assert M.shown(BD['w_indent'], 'email') == ' ' * 20 + 'x\n' + ' ' * 20 + 'y\n' + TAB * 20 + 'z'
assert M.shown(BD['w_crlf'], 'email') == 'Line1\r\n \r\nLine2\n' + ' ' * 20 + 'indented\na \r\nb\n\n\nc'
assert M.shown(BD['w_lfblank'], 'email') == 'Line1\n \n\n\nLine2'
assert M.longest_h(M.shown(BD['w_txt'], 'text')) == 51 and EXP['w_txt']['flag'] == 'false' and EXP['w_txt_nobody']['flag'] == 'null'
assert M.shown(BD['w_sweep'], 'email').split('\n') == ['a' + r + 'b' if len(r) < 16 else 'a b' for r in SWEEP_RUNS]
assert M.shown(BD['w_emoji'], 'email') == BD['w_emoji']
MESSAGE_ROWS = ',\n    '.join(
    f"pg_temp.mrow({lit(k)}, {lit(ch)}, {lit(s)}, {lit(b)}, "
    f"'{{\"from\":\"Sender <sender@example.test>\",\"to\":[\"me@example.test\"]}}', '2026-04-{i + 1:02d}T10:00:00.000Z', NULL, NULL, false, 't-{k}')"
    for i, (k, ch, s, b) in enumerate(FX))
EXPECTED_ROWS = ',\n  '.join(
    f"({lit(k)}, {lit(e['channel'])}, {lit(e['body_md5'])}, {lit(e['shown_md5'])}, {e['shown_len'] if e['shown_len'] is not None else 'NULL'}, "
    f"{lit(e['flag'])}, {lit(e['snip_pre'])}, {e['parts']})" for k, e in EXP.items())
FIXTURES_SQL = LIB['fixtures'].replace('@@EXPECTED_ROWS@@', EXPECTED_ROWS).replace('@@MESSAGE_ROWS@@', MESSAGE_ROWS)
assert '@@' not in FIXTURES_SQL and FIXTURES_SQL.count('pg_temp.mrow(') == len(FX)

# ------------------------------------------------------------------------------------------------ controls and mutants
CONTROLS = ['c01_padded_emails', 'c02_clean_and_joiners', 'c03_no_body_flag_null', 'c04_texts_unchanged', 'c05_snippets', 'c06_line_breaks',
            'c07_indentation', 'c08_parts', 'c09_threshold_sweep', 'c10_frames', 'c11_read_log', 'c12_orphan_joiner_only',
            'c13_padding_after_2000', 'c14_cut_at_source', 'c15_subject_unchanged', 'c16_catalogue', 'c17_too_large']
for _c in CONTROLS + ['c18_list_time_at_cap', 'c_old_frames']:
    assert (LIB['controls'] + LIB['cap']).count(f'CREATE FUNCTION pg_temp.{_c}()') == 1, _c


def create_only(s):
    return re.search(r'(CREATE OR REPLACE FUNCTION .*?\$fn\$;)', s, re.S).group(1)


STMT = {'list': create_only(NEW_LIST), 'get': create_only(NEW_GET),
        'squeeze': re.search(r'(CREATE OR REPLACE FUNCTION public\._mcp_squeeze.*?\$fn\$;)', HELPERS, re.S).group(1),
        'unjoin': re.search(r'(CREATE OR REPLACE FUNCTION public\._mcp_unjoin.*?\$fn\$;)', HELPERS, re.S).group(1),
        'wlist': re.search(r'(CREATE OR REPLACE FUNCTION public\.mcp_list_deal_messages\(.*?\$fn\$;)', OLD_MIG, re.S).group(1),
        'wget': re.search(r'(CREATE OR REPLACE FUNCTION public\.mcp_get_message\(.*?\$fn\$;)', OLD_MIG, re.S).group(1)}
_CR, _LF = BS + 'r', BS + 'n'
LOG_LIST = STMT['wlist'][STMT['wlist'].index('    INSERT INTO public.mcp_message_reads'):STMT['wlist'].index('/*LOG:list*/') + len('/*LOG:list*/')]
LOG_GET = STMT['wget'][STMT['wget'].index('    INSERT INTO public.mcp_message_reads'):STMT['wget'].index('/*LOG:get*/') + len('/*LOG:get*/')]
# part 1's whole-body list flag, verbatim (the cost c18 guards against)
PART1_LIST_FLAG = ("          'body_spaces_shortened', CASE WHEN m.body_text IS NULL THEN NULL   /*FLAG:null_body:list*/\n"
                   "                                        WHEN m.channel_kind = 'email' THEN (SELECT public._mcp_unjoin(x.s) IS DISTINCT FROM public._mcp_squeeze(x.s)\n"
                   "                                                                              FROM (SELECT public._mcp_strip(m.body_text) AS s OFFSET 0) x)   /*FLAG:whole_body*/\n"
                   "                                        ELSE false END,   /*FLAG:list*/\n")
FN_MUTANTS = [  # id, [(statement, old, new, count)], primary controls
    ('W1_list_read_log_insert_dropped', [('wlist', LOG_LIST, '    NULL;', 1)], ['c11_read_log']),
    ('W2_get_read_log_insert_dropped', [('wget', LOG_GET, '    NULL;', 1)], ['c11_read_log']),
    ('W3_list_too_large_limit_900000', [('wlist', 'octet_length(v_res::text) > 90000', 'octet_length(v_res::text) > 900000', 1)], ['c17_too_large']),
    ('W4_get_too_large_limit_900000', [('wget', 'octet_length(v_res::text) > 90000', 'octet_length(v_res::text) > 900000', 1)], ['c17_too_large']),
    ('X01_collapse_includes_line_breaks', [('squeeze', '[' + H + ']{16,}', '[' + H + _CR + _LF + ']{16,}', 2)], ['c06_line_breaks']),
    ('X02_texts_squeezed_too', [('get', "  IF v_text IS NOT NULL AND m.channel_kind = 'email' THEN", '  IF v_text IS NOT NULL THEN', 1)], ['c04_texts_unchanged']),
    ('X03_snippet_collapse_before_strip', [('list', SNIP_NEW, SNIP_OLD, 1)], ['c05_snippets']),
    ('X04_flag_always_false', [('get', '    v_short := public._mcp_unjoin(v_text) IS DISTINCT FROM v_sq;', '    v_short := false;', 1)], ['c01_padded_emails']),
    ('X05_no_body_false', [('get', 'v_short := CASE WHEN v_text IS NULL THEN NULL ELSE false END;', 'v_short := false;', 1)], ['c03_no_body_flag_null']),
    ('X06_parts_on_unsqueezed_text', [('get', '    v_text := v_sq;\n', '', 1), ('get', '        v_body := v_body || v_b;\n', '        v_body := v_body || public._mcp_squeeze(v_b);\n', 1)],
     ['c08_parts']),
    ('X07_get_v_left_at_1', [('get', "    'v', 2,\n", "    'v', 1,\n", 1)], ['c10_frames']),
    ('X09_flag_section2_definition', [('get', 'public._mcp_unjoin(v_text) IS DISTINCT FROM v_sq', 'v_text IS DISTINCT FROM v_sq', 1)], ['c12_orphan_joiner_only']),
    ('X11_channel_test_before_null', [('get', 'v_short := CASE WHEN v_text IS NULL THEN NULL ELSE false END;',
                                       "v_short := CASE WHEN m.channel_kind <> 'email' THEN false WHEN v_text IS NULL THEN NULL ELSE false END;", 1)],
     ['c03_no_body_flag_null']),
    ('X12_line_start_exception_dropped', [('squeeze', "'(?<=[^" + H + _CR + _LF + "])[", "'[", 1)], ['c07_indentation']),
    ('X13_unjoin_without_anchors', [('unjoin', "(?:^|(?<=[" + H + _CR + _LF + "]))", "(?<=[" + H + _CR + _LF + "])", 1),
                                    ('unjoin', "]+(?=[" + H + _CR + _LF + "]|$)", "]+(?=[" + H + _CR + _LF + "])", 1)], ['c07_indentation']),
    ('X14_squeeze_before_strip', [('get', '    v_sq := public._mcp_squeeze(v_text);', '    v_sq := public._mcp_strip(public._mcp_squeeze(m.body_text));', 1)],
     ['c01_padded_emails']),
    ('X15_threshold_15', [('squeeze', ']{16,}', ']{15,}', 2)], ['c09_threshold_sweep']),
    ('X16_threshold_17', [('squeeze', ']{16,}', ']{17,}', 2)], ['c09_threshold_sweep']),
    ('X17_wide_spaces_not_in_H', [('squeeze', BS + 'u2000-' + BS + 'u200A', '', 3)], ['c09_threshold_sweep']),
    ('X18_cr_in_H', [('squeeze', '[' + H + ']{16,}', '[' + H + _CR + ']{16,}', 2)], ['c06_line_breaks']),
    ('X19_subject_squeezed', [('list', "'subject', public._mcp_clean(left(m.subject, 2000), 300),",
                               "'subject', public._mcp_clean(public._mcp_squeeze(left(m.subject, 2000)), 300),", 1)], ['c15_subject_unchanged']),
    ('X21_joiners_removed_unconditionally', [('unjoin', "(?:^|(?<=[" + H + _CR + _LF + "]))[" + J_CALL + "]+(?=[" + H + _CR + _LF + "]|$)", "[" + J_CALL + "]+", 1)],
     ['c02_clean_and_joiners']),
    ('X22_flag_always_true', [('get', '    v_short := public._mcp_unjoin(v_text) IS DISTINCT FROM v_sq;', '    v_short := true;', 1)],
     ['c02_clean_and_joiners', 'c12_orphan_joiner_only']),
    ('X23_cut_at_source_constant', [('get', "      'body_cut_at_source', m.body_truncated,\n", "      'body_cut_at_source', false,\n", 1)], ['c14_cut_at_source']),
    ('X24_no_unjoin', [('unjoin', "SELECT regexp_replace(p, ", "SELECT p WHERE true OR '' = regexp_replace(p, ", 1)], ['c01_padded_emails']),
    ('X25_unjoin_single_joiner_only', [('unjoin', "]+(?=[" + H + _CR + _LF + "]|$)", "](?=[" + H + _CR + _LF + "]|$)", 1)], ['c01_padded_emails']),
    ('X26_flag_kept_on_list', [('list', "/*SNIPPET:strip_first*/\n", "/*SNIPPET:strip_first*/\n          'body_spaces_shortened', false,\n", 1)], ['c10_frames']),
    ('X27_list_v_2', [('list', "      'kind', 'keepr.list_deal_messages',\n      'v', 1,\n", "      'kind', 'keepr.list_deal_messages',\n      'v', 2,\n", 1)], ['c10_frames']),
]
CAP_MUTANTS = [('X28_whole_body_list_flag_readded', [('list', "/*SNIPPET:strip_first*/\n", "/*SNIPPET:strip_first*/\n" + PART1_LIST_FLAG, 1)],
                ['c18_list_time_at_cap'])]
GET_Q = GET_SIG.replace('(uuid,integer)', '(uuid, integer)')
DDL_MUTANTS = [  # id, sql, run as the reader's owner, proof, primary controls
    ('X08_helper_granted_to_public', 'GRANT EXECUTE ON FUNCTION public._mcp_squeeze(text) TO PUBLIC', False,
     "EXISTS (SELECT 1 FROM pg_catalog.aclexplode((SELECT p.proacl FROM pg_catalog.pg_proc p WHERE p.oid = 'public._mcp_squeeze(text)'::regprocedure)) a WHERE a.grantee = 0)",
     ['c16_catalogue']),
    ('X20_reader_security_invoker', f'ALTER FUNCTION {GET_Q} SECURITY INVOKER', True,
     f"(SELECT NOT p.prosecdef FROM pg_catalog.pg_proc p WHERE p.oid = '{GET_SIG}'::regprocedure)", ['c16_catalogue']),
]
NEG = ('N01_noop', 'SELECT 1', DDL_MUTANTS[0][3])
NOT_APPLIED_ERROR = 'MUTATION NOT APPLIED IN DB'
WANT, PRIMARY, SHOW = {}, {}, []


def fn_mutant(i, mid, reps, prim):
    st = {}
    for key, o, n, c in reps:
        t = st.get(key, STMT[key])
        if t.count(o) != c:
            raise SystemExit(f'MUTATION NOT APPLIED {mid}: fragment matched {t.count(o)} times (want {c}): {o[:100]!r}')
        st[key] = t.replace(o, n)
    ex, proofs = '', []
    for key, text in st.items():
        assert text != STMT[key]
        b = body(text)
        inst = f"PERFORM pg_temp.as_reader({dq(text, f'$m{i}{key}$')});" if key in ('list', 'get') else f"EXECUTE {dq(text, f'$m{i}{key}$')};"
        ex += f'    {inst}\n'
        proofs.append(f"(SELECT md5(prosrc)::text FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('{SIGS[key]}')) = '{md5(b)}'")
        first = next((l for l in text.splitlines() if l not in STMT[key].splitlines()), '(a line removed)')
        SHOW.append(f'MUTATION APPLIED {mid} [{key}] mutated body md5 {md5(b)}; first mutated line: {first.strip()[:140]}')
    WANT[mid], PRIMARY[mid] = 'red', prim
    return mid, ex, ' AND '.join(proofs), prim


MUTS = [fn_mutant(i, *m) for i, m in enumerate(FN_MUTANTS)]
for mid, sql, as_owner, proof, prim in DDL_MUTANTS:
    SHOW.append(f'MUTATION APPLIED {mid} (ddl): {sql}')
    WANT[mid], PRIMARY[mid] = 'red', prim
    MUTS.append((mid, f"    {'PERFORM pg_temp.as_reader(' + dq(sql, '$d$') + ')' if as_owner else 'EXECUTE ' + dq(sql, '$d$')};\n", proof, prim))
WANT[NEG[0]], PRIMARY[NEG[0]] = 'not_applied', []
MUTS.append((NEG[0], f"    EXECUTE {dq(NEG[1], '$d$')};\n", NEG[2], []))
SHOW.append(f'NEGATIVE CONTROL {NEG[0]}: applies {NEG[1]!r}; its proof must read false')
CAPMUTS = [fn_mutant(100 + i, *m) for i, m in enumerate(CAP_MUTANTS)]
assert all(c in CONTROLS for m in MUTS for c in m[3]) and len({m[0] for m in MUTS + CAPMUTS}) == len(MUTS) + len(CAPMUTS)


def run_controls(names, var):
    return ''.join(f"""    BEGIN
      res := pg_temp.{c}();
      RAISE EXCEPTION 'undo-case';
    EXCEPTION WHEN OTHERS THEN
      IF SQLERRM <> 'undo-case' THEN res := 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300); END IF;
    END;
    {var} := {var} || jsonb_build_object('{c}', left(res, 600));
""" for c in names)


def mut_block(mid, ex, proof, prim, under, timed=False):
    """timed (the mutants parts only): the mutant's record also carries 'ms', from before it is installed to after its
    controls and its undo"""
    t0 = '    t_m := clock_timestamp();\n' if timed else ''
    ms_ = ", 'ms', round(extract(epoch FROM clock_timestamp() - t_m) * 1000)::int" if timed else ''
    blk = f"""  -- {mid}
  BEGIN
{t0}    o := '{{}}';
    applied := NULL;
{ex}    applied := {proof};
    IF applied IS NOT TRUE THEN RAISE EXCEPTION '{NOT_APPLIED_ERROR}'; END IF;
{run_controls(under, 'o')}    RAISE EXCEPTION 'undo-mutant';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-mutant' THEN o := o || jsonb_build_object('error', SQLERRM); END IF;
  END;
  PERFORM pg_temp.rec('mutant:{mid}', o || jsonb_build_object('applied', applied, 'want', '{WANT[mid]}'{ms_}));
  IF pg_temp.w_fp() IS DISTINCT FROM (SELECT v #>> '{{}}' FROM pg_temp.t_out WHERE k = 'baseline_fp') THEN RAISE EXCEPTION 'MUTANT NOT RESTORED {mid}'; END IF;
"""
    if not timed:
        return blk
    # the parts: once the call has run CUT_AFTER_S (now() is the start of the call's one transaction), no further mutant
    # runs; each one left is recorded not_run and the call goes on to its rollback file and its RAISE (CUT, not judged)
    return f"""  IF NOT cut AND clock_timestamp() - now() > interval '{CUT_AFTER_S} seconds' THEN   /*CUT:check*/
    cut := true;
    PERFORM pg_temp.rec('cut', jsonb_build_object('before', '{mid}', 'elapsed_ms', round(extract(epoch FROM clock_timestamp() - now()) * 1000)::int));
  END IF;
  IF cut THEN
    PERFORM pg_temp.rec('mutant:{mid}', jsonb_build_object('not_run', true, 'want', '{WANT[mid]}'));
  ELSE
{blk}  END IF;
"""


# ------------------------------------------------------------------------------------------------ stage texts
FN_SNAP = """SELECT p.oid::regprocedure::text AS sig, md5(p.prosrc)::text AS src_md5, coalesce(p.proacl::text, 'acl:default') AS acl,
         coalesce(array_to_string(p.proconfig, ','), '')::text AS config, p.prosecdef AS secdef, pg_catalog.pg_get_userbyid(p.proowner)::text AS owner,
         p.provolatile::text AS vol FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace"""
SNAP_FP = f"(SELECT md5(string_agg(concat_ws(':', a.sig, a.src_md5, a.acl, a.config, a.secdef::text, a.owner, a.vol), '|' ORDER BY a.sig)) FROM ({FN_SNAP}) a)"
LEDGER = f"(SELECT count(*) FROM supabase_migrations.schema_migrations WHERE version = '{VERSION}')"
STATE_CHECK = f"""DO $state4263w$
BEGIN
  IF (SELECT md5(prosrc)::text FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('{LIST_SIG}')) IS DISTINCT FROM '{OLD_LIST_MD5}'
     OR (SELECT md5(prosrc)::text FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('{GET_SIG}')) IS DISTINCT FROM '{OLD_GET_MD5}'
     OR to_regprocedure('{UNJOIN_SIG}') IS NOT NULL OR to_regprocedure('{SQUEEZE_SIG}') IS NOT NULL
     OR {LEDGER} <> 0
     OR NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations WHERE version = '20261123170000') THEN
    RAISE EXCEPTION 'harness-w: the database is not at the state this harness needs (20261123170000 applied, {VERSION} not)';
  END IF;
END
$state4263w$;
"""


# The cap stage is for the dry-run database only (coordinator ruling): its guard refuses the hosted test database by
# that database's marker (written split, so a marker substitution for a dry run cannot reach it) and requires the
# dry-run database's own marker. The hosted-bound stages keep the test database guard.
NAS_MARKER = "md5(u.id::text) = 'bbde4ef0aae0710f8ce0c22454224882'"  # the dry-run database's marker row


def refuse_hosted(label):
    return ("  IF EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = ('53a38518' || '7695375e2e8695625a20a77a')) THEN   /*REFUSE:hosted*/\n"
            f"    RAISE EXCEPTION '{label} refuses to run: the hosted test database (its marker is present); this stage is for the dry-run database only';\n"
            "  END IF;\n")


REFUSE_HOSTED = refuse_hosted('harness-w-cap')
REFUSE_HOSTED_PARTS = refuse_hosted('harness-w-mutants')
HOSTED_BODY_MAX = 200000   # characters: the largest fixture body any hosted-bound stage may write
# The mutants parts are DRY-RUN DATABASE ONLY (their guard refuses the hosted test database, as the cap stage's does).
# Their bound is error-level: SET LOCAL statement_timeout STMT_BOUND_S, set once before the state check, so a statement
# that runs past it is cancelled with SQLSTATE 57014 (an ordinary error: the call rolls back and the error is the
# answer). No session-ending limit (transaction_timeout, idle_*_session_timeout) is set in any file of this folder.
# Before each mutant the part checks the time since the call began and, past CUT_AFTER_S, runs no further mutant but
# still ends in its RAISE, with the ms recorded so far and a 'cut' record (reported CUT, not judged).
STMT_BOUND_S, CUT_AFTER_S = 25, 22
BOUND_LINE = f"SET LOCAL statement_timeout = '{STMT_BOUND_S}s';\n"
SESSION_ENDING = re.compile(r'(?i)\b(transaction_timeout|idle_in_transaction_session_timeout|idle_session_timeout|pg_terminate_backend)\b')
NAS_ONLY_LABEL = {'harness-w-cap.sql': 'harness-w-cap'}   # the parts are added below


def bound_values(t):
    """[(statement start, statement_timeout in force in seconds or None)] for every top-level statement of t that is not
    itself a SET of statement_timeout (call_shape's split: comments, literals and dollar-quoted bodies are skipped)"""
    out, cur = [], None
    for st in call_shape.statements(t):
        m = re.match(r"(?is)^SET\s+LOCAL\s+statement_timeout\s*=\s*'(\d+)s'$", st.strip())
        if m:
            cur = int(m.group(1))
            continue
        out.append((st[:40], cur))
    return out


WAL_START = """DO $wal0_4263w$
BEGIN
  BEGIN
    PERFORM pg_temp.rec('wal_start', to_jsonb(pg_current_wal_insert_lsn()::text));
  EXCEPTION WHEN OTHERS THEN
    PERFORM pg_temp.rec('wal_start', 'null'::jsonb);
  END;
END $wal0_4263w$;
"""
# report only (no control on it): WAL this call wrote from after the guard and the helpers to just before its RAISE
WAL_END = """DO $wal1_4263w$
BEGIN
  BEGIN
    PERFORM pg_temp.rec('wal_bytes', to_jsonb(pg_wal_lsn_diff(pg_current_wal_insert_lsn(),
                                                            ((SELECT v #>> '{}' FROM pg_temp.t_out WHERE k = 'wal_start'))::pg_lsn)));
  EXCEPTION WHEN OTHERS THEN
    PERFORM pg_temp.rec('wal_bytes', to_jsonb('ERROR ' || SQLSTATE));
  END;
END $wal1_4263w$;
"""


def head(name, what, nas_only=False, wal=False, bound=False, label='harness-w-cap'):
    marker = (refuse_hosted(label) + f"""  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {NAS_MARKER}) THEN
    RAISE EXCEPTION '{label} refuses to run: DRY-RUN DATABASE ONLY (dry-run database marker absent)';
  END IF;
""") if nas_only else f"""  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {GUARD_B}) THEN
    RAISE EXCEPTION 'harness-w refuses to run: TEST DATABASE ONLY (test database marker absent)';
  END IF;
"""
    return f"""-- {name} (generated by {REL}/gen.py; do not hand-edit)
-- TEST DATABASE ONLY. This file ends in a rollback and must never be run on production.
-- BACKLOG-4263 W ({VERSION}): {what}
-- Needs the release order through 20261123170000 applied and {VERSION} NOT applied (readers at the 20261123140000
-- bodies). ONE call that ends in RAISE, so nothing persists. Every row it writes is its own invented fixture's; it
-- reads, counts and reports no other row. Afterwards: select extensions.pg_stat_statements_reset().
-- statement_timeout 240s, lock_timeout 3s. Locks until the call ends: the fixture rows it writes; the ONE mcp_settings
-- row and the ONE cloud_release_switches row (UPDATEd for this call); the pg_proc rows of the functions it re-creates.
DO $guard4263w$
DECLARE n bigint := 0;
BEGIN
  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
  END IF;
  IF n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100 THEN
    RAISE EXCEPTION 'harness-w refuses to run: TEST DATABASE ONLY (production tracker rows present)';
  END IF;
{marker}{M1_HUNK}END
$guard4263w$;
SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '240s';
{BOUND_LINE if bound else ''}{STATE_CHECK}{HELPERS_T}{WAL_START if wal else ''}DO $t0_4263w$ BEGIN PERFORM pg_temp.rec('t_fixture_start', to_jsonb(clock_timestamp())); END $t0_4263w$;
{FIXTURES_SQL}DO $t1_4263w$ BEGIN PERFORM pg_temp.rec('t_fixture_end', to_jsonb(clock_timestamp())); END $t1_4263w$;
"""


_pc = re.sub(r'(?m)^--[^\n]*\n', '', POSTCHECK).strip().rstrip(';')
APPLY_STEP = f"""-- ================================================================ apply (the apply file, verbatim), then the production post-check
CREATE TEMP TABLE w_before ON COMMIT DROP AS {FN_SNAP};
{APPLY}DO $applied4263w$
DECLARE r record;
BEGIN
  PERFORM pg_temp.rec('t_applied', to_jsonb(clock_timestamp()));
  PERFORM pg_temp.rec('apply', jsonb_build_object(
    'list_md5', (SELECT md5(prosrc)::text FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('{LIST_SIG}')),
    'get_md5', (SELECT md5(prosrc)::text FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('{GET_SIG}')),
    'helpers', (SELECT count(*) FROM pg_catalog.pg_proc p WHERE p.oid IN (to_regprocedure('{UNJOIN_SIG}'), to_regprocedure('{SQUEEZE_SIG}'))),
    'ledger', {LEDGER}));
  BEGIN
    EXECUTE {dq(_pc, '$pcq$')} INTO r;
    PERFORM pg_temp.rec('postcheck', to_jsonb(r.postcheck));
  EXCEPTION WHEN OTHERS THEN
    PERFORM pg_temp.rec('postcheck', to_jsonb('ERROR ' || SQLSTATE));
  END;
END
$applied4263w$;
"""
STATE_REC = lambda tag: f"""DO $st{tag}$
BEGIN
  PERFORM pg_temp.rec('state_{tag}', jsonb_build_object(
    'list_md5', (SELECT md5(prosrc)::text FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('{LIST_SIG}')),
    'get_md5', (SELECT md5(prosrc)::text FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('{GET_SIG}')),
    'readers_same_as_before_apply', (SELECT bool_and(a.acl = b.acl AND a.config = b.config AND a.secdef = b.secdef AND a.owner = b.owner AND a.vol = b.vol)
                                       FROM ({FN_SNAP}) a JOIN pg_temp.w_before b ON b.sig = a.sig
                                      WHERE a.sig IN ('{LIST_SIG}'::regprocedure::text, '{GET_SIG}'::regprocedure::text)),
    'helpers', (SELECT count(*) FROM pg_catalog.pg_proc p WHERE p.oid IN (to_regprocedure('{UNJOIN_SIG}'), to_regprocedure('{SQUEEZE_SIG}'))),
    'ledger', {LEDGER},
    'reader_create', has_schema_privilege('mcp_reader', 'public', 'CREATE')));
END $st{tag}$;
"""
ROLLBACK_STEP = lambda tag: f"""DO $rb{tag}$
BEGIN
  BEGIN
    EXECUTE {dq(ROLLBACK, '$rbq$')};
    PERFORM pg_temp.rec('rollback_{tag}', to_jsonb('ok'::text));
  EXCEPTION WHEN OTHERS THEN
    PERFORM pg_temp.rec('rollback_{tag}', to_jsonb('ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 600)));
  END;
END $rb{tag}$;
"""
def CONTROLS_BLOCK(tag, names, muts, under, timed=False):
    t_decl = ' t_m timestamptz; cut boolean := false;' if timed else ''
    return f"""DO $cb{tag}$
DECLARE res text; base jsonb := '{{}}'; o jsonb; applied boolean;{t_decl}
BEGIN
  PERFORM pg_temp.rec('t_{tag}_start', to_jsonb(clock_timestamp()));
{run_controls(names, 'base')}  PERFORM pg_temp.rec('controls_{tag}', base);
  PERFORM pg_temp.rec('baseline_fp', to_jsonb(pg_temp.w_fp()));
{''.join(mut_block(*m, under, timed=timed) for m in muts)}  PERFORM pg_temp.rec('fp_end', to_jsonb(pg_temp.w_fp()));
  PERFORM pg_temp.rec('t_{tag}_end', to_jsonb(clock_timestamp()));
END $cb{tag}$;
"""
APPLY_NO_INSERT = APPLY.replace(f"\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\nVALUES ('{VERSION}', '{NAME}', ARRAY[]::text[]);\n", '\n')
assert APPLY_NO_INSERT != APPLY
RB_MUTANTS = [  # id, old, new, count, want: red = the rollback raises (its post-check, or a refusal), nothing changed;
    #             harmless = it completes and the 140000 state holds (CREATE OR REPLACE keeps the ACL).
    # Not here: a restore without SET ROLE, and a reader dropped and re-created as postgres. Both run statements under
    # the wrong role by design, which the roles gate (../backlog-4263-sync2-t/roles.py, every statement of every file)
    # rightly rejects; both were run once in dry runs before this folder existed (refused 42501 / post-check red).
    ('R1_one_character_in_restored_get_body', 'The body, subject, senders', 'The body, subject,  senders', 1, 'red'),
    ('R3_restored_without_security_definer', "RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = '' AS $fn$\n/*BODY:4263-T*/\nDECLARE\n  v_uid    uuid := auth.uid();\n  v_st     jsonb;\n  v_hide   boolean;\n  v_active uuid;\n  m ",
     "RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path = '' AS $fn$\n/*BODY:4263-T*/\nDECLARE\n  v_uid    uuid := auth.uid();\n  v_st     jsonb;\n  v_hide   boolean;\n  v_active uuid;\n  m ", 1, 'red'),
    ('R4_reader_revoke_grant_lines_skipped', 'REVOKE ALL ON FUNCTION public._mcp_r_get_message(uuid, integer) FROM PUBLIC, anon, authenticated, service_role;\nGRANT EXECUTE ON FUNCTION public._mcp_r_get_message(uuid, integer) TO postgres;\n', '', 1, 'harmless'),
    ('R6_helper_not_dropped', 'DROP FUNCTION public._mcp_unjoin(text);\n', '', 1, 'red'),
    ('R7_grant_to_anon_after_restore', 'RESET ROLE;\nREVOKE CREATE ON SCHEMA public FROM mcp_reader;\n', 'GRANT EXECUTE ON FUNCTION public._mcp_r_get_message(uuid, integer) TO anon;\nRESET ROLE;\nREVOKE CREATE ON SCHEMA public FROM mcp_reader;\n', 1, 'red'),
]
_rb_blocks = ''
for _i, (_rid, _o, _n, _c, _want) in enumerate(RB_MUTANTS):
    if ROLLBACK.count(_o) != _c:
        raise SystemExit(f'MUTATION NOT APPLIED {_rid}: fragment matched {ROLLBACK.count(_o)} times')
    _mt = ROLLBACK.replace(_o, _n)
    SHOW.append(f'MUTATION APPLIED {_rid} [rollback] want {_want}')
    _rb_blocks += f"""  BEGIN
    rb := jsonb_build_object('outcome', 'not run');
    EXECUTE {dq(_mt, f'$rbm{_i}$')};
    rb := jsonb_build_object('outcome', 'completed', 'state_140000', {SNAP_FP} = (SELECT v #>> '{{}}' FROM pg_temp.t_out WHERE k = 'fp_140000'));
    RAISE EXCEPTION 'undo-rbmut';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-rbmut' THEN
      rb := jsonb_build_object('outcome', 'raised', 'sqlstate', SQLSTATE, 'postcheck', SQLERRM LIKE 'ROLLBACK POST-CHECK {VERSION} FAILED%');
    END IF;
  END;
  PERFORM pg_temp.rec('rbmut:{_rid}', rb || jsonb_build_object('want', '{_want}'));
  IF {SNAP_FP} IS DISTINCT FROM fp_a THEN RAISE EXCEPTION 'RB MUTANT NOT RESTORED {_rid}'; END IF;
"""
SECOND_SEND = f"""-- ================================================================ second send of the apply file, then rollback mutants
-- The second send runs in a subtransaction of the call in which the first send ran (above): it shows the refusal at the
-- ledger INSERT and that nothing of it remains; it does not show the transport's one-call-one-transaction behaviour.
DO $ss4263w$
DECLARE fp_a text; ss text; cn text; rb jsonb; ni jsonb;
BEGIN
  fp_a := {SNAP_FP};
  BEGIN
    EXECUTE {dq(APPLY, '$second$')};
    ni := jsonb_build_object('outcome', 'completed');
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS ss = RETURNED_SQLSTATE, cn = CONSTRAINT_NAME;
    ni := jsonb_build_object('outcome', 'raised', 'sqlstate', ss, 'constraint', cn);
  END;
  PERFORM pg_temp.rec('second_send', ni || jsonb_build_object('catalogue_same', {SNAP_FP} = fp_a, 'ledger', {LEDGER}));
  -- the same text without its ledger INSERT (as when the apply tool writes the ledger): it completes and changes nothing
  BEGIN
    EXECUTE {dq(APPLY_NO_INSERT, '$noins$')};
    ni := jsonb_build_object('outcome', 'completed', 'catalogue_same', {SNAP_FP} = fp_a, 'ledger', {LEDGER});
    RAISE EXCEPTION 'undo-noins';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-noins' THEN
      GET STACKED DIAGNOSTICS ss = RETURNED_SQLSTATE, cn = CONSTRAINT_NAME;
      ni := jsonb_build_object('outcome', 'raised', 'sqlstate', ss, 'constraint', cn);
    END IF;
  END;
  PERFORM pg_temp.rec('second_send_without_insert', ni);
{_rb_blocks}END $ss4263w$;
"""
FP140 = f"DO $fp140$ BEGIN PERFORM pg_temp.rec('fp_140000', to_jsonb({SNAP_FP})); END $fp140$;\n"
RESULT = lambda marker: f"""DO $res4263w$
BEGIN
  PERFORM pg_temp.rec('t_end', to_jsonb(clock_timestamp()));
  RAISE EXCEPTION '{marker} %', (SELECT jsonb_object_agg(k, v) FROM pg_temp.t_out);
END $res4263w$;
"""
MODE = lambda m: f"DO $mode4263w$ BEGIN PERFORM pg_temp.rec('mode', to_jsonb('{m}'::text)); END $mode4263w$;\n"
FX_END = f"""DO $fxend4263w$
BEGIN
  PERFORM pg_temp.rec('fx_state', jsonb_build_object(
    'list_md5', (SELECT md5(prosrc)::text FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('{LIST_SIG}')),
    'get_md5', (SELECT md5(prosrc)::text FROM pg_catalog.pg_proc WHERE oid = to_regprocedure('{GET_SIG}'))));
  RAISE EXCEPTION 'W4263_FIXTURES %', (SELECT jsonb_object_agg(k, v) FROM pg_temp.t_out);
END $fxend4263w$;
"""
STRUCTURE_MUTS = [m for m in MUTS if m[0] in ('X02_texts_squeezed_too', 'N01_noop')]
H_FIXTURES = head('harness-w-fixtures.sql', 'the fixture section alone, then RAISE W4263_FIXTURES.') + MODE('fixtures') + FX_END
H_STRUCTURE = (head('harness-w-structure.sql', 'structure call: fixtures, apply and post-check, one control, one mutant and the negative control, the rollback file.')
               + MODE('structure') + LIB['controls'] + FP140 + APPLY_STEP
               + CONTROLS_BLOCK('applied', ['c04_texts_unchanged'], STRUCTURE_MUTS, ['c04_texts_unchanged'])
               + ROLLBACK_STEP('1') + STATE_REC('rolled_back') + RESULT('W4263_RESULT'))
H_CONTROLS = (head('harness-w-controls.sql', 'controls call: apply and post-check, 17 controls, the rollback file and the 140000 answer, re-apply and two controls, the second send, 5 rollback mutants.')
              + MODE('controls') + LIB['controls'] + FP140 + APPLY_STEP
              + CONTROLS_BLOCK('applied', CONTROLS, [], [])
              + ROLLBACK_STEP('1') + STATE_REC('rolled_back') + CONTROLS_BLOCK('rolled_back', ['c_old_frames'], [], [])
              + APPLY + STATE_REC('reapplied') + CONTROLS_BLOCK('reapplied', ['c01_padded_emails', 'c10_frames'], [], [])
              + SECOND_SEND + ROLLBACK_STEP('2') + STATE_REC('rolled_back_2') + RESULT('W4263_RESULT'))
# ------------------------------------------------------------------------------------------------ the mutants stage, in parts
# Calls are kept short: no call whose dry-run time x 2 exceeds 30 s. The mutants stage (30 real mutants, every control
# under each) is therefore split into parts, each one self-contained call: guard, state check, fixtures, apply, its share
# of the mutants, the negative control, the rollback file, the RAISE.
# The estimate of a part's dry-run time: PART_OVERHEAD_MS (fixtures, apply, rollback, the negative control under every
# control) plus, per mutant, the ms of its cost class. The classes come from the per-mutant 'ms' the parts record,
# measured on the dry-run database (the slower of the plain and the other-users'-rows run, rounded up to its class).
# Measured 2026-12-02 (parts at 4c149e6f7, plain and with other users' rows): X20 528-539 ms (S); every other mutant
# 646-891 ms (M); the negative control 0 ms (its proof fails before any control runs). PART_OVERHEAD_MS: wall time of the
# call less the sum of its mutants' ms, at most about 1,500 ms (part 1: 7.4 s wall, mutants 5.9 s).
PART_BUDGET_MS = 10000
COST_CLASS_MS = {'S': 600, 'M': 900, 'L': 1200}
PART_OVERHEAD_MS = 1500
MUTANT_COST = {
    'W1_list_read_log_insert_dropped': 'M', 'W2_get_read_log_insert_dropped': 'M', 'W3_list_too_large_limit_900000': 'M',
    'W4_get_too_large_limit_900000': 'M', 'X01_collapse_includes_line_breaks': 'M', 'X02_texts_squeezed_too': 'M',
    'X03_snippet_collapse_before_strip': 'M', 'X04_flag_always_false': 'M', 'X05_no_body_false': 'M',
    'X06_parts_on_unsqueezed_text': 'M', 'X07_get_v_left_at_1': 'M', 'X09_flag_section2_definition': 'M',
    'X11_channel_test_before_null': 'M', 'X12_line_start_exception_dropped': 'M', 'X13_unjoin_without_anchors': 'M',
    'X14_squeeze_before_strip': 'M', 'X15_threshold_15': 'M', 'X16_threshold_17': 'M', 'X17_wide_spaces_not_in_H': 'M',
    'X18_cr_in_H': 'M', 'X19_subject_squeezed': 'M', 'X21_joiners_removed_unconditionally': 'M', 'X22_flag_always_true': 'M',
    'X23_cut_at_source_constant': 'M', 'X24_no_unjoin': 'M', 'X25_unjoin_single_joiner_only': 'M', 'X26_flag_kept_on_list': 'M',
    'X27_list_v_2': 'M', 'X08_helper_granted_to_public': 'M', 'X20_reader_security_invoker': 'S',
}
MUTANT_PARTS = [
    ['W1_list_read_log_insert_dropped', 'W2_get_read_log_insert_dropped', 'W3_list_too_large_limit_900000',
     'W4_get_too_large_limit_900000', 'X01_collapse_includes_line_breaks', 'X02_texts_squeezed_too', 'X03_snippet_collapse_before_strip',
     'X04_flag_always_false'],
    ['X05_no_body_false', 'X06_parts_on_unsqueezed_text', 'X07_get_v_left_at_1', 'X09_flag_section2_definition',
     'X11_channel_test_before_null', 'X12_line_start_exception_dropped', 'X13_unjoin_without_anchors'],
    ['X14_squeeze_before_strip', 'X15_threshold_15', 'X16_threshold_17', 'X17_wide_spaces_not_in_H', 'X18_cr_in_H',
     'X19_subject_squeezed', 'X21_joiners_removed_unconditionally', 'X22_flag_always_true'],
    ['X23_cut_at_source_constant', 'X24_no_unjoin', 'X25_unjoin_single_joiner_only', 'X26_flag_kept_on_list', 'X27_list_v_2',
     'X08_helper_granted_to_public', 'X20_reader_security_invoker'],
]
# the parts' mutant set: every real mutant of FN_MUTANTS and DDL_MUTANTS (X28 is the cap stage's), read from those
# lists, not from the partition
REAL_MUTANTS = [m[0] for m in FN_MUTANTS] + [m[0] for m in DDL_MUTANTS]
assert len(REAL_MUTANTS) == 30 and [m[0] for m in MUTS] == REAL_MUTANTS + [NEG[0]]


def part_estimate_ms(part, cost=None):
    cost = MUTANT_COST if cost is None else cost
    return PART_OVERHEAD_MS + sum(COST_CLASS_MS[cost[m]] for m in part)


def partition_problems(parts, cost=None):
    """[] when every real mutant is in exactly one part, no part names anything else, every mutant has a cost class and
    no part's estimated dry-run time exceeds PART_BUDGET_MS"""
    cost = MUTANT_COST if cost is None else cost
    p = []
    seen = [m for part in parts for m in part]
    for m in REAL_MUTANTS:
        n = seen.count(m)
        if n == 0:
            p.append(f'partition: {m} is in no part')
        elif n > 1:
            p.append(f'partition: {m} is in {n} parts')
    for m in sorted(set(seen) - set(REAL_MUTANTS)):
        p.append(f'partition: {m} is not a mutant of the parts (the negative control is added to every part by the generator)')
    for m in REAL_MUTANTS:
        if cost.get(m) not in COST_CLASS_MS:
            p.append(f'partition: {m} has no cost class')
    if not p:
        for i, part in enumerate(parts, 1):
            if not part:
                p.append(f'partition: part {i} is empty')
            est = part_estimate_ms(part, cost)
            if est > PART_BUDGET_MS:
                p.append(f'partition: part {i} is estimated at {est} ms on the dry-run database (budget {PART_BUDGET_MS} ms)')
    return p


_pp = partition_problems(MUTANT_PARTS)
if _pp:
    raise SystemExit('PARTITION RED:\n' + '\n'.join(_pp))
MUT_BY_ID = {m[0]: m for m in MUTS}
PART_NAMES = [f'harness-w-mutants-{i}.sql' for i in range(1, len(MUTANT_PARTS) + 1)]
PART_MODES = [f'mutants-{i}' for i in range(1, len(MUTANT_PARTS) + 1)]
PART_OF = {m: PART_MODES[i] for i, part in enumerate(MUTANT_PARTS) for m in part}
H_PARTS = {}
for _i, (_pn, _part) in enumerate(zip(PART_NAMES, MUTANT_PARTS), 1):
    _muts = [MUT_BY_ID[m] for m in _part] + [MUT_BY_ID[NEG[0]]]
    H_PARTS[_pn] = (head(_pn, f'mutants call, part {_i} of {len(MUTANT_PARTS)}, DRY-RUN DATABASE ONLY: apply, {len(_part)} mutants and the negative control, each proven installed, every control under each, the catalogue fingerprint compared after each; the rollback file. Bound: statement_timeout {STMT_BOUND_S}s from the state check on (57014); no mutant starts after {CUT_AFTER_S} s.', nas_only=True, wal=True, bound=True, label='harness-w-mutants')
                    + MODE(f'mutants-{_i}') + LIB['controls'] + FP140 + APPLY_STEP
                    + CONTROLS_BLOCK('applied', [], _muts, CONTROLS, timed=True)
                    + ROLLBACK_STEP('1') + STATE_REC('rolled_back') + WAL_END + RESULT('W4263_RESULT'))
H_CAP = (head('harness-w-cap.sql', 'cap call, DRY-RUN DATABASE ONLY: 101 email bodies of 1,000,000 characters, the list page timed on the 140000 readers, apply, c18, the whole-body list flag mutant, the rollback file.', nas_only=True)
         + MODE('cap') + LIB['controls'] + LIB['cap'] + FP140 + APPLY_STEP
         + CONTROLS_BLOCK('applied', ['c18_list_time_at_cap'], CAPMUTS, ['c18_list_time_at_cap'])
         + ROLLBACK_STEP('1') + STATE_REC('rolled_back') + RESULT('W4263_RESULT'))
# The error-level bound alone, with exactly the stage head of the step-1 harnesses (backlog-4271-common/stagekit.py):
# lock_timeout 3s and statement_timeout 3s, the guard (reads only), statement_timeout PROBE_BOUND_S, then ONE block whose
# sleep (longer than the bound, under 30 s) sits inside a unit-shaped BEGIN ... EXCEPTION WHEN OTHERS ... END, then the
# final RAISE that the bound must prevent. A pass shows that the second SET LOCAL statement_timeout governs the next
# statement (a cancel at about 3 s would mean the guard's governed) and that the cancel escapes WHEN OTHERS. It writes
# no row and creates nothing.
PROBE_NAME, PROBE_GUARD_S, PROBE_BOUND_S, PROBE_SLEEP_S = 'harness-w-bound-probe.sql', 3, 10, 15
PROBE_WALL_MIN_S, PROBE_WALL_MAX_S = 9, 13
PROBE_BOUND_LINE = f"SET LOCAL statement_timeout = '{PROBE_BOUND_S}s';\n"
PROBE_HEAD = f"SET LOCAL lock_timeout = '3s';\nSET LOCAL statement_timeout = '{PROBE_GUARD_S}s';\n"
_g0 = H_FIXTURES.index('DO $guard4263w$')
GUARD_BLOCK = H_FIXTURES[_g0:H_FIXTURES.index('$guard4263w$;\n', _g0) + len('$guard4263w$;\n')]
# the block's start and the statement_timeout in force there, as a NOTICE (judged by the reporter, server side)
PROBE_NOTICE = "  RAISE NOTICE 'BLOCK_START % %', clock_timestamp() - now(), current_setting('statement_timeout');\n"
PROBE_UNIT = f"""  BEGIN
    PERFORM pg_sleep({PROBE_SLEEP_S});
    RAISE EXCEPTION 'undo-unit';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-unit' THEN res := 'ERROR ' || SQLSTATE; END IF;
  END;
"""
H_PROBE = f"""-- {PROBE_NAME} (generated by {REL}/gen.py; do not hand-edit)
-- TEST DATABASE ONLY. This file ends in a rollback and must never be run on production.
-- BACKLOG-4263 W: an error-level call bound, alone, with the stage head of the step-1 harnesses. ONE call:
-- SET LOCAL lock_timeout = '3s' and SET LOCAL statement_timeout = '{PROBE_GUARD_S}s', the guard (reads only), then
-- SET LOCAL statement_timeout = '{PROBE_BOUND_S}s', then one block that sleeps {PROBE_SLEEP_S} s inside a unit-shaped
-- BEGIN ... EXCEPTION WHEN OTHERS ... END. Expected: the server cancels that block after about {PROBE_BOUND_S} s with ERROR
-- 57014 (canceling statement due to statement timeout), which WHEN OTHERS does not catch, an ordinary error: the call's
-- one transaction rolls back and the error is returned through the transport as the answer, at {PROBE_WALL_MIN_S}-{PROBE_WALL_MAX_S} s of
-- wall time (about {PROBE_GUARD_S} s would mean the guard's bound governed the block). The final RAISE W4263_BOUND_NOT_HIT is
-- reached only if the bound did not fire (after {PROBE_SLEEP_S} s). No session-ending limit is set.
-- Writes: none (no row, no object, no setting beyond the end of the call).
-- Locks, held until the call ends (about {PROBE_BOUND_S} s): ACCESS SHARE on every relation the guard reads, and the indexes
-- those reads use -- auth.users; public.pm_backlog_items when it exists; the catalogue relations behind
-- pg_catalog.pg_stat_user_tables (the views pg_stat_user_tables and pg_stat_all_tables, pg_class, pg_index,
-- pg_namespace). ACCESS SHARE conflicts only with ACCESS EXCLUSIVE: for those seconds an ALTER TABLE, DROP, TRUNCATE,
-- VACUUM FULL or REINDEX of those tables waits (and requests queued behind it wait too). The open transaction also
-- holds a snapshot, so VACUUM cannot remove rows deleted after the call began until it ends.
-- The block first raises a NOTICE: BLOCK_START <time since the call began> <statement_timeout in force>.
-- Read with: gen.py report <out> bound-probe (the holder appends that notice line to <out>, from the call's notices or
-- the server log, and may append wall_s=<seconds>, its own wall time, transport included)
{PROBE_HEAD}{GUARD_BLOCK}{PROBE_BOUND_LINE}DO $probe4263w$
DECLARE res text;
BEGIN
{PROBE_NOTICE}{PROBE_UNIT}  RAISE EXCEPTION 'W4263_BOUND_NOT_HIT %', jsonb_build_object('slept_s', {PROBE_SLEEP_S}, 'bound_s', {PROBE_BOUND_S}, 'res', res);
END $probe4263w$;
"""
assert PROBE_BOUND_S < PROBE_SLEEP_S < 30 and CUT_AFTER_S < STMT_BOUND_S
HARNESSES = {'harness-w-fixtures.sql': H_FIXTURES, 'harness-w-structure.sql': H_STRUCTURE, 'harness-w-controls.sql': H_CONTROLS,
             **H_PARTS, PROBE_NAME: H_PROBE, 'harness-w-cap.sql': H_CAP}
HOSTED = ['harness-w-fixtures.sql', 'harness-w-structure.sql', 'harness-w-controls.sql', PROBE_NAME]
NAS_ONLY = PART_NAMES + ['harness-w-cap.sql']
NAS_ONLY_LABEL.update({pn: 'harness-w-mutants' for pn in PART_NAMES})
assert sorted(HOSTED + NAS_ONLY) == sorted(HARNESSES)
assert max(len(b) for b in BD.values() if b) <= HOSTED_BODY_MAX


_TOK = r"'(?:[^']|'')*'|chr\(\d+\)|repeat\((?:'(?:[^']|'')*'|chr\(\d+\)),\s*\d+\)"
LIT_CHAIN = re.compile(r'\(\s*(?:' + _TOK + r')(?:\s*\|\|\s*(?:' + _TOK + r'))*\s*\)')
_TOK_RE = re.compile(r"('(?:[^']|'')*')|(chr\(\d+\))|repeat\(('(?:[^']|'')*'|chr\(\d+\)),\s*(\d+)\)")


def literal_lengths(t):
    """the character length of every parenthesised chain of quoted strings, chr(n) and repeat(<one of those>, n) joined
    by || (the expressions lit() writes for fixture bodies)"""
    def one(x):
        return 1 if x.startswith('chr(') else len(x[1:-1].replace("''", "'"))
    out = []
    for m in LIT_CHAIN.finditer(t):
        n = 0
        for q, c, r, k in _TOK_RE.findall(m.group(0)):
            n += one(q) if q else (1 if c else one(r) * int(k))
        out.append(n)
    return out


assert max(literal_lengths(H_STRUCTURE)) == max(len(b) for b in BD.values() if b)


def stage_problems(h):
    """the stage rules, on {file: text}: hosted-bound stages keep the test database guard and write no body above
    HOSTED_BODY_MAX characters (no cap fixture, no repeat() longer than that); the cap stage refuses the hosted test
    database and requires the dry-run database's marker"""
    p = []
    for n in HOSTED:
        t = h[n]
        if t.count(GUARD_B) != 1 or 'REFUSE:hosted' in t:
            p.append(f'{n}: not exactly one test database guard')
        if 'dTp' in t or 'dTu' in t or 'c18_list_time_at_cap()' in t or 'TFX_CAP' in t or '$tcap$' in t:
            p.append(f'{n}: carries the cap fixture or c18')
        # repeat(<expr>, <n>): the first argument may hold one level of parentheses (lit() writes chr(n) for a character
        # outside printable ASCII)
        big = [int(x) for x in re.findall(r'repeat\((?:[^()]|\([^()]*\))*?,\s*(\d+)\)', t) if int(x) > HOSTED_BODY_MAX]
        if big:
            p.append(f'{n}: a repeat() of {max(big)} characters (limit {HOSTED_BODY_MAX})')
        # the length of every literal body: each parenthesised || chain of the shapes lit() writes, evaluated
        long_ = max(literal_lengths(t), default=0)
        if long_ > HOSTED_BODY_MAX:
            p.append(f'{n}: a literal of {long_} characters (limit {HOSTED_BODY_MAX})')
    for n, part in zip(PART_NAMES, MUTANT_PARTS):
        t = h.get(n, '')
        got = re.findall(r"PERFORM pg_temp\.rec\('mutant:(\w+)', o \|\| ", t)
        if got.count(NEG[0]) != 1:
            p.append(f'{n}: the negative control {NEG[0]} is not in this part exactly once ({got.count(NEG[0])})')
        if sorted(x for x in got if x != NEG[0]) != sorted(part):
            p.append(f'{n}: its mutants differ from the partition: {sorted(set(got) ^ set(part + [NEG[0]]))}')
        if t.count(WAL_START) != 1 or t.count(WAL_END) != 1:
            p.append(f'{n}: does not record its WAL bytes once')
        if t.count(BOUND_LINE) != 1 or not (0 < t.find(BOUND_LINE) < t.find('DO $state4263w$')):
            p.append(f'{n}: the statement bound ({BOUND_LINE.strip()}) is not set once, before the state check')
        # the value in force for every top-level statement from the state check on (not a string count)
        bv = bound_values(t)
        k = next((i for i, (s, _v) in enumerate(bv) if s.startswith('DO $state4263w$')), None)
        if k is None or any(v is None or v > STMT_BOUND_S for _s, v in bv[k:]):
            p.append(f'{n}: a statement from the state check on runs without a statement_timeout of at most {STMT_BOUND_S} s')
        cuts =[int(x) for x in re.findall(r"interval '(\d+) seconds' THEN   /\*CUT:check\*/", t)]
        if t.count('/*CUT:check*/') != len(part) + 1 or len(cuts) != len(part) + 1 or any(c != CUT_AFTER_S for c in cuts):
            p.append(f'{n}: not every mutant is preceded by the {CUT_AFTER_S} s cut check')
        if any(c >= STMT_BOUND_S for c in cuts):
            p.append(f'{n}: the cut threshold is not below the statement bound ({STMT_BOUND_S} s)')
    pt = h.get(PROBE_NAME, '')
    # exactly: lock_timeout 3s, statement_timeout 3s, the guard, statement_timeout PROBE_BOUND_S, one block whose sleep sits
    # inside a unit-shaped handler block, and nothing that writes
    sts = [' '.join(x.split())[:60] for x in call_shape.statements(pt)]
    want = ["SET LOCAL lock_timeout = '3s'", f"SET LOCAL statement_timeout = '{PROBE_GUARD_S}s'", 'DO $guard4263w$ DECLARE n bigint := 0; BEGIN IF',
            f"SET LOCAL statement_timeout = '{PROBE_BOUND_S}s'", 'DO $probe4263w$ DECLARE res text; BEGIN RAISE NOTICE']
    blk = pt[pt.find('DO $probe4263w$'):]
    if [x[:len(w)] for x, w in zip(sts, want)] != want or len(sts) != len(want) or pt.count(GUARD_B) != 1 \
            or not PROBE_BOUND_S < PROBE_SLEEP_S < 30 or blk.count(PROBE_UNIT) != 1 or blk.count(PROBE_NOTICE) != 1 \
            or blk.find(PROBE_UNIT) > blk.find("RAISE EXCEPTION 'W4263_BOUND_NOT_HIT") \
            or re.search(r'(?i)\b(INSERT|UPDATE|DELETE|CREATE|ALTER|DROP|GRANT|REVOKE|TRUNCATE)\b', pt.split(PROBE_BOUND_LINE)[-1]):
        p.append(f'{PROBE_NAME}: not the stage head (lock_timeout 3s, statement_timeout {PROBE_GUARD_S}s, guard, statement_timeout '
                 f'{PROBE_BOUND_S}s) and one block with the sleep inside a unit-shaped handler, writing nothing')
    for n in NAS_ONLY:
        t = h[n]
        if t.count(refuse_hosted(NAS_ONLY_LABEL[n])) != 1 or t.count('/*REFUSE:hosted*/') != 1 or t.count(NAS_MARKER) != 1 \
                or GUARD_B in t or '53a385187695375e2e8695625a20a77a' in t:
            p.append(f'{n}: not the dry-run-only guard (refuse the hosted marker, require the dry-run marker)')
        if t.index('DO $guard4263w$') > t.index('DO $state4263w$'):
            p.append(f'{n}: the guard is not first')
    for n, t in h.items():
        if SESSION_ENDING.search(t):
            p.append(f'{n}: a session-ending limit ({SESSION_ENDING.search(t).group(1)}): bounds here are error-level only')
    for n, t in h.items():
        if not t.startswith(f'-- {n} ') or [c for c in t if ord(c) > 126 and c != ELLIPSIS]:
            p.append(f'{n}: header or a character outside printable ASCII (U+2026 aside)')
    return p


_sp = stage_problems(HARNESSES)
if _sp:
    raise SystemExit('STAGE CHECKS RED:\n' + '\n'.join(_sp))
CALL_CLASSES = {**{n: 'rolled_back' for n in HARNESSES}, f'apply-{VERSION}.sql': 'commits', f'rollback-{VERSION}.sql': 'commits',
                'dryrun-foreign-rows.sql': 'fragment'}


# ------------------------------------------------------------------------------------------------ reporters
def transport(raw, marker):
    """(problem or None, result object). Exactly one 'kt-sql: HTTP 400' line; the message is
    'ERROR:  P0001: <marker> {...}' (JSON closing right before CONTEXT)."""
    lines = raw.replace('\r\n', '\n').split('\n')
    http = [l.strip() for l in lines if l.startswith('kt-sql: HTTP')]
    if http != ['kt-sql: HTTP 400']:
        note = ' (HTTP 200: the call COMMITTED, an incident)' if 'kt-sql: HTTP 200' in http else ''
        return f'transport: expected exactly one "kt-sql: HTTP 400" line, got {http or "none"}{note}', None
    text = '\n'.join(l for l in lines if not l.startswith('kt-sql: ')).strip()
    try:
        msg = json.loads(text)['message']
    except (ValueError, KeyError, TypeError):
        return 'transport: no JSON error envelope', None
    m = re.match(r'^(?:Failed to run sql query: )?ERROR:  ([0-9A-Z]{5}): ', msg)
    if not m:
        return 'transport: the message does not start with an ERROR and its SQLSTATE', None
    if m.group(1) != 'P0001':
        return f'transport: SQLSTATE {m.group(1)} (only P0001, the harness RAISE, is a result)', None
    rest = msg[m.end():]
    nr = re.match(r'(MUTANT NOT RESTORED|RB MUTANT NOT RESTORED) (\w+)', rest)
    if nr:
        return f'{nr.group(1)} {nr.group(2)}', None
    if not rest.startswith(marker + ' '):
        return f'transport: the message is not {marker}: ' + rest[:160].replace('\n', ' '), None
    try:
        res, end = json.JSONDecoder().raw_decode(rest[len(marker) + 1:])
    except ValueError as e:
        return f'transport: {marker} is not complete JSON ({e})', None
    if not rest[len(marker) + 1 + end:].startswith('\nCONTEXT:'):
        return 'transport: the JSON does not close right before CONTEXT', None
    return None, res


def stmt_timeout(raw):
    """'ok' when raw is exactly one 'kt-sql: HTTP 400' answer whose message is ERROR 57014 canceling statement due to
    statement timeout (the envelope as recorded in ../backlog-4238/results-2026-11-11.txt:403 and
    ../backlog-4244/results-2026-11-14.txt:7427); otherwise what was found"""
    lines = raw.replace('\r\n', '\n').split('\n')
    http = [l.strip() for l in lines if l.startswith('kt-sql: HTTP')]
    if http != ['kt-sql: HTTP 400']:
        return f'HTTP lines {http or "none"}'
    try:
        msg = json.loads('\n'.join(l for l in lines if not l.startswith('kt-sql: ')).strip())['message']
    except (ValueError, KeyError, TypeError):
        return 'no JSON error envelope'
    if re.match(r'^(?:Failed to run sql query: )?ERROR:  57014: canceling statement due to statement timeout', msg):
        return 'ok'
    return 'message: ' + msg[:120].replace('\n', ' ')


def ms(res, a, b):
    from datetime import datetime
    try:
        f = lambda k: datetime.fromisoformat(re.sub(r'\.(\d{1,6})', lambda x: '.' + x.group(1).ljust(6, '0'), str(res[k]).replace('Z', '+00:00'), count=1))
        return int((f(b) - f(a)).total_seconds() * 1000)
    except Exception:
        return None


APPLIED_STATE = {'list_md5': NEW_LIST_MD5, 'get_md5': NEW_GET_MD5, 'helpers': 2, 'ledger': 1}
ROLLED_BACK_STATE = {'list_md5': OLD_LIST_MD5, 'get_md5': OLD_GET_MD5, 'readers_same_as_before_apply': True, 'helpers': 0, 'ledger': 0, 'reader_create': False}
FIXTURE_EXPECT = {'messages': len(FX), 'stored_as_given': sorted(EXP), 'null_bodies': 2, 'truncated': [True]}
EXPECT_MUTANTS = {'structure': [m[0] for m in STRUCTURE_MUTS], 'cap': [m[0] for m in CAPMUTS], 'controls': [],
                  **{pm: part + [NEG[0]] for pm, part in zip(PART_MODES, MUTANT_PARTS)}}
EXPECT_CONTROLS = {'structure': ['c04_texts_unchanged'], 'controls': CONTROLS, 'cap': ['c18_list_time_at_cap'], **{pm: [] for pm in PART_MODES}}
MODES = ['fixtures', 'structure', 'controls'] + PART_MODES + ['cap', 'bound-probe']
SPLIT_MSG = (f'NOT OK: the mutants stage is split into {len(PART_MODES)} calls: report each with mode '
             f'{PART_MODES[0]} ... {PART_MODES[-1]}, then all of them together with `gen.py verdict <out>...`')


def m1_declared(raw):
    """None unless the output is the guard's declared refusal (M1_MARKER, P0001); then (lines, ok): ok only when it names
    exactly M1_VERSION. Read as 'not applicable after 20261203100000 (declared)'."""
    text = raw
    for line in raw.replace('\r\n', '\n').split('\n'):
        try:
            j = json.loads(line)
        except ValueError:
            continue
        if isinstance(j, dict) and isinstance(j.get('message'), str):
            text = j['message']
            break
    m = re.search(r'P0001: ' + M1_MARKER + r' ', text)
    if not m:
        return None
    try:
        got, _ = json.JSONDecoder().raw_decode(text[m.end():])
    except ValueError:
        return [f'NOT OK: {M1_MARKER} is not complete JSON'], False
    if got != {'later_version': M1_VERSION}:
        return [f'NOT OK: {M1_MARKER} without the later version {M1_VERSION}: {json.dumps(got)[:120]}'], False
    return [f'not applicable after {M1_VERSION} (declared)'], True


def m1_selftest(texts):
    """the one-hunk proof (every changed stage file = its text as it ran plus M1_HUNK once) and the declared-refusal
    reading; returns the number of failed cases"""
    bad = 0
    for f, want in sorted(M1_OLD_MD5.items()):
        t = texts[f]
        ok = t.count(M1_HUNK) == 1 and md5(t.replace(M1_HUNK, '', 1)) == want
        bad += not ok
        print(('ok   ' if ok else 'FAIL ') + f'one hunk: {f}: new {md5(t)} minus the guard refusal = {want} as it ran')
    wrapj = lambda m: json.dumps({'message': 'Failed to run sql query: ERROR:  P0001: ' + m + '\nCONTEXT:  PL/pgSQL function inline_code_block line 12 at RAISE\n'}) + '\nkt-sql: HTTP 400\n'
    for label, raw, want in (('the declared refusal after 20261203100000', wrapj(M1_MARKER + ' ' + json.dumps({'later_version': M1_VERSION})), True),
                             ('the declared refusal naming another version', wrapj(M1_MARKER + ' ' + json.dumps({'later_version': '20261123170000'})), False),
                             ('the declared refusal without its JSON', wrapj(M1_MARKER + ' {'), False)):
        r = m1_declared(raw)
        ok = r is not None and r[1] is want and (not want or r[0] == [f'not applicable after {M1_VERSION} (declared)'])
        bad += not ok
        print(('ok   ' if ok else 'FAIL ') + f'm1 refusal: {label}: {r}')
    return bad


def report(raw, mode):
    """(lines, ok) for one call of the given mode"""
    declared = m1_declared(raw)
    if declared:
        return declared
    if mode == 'mutants':
        return [SPLIT_MSG], False
    if mode not in MODES:
        return [f'NOT OK: unknown mode {mode!r} (one of {", ".join(MODES)})'], False
    if mode == 'bound-probe':
        # the holder appends to the output the call's BLOCK_START notice line (from the call's notices, or the server log)
        # and, if it has one, a line wall_s=<seconds> (its own wall time; transport time included, reported, judged only
        # as a lower bound)
        lines0 = raw.replace('\r\n', '\n').split('\n')
        walls = [l.strip() for l in lines0 if l.startswith('wall_s=')]
        starts = [m for m in (re.search(r'BLOCK_START (\S+) (\S+)', l) for l in lines0 if 'BLOCK_START' in l) if m]
        raw = '\n'.join(l for l in lines0 if not l.startswith('wall_s=') and 'BLOCK_START' not in l)
        st = stmt_timeout(raw)
        if 'kt-sql: HTTP 200' in raw:
            return ['NOT OK: HTTP 200: the call COMMITTED, an incident'], False
        if 'W4263_BOUND_NOT_HIT' in raw:
            return [f'NOT OK: the {PROBE_SLEEP_S} s sleep ended and the final RAISE was reached: the statement bound did not fire; '
                    'do not rely on it'], False
        if '25P04' in raw or 'terminating connection' in raw:
            return ['NOT OK: the call was ended by a session-ending limit (25P04 or a terminated connection), which this probe '
                    'does not set: something else bounds the session; stop and report'], False
        if 'refuses to run' in raw:
            return ['NOT OK: the guard refused (not the test database); nothing ran'], False
        if st == 'ok':
            if len(starts) != 1:
                return [f'NOT OK: 57014 came back, but the output holds {len(starts)} BLOCK_START notice lines (want 1): the bound '
                        'in force at the block is unknown'], False
            off, tmo = starts[0].group(1), starts[0].group(2)
            if tmo != f'{PROBE_BOUND_S}s':
                return [f'NOT OK: statement_timeout at the block was {tmo}, not {PROBE_BOUND_S}s: the second SET LOCAL did not govern it'], False
            try:
                wall = float(walls[0].split('=', 1)[1]) if len(walls) == 1 else None
            except ValueError:
                wall = None
            if wall is not None and wall < PROBE_WALL_MIN_S:
                return [f'NOT OK: 57014 after {wall} s of wall time: earlier than the {PROBE_BOUND_S} s bound in force can fire'], False
            return [f'server side: the block began {off} into the call under statement_timeout {tmo}, and was cancelled by it (57014, '
                    'an ordinary error, not caught by WHEN OTHERS) before its 15 s sleep ended; the call rolled back and the error '
                    f'came back through the transport. Client wall time {wall if wall is not None else "not given"} s (transport '
                    'included; reported, not judged above the bound)', 'W4263_BOUND_OK'], True
        return [f'NOT OK: no 57014 answer through the transport ({st}): the error-level bound did not return; do not rely on it'], False
    if mode in PART_MODES and (stmt_timeout(raw) == 'ok' or '57014' in raw):
        return [f'CUT {mode}: a statement ran past its {STMT_BOUND_S} s bound and was cancelled (57014); everything rolled '
                'back; no result, not judged; do not re-send (a finer split is a new commit)', 'NOT OK'], False
    if mode in PART_MODES and ('25P04' in raw or 'terminating connection' in raw):
        return [f'NOT OK {mode}: ended by a session-ending limit, which these files do not set: stop and report'], False
    if mode == 'fixtures':
        prob, res = transport(raw, 'W4263_FIXTURES')
        if prob:
            return ['NOT OK: ' + prob], False
        fx = res.get('fx') if isinstance(res, dict) else None
        norm = lambda k, v: sorted(v) if k == 'stored_as_given' and isinstance(v, list) else v
        bad = [k for k, v in FIXTURE_EXPECT.items() if not isinstance(fx, dict) or norm(k, fx.get(k)) != v]
        st = res.get('fx_state') == {'list_md5': OLD_LIST_MD5, 'get_md5': OLD_GET_MD5}
        out = [f"fixtures: {'as expected' if not bad else 'DIFFER in ' + ', '.join(bad)}; readers at the 140000 bodies: {st}",
               f"fixtures ms: {ms(res, 't_fixture_start', 't_fixture_end')}"]
        ok = not bad and st and res.get('mode') == 'fixtures'
        return out + ['W4263_FIXTURES_OK' if ok else 'NOT OK'], ok
    prob, res = transport(raw, 'W4263_RESULT')
    if prob:
        return ['NOT OK: ' + prob], False
    if not isinstance(res, dict) or res.get('mode') != mode:
        return [f'NOT OK: the result is not from the {mode} call ({res.get("mode") if isinstance(res, dict) else None})'], False
    out, bad = [f'mode: {mode}'], 0
    ap = res.get('apply') or {}
    ap_ok = ap == APPLIED_STATE and res.get('postcheck') == 'ok'
    out.append(f"{'OK  ' if ap_ok else 'BAD '} apply {json.dumps(ap)} post-check {res.get('postcheck')!r}")
    bad += not ap_ok
    for tag, names in (('applied', EXPECT_CONTROLS[mode]), ('rolled_back', ['c_old_frames'] if mode == 'controls' else []),
                       ('reapplied', ['c01_padded_emails', 'c10_frames'] if mode == 'controls' else [])):
        if not names:
            continue
        ctl = res.get('controls_' + tag) if isinstance(res.get('controls_' + tag), dict) else {}
        for c in names:
            v = str(ctl.get(c, 'MISSING'))
            ok = v.startswith('PASS')
            bad += not ok
            out.append(f"{'PASS' if ok else 'FAIL'} {tag} {c}{(' ' + v[4:].strip()[:300]) if ok and len(v) > 4 else ('' if ok else ': ' + v[:600])}")
    n_mut = n_neg = 0
    for mid in EXPECT_MUTANTS[mode]:
        o = res.get('mutant:' + mid)
        if WANT[mid] == 'not_applied':
            n_neg += 1
            if isinstance(o, dict) and o.get('not_run') is True:
                bad += 1
                out.append(f'NOT_RUN {mid} (the part was cut before it)')
                continue
            good = isinstance(o, dict) and o.get('applied') is False and o.get('error') == NOT_APPLIED_ERROR
            bad += not good
            out.append(f"{'NEG_OK' if good else 'NEG_FAILED'} {mid}")
            continue
        n_mut += 1
        if isinstance(o, dict) and o.get('not_run') is True:
            bad += 1
            out.append(f'NOT_RUN {mid} (the part was cut before it)')
            continue
        if not isinstance(o, dict) or o.get('applied') is not True or 'error' in o:
            tag = 'NOT_APPLIED' if not isinstance(o, dict) or o.get('applied') is not True else 'CRASH'
        else:
            vals = [str(o.get(c, 'MISSING')) for c in PRIMARY[mid]]
            tag = 'CRASH' if any(v.startswith('ERROR') or v == 'MISSING' for v in vals) else ('CAUGHT' if all(v.startswith('FAIL') for v in vals) else 'MISSED')
        red = sorted(c for c in (o if isinstance(o, dict) else {}) if c.startswith('c') and not str(o[c]).startswith('PASS'))
        ok = tag == 'CAUGHT'
        bad += not ok
        ms_ = f" ms={o.get('ms')}" if isinstance(o, dict) and 'ms' in o else ''
        out.append(f"{tag} {mid} primary={','.join(PRIMARY[mid])} red={','.join(red)}{ms_}")
    if EXPECT_MUTANTS[mode] and res.get('fp_end') != res.get('baseline_fp'):
        out.append('BAD  the catalogue fingerprint at the end differs from the baseline')
        bad += 1
    if mode == 'controls':
        ss = res.get('second_send') or {}
        ss_ok = ss == {'outcome': 'raised', 'sqlstate': '23505', 'constraint': 'schema_migrations_pkey', 'catalogue_same': True, 'ledger': 1}
        ni = res.get('second_send_without_insert') or {}
        ni_ok = ni == {'outcome': 'completed', 'catalogue_same': True, 'ledger': 1}
        out.append(f"{'OK  ' if ss_ok else 'BAD '} second send {json.dumps(ss)}; without its INSERT {json.dumps(ni)}")
        bad += not (ss_ok and ni_ok)
        for rid, *_r, want in RB_MUTANTS:
            o = res.get('rbmut:' + rid) or {}
            good = ((o.get('outcome') == 'raised' and o.get('postcheck') is True) if want == 'red'
                    else (o.get('outcome') == 'raised' and o.get('sqlstate') == '42501') if want == 'refused'
                    else (o.get('outcome') == 'completed' and o.get('state_140000') is True))
            bad += not good
            out.append(f"{'RED ' if want == 'red' and good else ('OK  ' if good else 'BAD ')} rollback mutant {rid} want={want} {json.dumps(o)}")
        for k, want in (('state_reapplied', {**ROLLED_BACK_STATE, 'list_md5': NEW_LIST_MD5, 'get_md5': NEW_GET_MD5, 'helpers': 2, 'ledger': 1}),
                        ('state_rolled_back_2', ROLLED_BACK_STATE)):
            good = res.get(k) == want and res.get('rollback_2') == 'ok'
            bad += not good
            out.append(f"{'OK  ' if good else 'BAD '} {k} {json.dumps(res.get(k))}")
    rb_ok = res.get('rollback_1') == 'ok' and res.get('state_rolled_back') == ROLLED_BACK_STATE
    out.append(f"{'OK  ' if rb_ok else 'BAD '} rollback {res.get('rollback_1')!r} state {json.dumps(res.get('state_rolled_back'))}")
    bad += not rb_ok
    out.append(f"durations ms: fixtures {ms(res, 't_fixture_start', 't_fixture_end')}, apply {ms(res, 't_fixture_end', 't_applied')}, "
               f"controls/mutants {ms(res, 't_applied_start', 't_applied_end')}, total {ms(res, 't_fixture_start', 't_end')}")
    if mode == 'cap':
        out.append(f"LIMIT: c18 ran on the dry-run database only; it is never sent to the hosted test database (cap WAL bytes "
                   f"{res.get('cap_wal_bytes')})")
    elif mode == 'controls':
        out.append('LIMIT: c18 (list time at the upload cap) is not in this stage; it runs on the dry-run database only (harness-w-cap.sql)')
    elif mode in PART_MODES:
        if res.get('cut') is not None:
            bad += 1
            out.append(f"CUT {mode}: no mutant started after {CUT_AFTER_S} s ({json.dumps(res.get('cut'))}); the ms above were "
                       'recorded; not judged; do not re-send (a finer split is a new commit)')
        est = part_estimate_ms(MUTANT_PARTS[PART_MODES.index(mode)])
        out.append(f"report only: WAL bytes {res.get('wal_bytes')}; estimated dry-run ms {est} (budget {PART_BUDGET_MS})")
    out.append(f'controls={len(EXPECT_CONTROLS[mode])} mutant_entries={n_mut + n_neg} (real={n_mut} + negative={n_neg}) problems={bad}')
    return out, bad == 0


def verdict(raws):
    """(lines, ok) for the mutants stage over the outputs of its parts (any order): every part present exactly once and
    clean by its own report, each of the REAL_MUTANTS CAUGHT exactly once, every part's negative control not applied"""
    out, bad, by_mode = [], 0, {}
    for i, raw in enumerate(raws, 1):
        _prob, res = transport(raw, 'W4263_RESULT')
        mode = res.get('mode') if isinstance(res, dict) else None
        if mode not in PART_MODES:
            out.append(f'output {i}: not a mutants part ({_prob or mode})')
            bad += 1
            continue
        by_mode.setdefault(mode, []).append(raw)
    caught, neg = [], 0
    for mode in PART_MODES:
        got = by_mode.get(mode, [])
        if len(got) != 1:
            out.append(f'{mode}: {"MISSING" if not got else f"given {len(got)} times"}')
            bad += 1
            continue
        lines, ok = report(got[0], mode)
        bad += not ok
        caught += [l.split()[1] for l in lines if l.startswith('CAUGHT ')]
        out += [f'{mode}: {l}' for l in lines if l.startswith('CUT ')]
        neg += sum(1 for l in lines if l.startswith('NEG_OK '))
        out.append(f'{mode}: {lines[-1]}')
    for m in REAL_MUTANTS:
        if caught.count(m) != 1:
            out.append(f'{m}: CAUGHT {caught.count(m)} times (want exactly 1)')
            bad += 1
    if neg != len(PART_MODES):
        out.append(f'negative controls not applied: {neg} of {len(PART_MODES)}')
        bad += 1
    ok = bad == 0
    out.append(f"{'W4263_MUTANTS_STAGE_OK' if ok else 'NOT OK'}: parts={len(by_mode)}/{len(PART_MODES)} caught_once="
               f"{sum(1 for m in REAL_MUTANTS if caught.count(m) == 1)}/{len(REAL_MUTANTS)} negative_not_applied={neg}/{len(PART_MODES)} problems={bad}")
    return out, ok


def report_selftest(green_ok=False):
    """report() on canned outputs; with green_ok (the selftest's own control) a missed mutant is expected to read OK,
    which it never does, so the selftest must then fail"""
    env = lambda marker, obj, code='P0001', http='kt-sql: HTTP 400': (json.dumps({'message': f'Failed to run sql query: ERROR:  {code}: {marker} '
                                                                                  + json.dumps(obj) + '\nCONTEXT:  x'}) + f'\n{http}\n')
    rolled = dict(ROLLED_BACK_STATE)

    def good(mode):
        r = {'mode': mode, 'apply': dict(APPLIED_STATE), 'postcheck': 'ok', 'rollback_1': 'ok', 'state_rolled_back': dict(rolled),
             'baseline_fp': 'f', 'fp_end': 'f', 'controls_applied': {c: 'PASS' for c in EXPECT_CONTROLS[mode]}}
        for mid in EXPECT_MUTANTS[mode]:
            r['mutant:' + mid] = ({'applied': False, 'error': NOT_APPLIED_ERROR, 'want': 'not_applied'} if WANT[mid] == 'not_applied'
                                  else {**{c: 'FAIL: x' for c in PRIMARY[mid]}, 'applied': True, 'want': 'red'})
        if mode == 'controls':
            r.update({'controls_rolled_back': {'c_old_frames': 'PASS'}, 'controls_reapplied': {'c01_padded_emails': 'PASS', 'c10_frames': 'PASS'},
                      'second_send': {'outcome': 'raised', 'sqlstate': '23505', 'constraint': 'schema_migrations_pkey', 'catalogue_same': True, 'ledger': 1},
                      'second_send_without_insert': {'outcome': 'completed', 'catalogue_same': True, 'ledger': 1},
                      'state_reapplied': {**rolled, 'list_md5': NEW_LIST_MD5, 'get_md5': NEW_GET_MD5, 'helpers': 2, 'ledger': 1},
                      'rollback_2': 'ok', 'state_rolled_back_2': rolled})
            for rid, *_r, want in RB_MUTANTS:
                r['rbmut:' + rid] = ({'outcome': 'raised', 'sqlstate': 'P0001', 'postcheck': True, 'want': 'red'} if want == 'red'
                                     else {'outcome': 'raised', 'sqlstate': '42501', 'postcheck': False, 'want': want} if want == 'refused'
                                     else {'outcome': 'completed', 'state_140000': True, 'want': want})
        return r
    cp = lambda d: json.loads(json.dumps(d))
    cases = []
    for mode in ['structure', 'controls'] + PART_MODES + ['cap']:
        cases.append((f'{mode}: all good', mode, env('W4263_RESULT', good(mode)), True))
    px2, px1 = PART_OF['X02_texts_squeezed_too'], PART_OF['X01_collapse_includes_line_breaks']
    m = good(px2); m['mutant:X02_texts_squeezed_too']['c04_texts_unchanged'] = 'PASS'
    cases.append((f'{px2}: a mutant not caught', px2, env('W4263_RESULT', m), green_ok))
    m = good(px2); m['mutant:X02_texts_squeezed_too']['applied'] = None
    cases.append((f'{px2}: a mutant not applied', px2, env('W4263_RESULT', m), False))
    m = good(px2); del m['mutant:X02_texts_squeezed_too']
    cases.append((f'{px2}: a mutant of the part missing from the result', px2, env('W4263_RESULT', m), False))
    for pm in PART_MODES:
        m = good(pm); m['mutant:N01_noop'] = {'applied': True}
        cases.append((f'{pm}: negative control applied', pm, env('W4263_RESULT', m), False))
    m = good(px2); m['fp_end'] = 'g'
    cases.append((f'{px2}: fingerprint differs', px2, env('W4263_RESULT', m), False))
    cases.append(('mutants: the unsplit mode is refused', 'mutants', env('W4263_RESULT', good(px2)), False))
    other = next(pm for pm in PART_MODES if pm != px2)
    cases.append((f'{other}: the output of {px2} given', other, env('W4263_RESULT', good(px2)), False))
    later = EXPECT_MUTANTS[px2][EXPECT_MUTANTS[px2].index('X02_texts_squeezed_too'):]
    m = good(px2); m['cut'] = {'before': 'X02_texts_squeezed_too', 'elapsed_ms': 22100}
    for mid in later:
        m['mutant:' + mid] = {'not_run': True, 'want': WANT[mid]}
    cases.append((f'{px2}: cut before X02 (the rest not run)', px2, env('W4263_RESULT', m), False))
    m = good(px2); m['cut'] = {'before': NEG[0], 'elapsed_ms': 22100}; m['mutant:' + NEG[0]] = {'not_run': True, 'want': 'not_applied'}
    cases.append((f'{px2}: cut before the negative control only', px2, env('W4263_RESULT', m), False))
    # 57014 as the transport returns it (envelope shape transcribed from ../backlog-4244/results-2026-11-14.txt:7427)
    t_out = json.dumps({'message': 'Failed to run sql query: ERROR:  57014: canceling statement due to statement timeout\nCONTEXT:  PL/pgSQL function inline_code_block line 3 at PERFORM\n'}) + '\nkt-sql: HTTP 400\n'
    t_fatal = json.dumps({'message': 'nas-sql: transport failure (exit 2): FATAL:  25P04: terminating connection due to transaction timeout'}) + '\nkt-sql: HTTP 599\n'
    cases.append((f'{px2}: ended by its statement bound (57014)', px2, t_out, False))
    cases.append((f'{px2}: ended by a session-ending limit', px2, t_fatal, False))
    bs = "psql:<stdin>:47: NOTICE:  00000: BLOCK_START 00:00:00.037424 10s\n"
    cases.append(('bound-probe: 57014, block start under 10s, wall 10.5 s', 'bound-probe', t_out + bs + 'wall_s=10.5\n', True))
    cases.append(('bound-probe: 57014, block start under 10s, wall 16.8 s (transport time)', 'bound-probe', t_out + bs + 'wall_s=16.8\n', True))
    cases.append(('bound-probe: 57014, block start under 10s, no wall time', 'bound-probe', t_out + bs, True))
    cases.append(('bound-probe: 57014 without the BLOCK_START notice', 'bound-probe', t_out + 'wall_s=10.2\n', False))
    cases.append(('bound-probe: 57014 with the guard bound in force at the block (3s)', 'bound-probe', t_out + bs.replace(' 10s', ' 3s'), False))
    cases.append(('bound-probe: 57014 at 3.1 s of wall time', 'bound-probe', t_out + bs + 'wall_s=3.1\n', False))
    cases.append(('bound-probe: two BLOCK_START lines', 'bound-probe', t_out + bs + bs, False))
    cases.append(('bound-probe: ended by a session-ending limit (25P04)', 'bound-probe', t_fatal, False))
    cases.append(('bound-probe: the final RAISE reached', 'bound-probe', env('W4263_BOUND_NOT_HIT', {'slept_s': PROBE_SLEEP_S}), False))
    cases.append(('bound-probe: HTTP 200', 'bound-probe', t_out.replace('HTTP 400', 'HTTP 200') + 'wall_s=10.2\n', False))
    cases.append(('bound-probe: 57014 twice-answered (two HTTP lines)', 'bound-probe', t_out + 'kt-sql: HTTP 400\n', False))
    cases.append(('bound-probe: another SQLSTATE', 'bound-probe', t_out.replace('57014: canceling statement due to statement timeout', '55P03: canceling statement due to lock timeout'), False))
    cases.append(('bound-probe: the guard refused', 'bound-probe', env('harness-w refuses to run: TEST DATABASE ONLY (test database marker absent)', {}), False))
    cases.append(('bound-probe: no answer (transport failure)', 'bound-probe', json.dumps({'message': 'transport failure'}) + '\nkt-sql: HTTP 599\n', False))
    c = good('controls'); c['controls_applied']['c11_read_log'] = 'FAIL: x'
    cases.append(('controls: a control fails', 'controls', env('W4263_RESULT', c), False))
    c = good('controls'); c['second_send']['sqlstate'] = 'P0001'
    cases.append(('controls: second send refused by something else', 'controls', env('W4263_RESULT', c), False))
    c = good('controls'); c['rbmut:R6_helper_not_dropped'] = {'outcome': 'completed', 'want': 'red'}
    cases.append(('controls: a rollback mutant completed', 'controls', env('W4263_RESULT', c), False))
    c = good('controls'); c['state_rolled_back']['helpers'] = 1
    cases.append(('controls: helper left after rollback', 'controls', env('W4263_RESULT', c), False))
    s = good('structure'); s['postcheck'] = 'ERROR 22P02'
    cases.append(('structure: post-check failed', 'structure', env('W4263_RESULT', s), False))
    cases.append(('structure: HTTP 200 (committed)', 'structure', env('W4263_RESULT', good('structure'), http='kt-sql: HTTP 200'), False))
    cases.append(('structure: another SQLSTATE', 'structure', env('W4263_RESULT', good('structure'), code='57014'), False))
    cases.append(('structure: the cap call given', 'structure', env('W4263_RESULT', good('cap')), False))
    cases.append((f'{px1}: MUTANT NOT RESTORED', px1, env('MUTANT NOT RESTORED X01_collapse_includes_line_breaks', {}), False))
    fx = {'mode': 'fixtures', 'fx': dict(FIXTURE_EXPECT), 'fx_state': {'list_md5': OLD_LIST_MD5, 'get_md5': OLD_GET_MD5}}
    cases.append(('fixtures: good', 'fixtures', env('W4263_FIXTURES', fx), True))
    f2 = cp(fx); f2['fx']['messages'] = 1
    cases.append(('fixtures: a count differs', 'fixtures', env('W4263_FIXTURES', f2), False))
    cases.append(('fixtures: the guard refused', 'fixtures', env('harness-w refuses to run: TEST DATABASE ONLY (test database marker absent)', {}), False))
    fails = 0
    for name, mode, raw, want in cases:
        _l, got = report(raw, mode)
        ok = got == want
        fails += not ok
        print(('ok   ' if ok else 'FAIL ') + f'report {name}: ok={got}, expected {want}')
    # the stage verdict over all parts
    allp = [env('W4263_RESULT', good(pm)) for pm in PART_MODES]
    m = good(px2); m['mutant:X02_texts_squeezed_too']['c04_texts_unchanged'] = 'PASS'
    missed = [env('W4263_RESULT', m) if pm == px2 else r for pm, r in zip(PART_MODES, allp)]
    vcases = [('all parts good', allp, True), ('all parts good, given in reverse order', allp[::-1], True),
              (f'{PART_MODES[-1]} missing', allp[:-1], False), (f'{PART_MODES[0]} missing', allp[1:], False),
              (f'{PART_MODES[0]} given twice, {PART_MODES[-1]} missing', [allp[0]] + allp[:-1], False),
              (f'a mutant not caught in {px2}', missed, green_ok), ('no output', [], False),
              ('a structure output added', allp + [env('W4263_RESULT', good('structure'))], False),
              (f'{px2} cut', [env('W4263_RESULT', {**good(pm), 'cut': {'before': NEG[0], 'elapsed_ms': 22100}}) if pm == px2 else r for pm, r in zip(PART_MODES, allp)], False),
              (f'{px2} ended by the server bound', [t_out if pm == px2 else r for pm, r in zip(PART_MODES, allp)], False)]
    for name, raws, want in vcases:
        _l, got = verdict(raws)
        ok = got == want
        fails += not ok
        print(('ok   ' if ok else 'FAIL ') + f'verdict {name}: ok={got}, expected {want}')
    return fails

OUTS.update({f'{REL}/{n}': h for n, h in HARNESSES.items()})
FACTS.update({'controls': CONTROLS, 'mutants': {m[0]: {'want': WANT[m[0]], 'primary': PRIMARY[m[0]]} for m in MUTS + CAPMUTS},
              'rollback_mutants': {r[0]: r[4] for r in RB_MUTANTS}, 'fixture_messages': len(FX), 'prod_postcheck_md5': md5(POSTCHECK),
              'mutant_parts': {pn: part for pn, part in zip(PART_NAMES, MUTANT_PARTS)},
              'part_budget_ms': PART_BUDGET_MS, 'part_estimate_ms': {pn: part_estimate_ms(part) for pn, part in zip(PART_NAMES, MUTANT_PARTS)}})
FACTS['files'] = {k: md5(v) for k, v in OUTS.items()}
OUTS[f'{REL}/catalog-facts.json'] = json.dumps(FACTS, indent=2) + '\n'


def selftest(green_ok=False):
    """the static checks (each mutation of a written text must turn them red), then the reporter on canned outputs"""
    cases = [
        ('C16: an access predicate dropped from get', 'mig', '   WHERE x.id = p_message_id AND x.owner_user_id = v_uid /*OWN:gm_msg*/\n', '   WHERE x.id = p_message_id\n'),
        ('C16: a reader edit beyond the list (texts squeezed too)', 'mig', "  IF v_text IS NOT NULL AND m.channel_kind = 'email' THEN", '  IF v_text IS NOT NULL THEN'),
        ('C16: a predicate weakened but its marker kept', 'mig', 'AND d.is_confirmed /*CONF:gm_deal*/', 'AND true /*CONF:gm_deal*/'),
        ('C16: list frame moved to v 2', 'mig', "      'kind', 'keepr.list_deal_messages',\n      'v', 1,\n", "      'kind', 'keepr.list_deal_messages',\n      'v', 2,\n"),
        ('C16: a flag key added to list rows', 'mig', "/*SNIPPET:strip_first*/\n", "/*SNIPPET:strip_first*/\n          'body_spaces_shortened', false,\n"),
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
    for name, f, o_, n_ in [
            ('cap stage: the hosted refusal removed', 'harness-w-cap.sql', REFUSE_HOSTED, ''),
            ('cap stage: the dry-run marker check removed', 'harness-w-cap.sql', f"  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {NAS_MARKER}) THEN", '  IF false THEN'),
            ('cap stage: the test database guard instead', 'harness-w-cap.sql', REFUSE_HOSTED, f"  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {GUARD_B}) THEN RAISE EXCEPTION 'x'; END IF;\n"),
            ('controls stage: the cap fixture added', 'harness-w-controls.sql', 'DO $fp140$', LIB['cap'] + 'DO $fp140$'),
            *[(f'{pn}: the negative control removed', pn, mut_block(*MUT_BY_ID[NEG[0]], CONTROLS, timed=True), '') for pn in PART_NAMES],
            (f'{PART_NAMES[0]}: a mutant of another part added', PART_NAMES[0], mut_block(*MUT_BY_ID[NEG[0]], CONTROLS, timed=True),
             mut_block(*MUT_BY_ID[MUTANT_PARTS[-1][0]], CONTROLS, timed=True) + mut_block(*MUT_BY_ID[NEG[0]], CONTROLS, timed=True)),
            (f'{PART_NAMES[-1]}: its WAL record removed', PART_NAMES[-1], WAL_END, ''),
            ('harness-w-structure.sql: a body of two 120,000-character repeats', 'harness-w-structure.sql', "repeat('a', 59990)", "repeat('a', 120000) || repeat('b', 120000)"),
            *[(f'{pn}: the dry-run-only refusal removed', pn, REFUSE_HOSTED_PARTS, '') for pn in PART_NAMES],
            (f'{PART_NAMES[0]}: the test database guard instead of the dry-run guard', PART_NAMES[0], REFUSE_HOSTED_PARTS,
             f"  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {GUARD_B}) THEN RAISE EXCEPTION 'x'; END IF;\n"),
            *[(f'{pn}: a session-ending limit added (transaction_timeout)', pn, BOUND_LINE, BOUND_LINE + "SET LOCAL transaction_timeout = '30s';\n") for pn in PART_NAMES],
            ('harness-w-controls.sql: a session-ending limit added (idle_in_transaction_session_timeout)', 'harness-w-controls.sql',
             "SET LOCAL lock_timeout = '3s';\n", "SET LOCAL lock_timeout = '3s';\nSET LOCAL idle_in_transaction_session_timeout = '30s';\n"),
            *[(f'{pn}: the statement bound removed', pn, BOUND_LINE, '') for pn in PART_NAMES],
            (f'{PART_NAMES[0]}: the statement bound set after the state check', PART_NAMES[0], BOUND_LINE + 'DO $state4263w$', 'DO $state4263w$'),
            (f'{PART_NAMES[1]}: the statement bound raised to 240 s', PART_NAMES[1], BOUND_LINE, "SET LOCAL statement_timeout = '240s';\n"),
            *[(f'{pn}: the cut check before one mutant removed', pn, "  IF NOT cut AND clock_timestamp() - now() > interval '22 seconds' THEN   /*CUT:check*/\n",
               "  IF false THEN\n") for pn in PART_NAMES],
            *[(f'{pn}: the cut threshold moved past the bound (26 s)', pn, "interval '22 seconds' THEN   /*CUT:check*/", "interval '26 seconds' THEN   /*CUT:check*/") for pn in PART_NAMES],
            (f'{PROBE_NAME}: the bound removed', PROBE_NAME, PROBE_BOUND_LINE, ''),
            (f'{PROBE_NAME}: a session-ending limit instead of the bound', PROBE_NAME, PROBE_BOUND_LINE, "SET LOCAL transaction_timeout = '10s';\n"),
            (f'{PROBE_NAME}: a sleep shorter than the bound', PROBE_NAME, f'pg_sleep({PROBE_SLEEP_S})', 'pg_sleep(5)'),
            (f'{PROBE_NAME}: a sleep of 40 s (past the 30 s call limit)', PROBE_NAME, f'pg_sleep({PROBE_SLEEP_S})', 'pg_sleep(40)'),
            (f'{PROBE_NAME}: a write added', PROBE_NAME, 'DO $probe4263w$', 'CREATE TEMP TABLE x (a int);\nDO $probe4263w$'),
            (f'{PROBE_NAME}: the bound set before the guard', PROBE_NAME, GUARD_BLOCK + PROBE_BOUND_LINE, PROBE_BOUND_LINE + GUARD_BLOCK),
            (f'{PROBE_NAME}: the guard bound removed', PROBE_NAME, PROBE_HEAD, "SET LOCAL lock_timeout = '3s';\n"),
            (f'{PROBE_NAME}: lock_timeout removed', PROBE_NAME, PROBE_HEAD, f"SET LOCAL statement_timeout = '{PROBE_GUARD_S}s';\n"),
            (f'{PROBE_NAME}: the sleep moved out of the handler block', PROBE_NAME, PROBE_UNIT, f'  PERFORM pg_sleep({PROBE_SLEEP_S});\n'),
            (f'{PROBE_NAME}: the BLOCK_START notice removed', PROBE_NAME, PROBE_NOTICE, ''),
            (f'{PROBE_NAME}: a WHEN query_canceled handler added', PROBE_NAME, '  EXCEPTION WHEN OTHERS THEN\n', '  EXCEPTION WHEN query_canceled THEN NULL;\n  WHEN OTHERS THEN\n'),
            (f'{PROBE_NAME}: the test database guard removed', PROBE_NAME, GUARD_B, 'true'),
            ('fixtures stage: the test database guard removed', 'harness-w-fixtures.sql', GUARD_B, 'true')]:
        h = dict(HARNESSES)
        if h[f].count(o_) < 1:
            print(f'FAIL MUTATION NOT APPLIED {name}')
            fails += 1
            continue
        h[f] = h[f].replace(o_, n_, 1)
        print(f'MUTATION APPLIED {name}')
        pr = stage_problems(h)
        fails += 0 if pr else 1
        print(('ok   red: ' if pr else 'FAIL stayed green: ') + name + (f' -> {pr[0]}' if pr else ''))
    # the partition: every real mutant in exactly one part, within the budget
    base_p = partition_problems(MUTANT_PARTS)
    print(('ok   ' if not base_p else 'FAIL ') + f'partition as written green ({len(base_p)} problems)')
    fails += 1 if base_p else 0
    victim = MUTANT_PARTS[1][0]
    for name, parts, cost in [
            (f'{victim} dropped from every part', [[m for m in part if m != victim] for part in MUTANT_PARTS], None),
            (f'{victim} duplicated into {PART_MODES[0]}', [MUTANT_PARTS[0] + [victim]] + MUTANT_PARTS[1:], None),
            ('the negative control listed in a part', [MUTANT_PARTS[0] + [NEG[0]]] + MUTANT_PARTS[1:], None),
            ('the cap mutant listed in a part', [MUTANT_PARTS[0] + [CAPMUTS[0][0]]] + MUTANT_PARTS[1:], None),
            ('all mutants in one part (over the budget)', [[m for part in MUTANT_PARTS for m in part]], None),
            (f'{victim} without a cost class', MUTANT_PARTS, {k: v for k, v in MUTANT_COST.items() if k != victim})]:
        if parts == MUTANT_PARTS and cost is None:
            print(f'FAIL MUTATION NOT APPLIED partition: {name}')
            fails += 1
            continue
        print(f'MUTATION APPLIED partition: {name}')
        pr = partition_problems(parts, cost)
        fails += 0 if pr else 1
        print(('ok   red: ' if pr else 'FAIL stayed green: ') + 'partition: ' + name + (f' -> {pr[0]}' if pr else ''))
    fails += report_selftest(green_ok)
    fails += m1_selftest(HARNESSES)
    print('selftest: OK' if fails == 0 else f'selftest: {fails} FAILED')
    return 1 if fails else 0


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[:1] == ['check']:
        _cs = _ilu.spec_from_file_location('call_shape4263', os.path.join(HERE, '..', 'backlog-4263-sync2-t', 'call_shape.py'))
        call_shape = _ilu.module_from_spec(_cs); _cs.loader.exec_module(call_shape)
        _classes = {'harness-w-fixtures.sql': 'rolled_back', 'harness-w-structure.sql': 'rolled_back', 'harness-w-controls.sql': 'rolled_back', 'harness-w-mutants-1.sql': 'rolled_back', 'harness-w-mutants-2.sql': 'rolled_back', 'harness-w-mutants-3.sql': 'rolled_back', 'harness-w-mutants-4.sql': 'rolled_back', 'harness-w-bound-probe.sql': 'rolled_back', 'harness-w-cap.sql': 'rolled_back', 'apply-20261123180000.sql': 'commits', 'rollback-20261123180000.sql': 'commits', 'dryrun-foreign-rows.sql': 'fragment'}
        assert _classes == CALL_CLASSES, 'the classes written in check differ from CALL_CLASSES'
        if not call_shape.gen_check(HERE, {'harness-w-fixtures.sql': 'rolled_back', 'harness-w-structure.sql': 'rolled_back', 'harness-w-controls.sql': 'rolled_back', 'harness-w-mutants-1.sql': 'rolled_back', 'harness-w-mutants-2.sql': 'rolled_back', 'harness-w-mutants-3.sql': 'rolled_back', 'harness-w-mutants-4.sql': 'rolled_back', 'harness-w-bound-probe.sql': 'rolled_back', 'harness-w-cap.sql': 'rolled_back', 'apply-20261123180000.sql': 'commits', 'rollback-20261123180000.sql': 'commits', 'dryrun-foreign-rows.sql': 'fragment'}):
            sys.exit(1)
        print('\n'.join(SHOW))
        bad = [k for k, v in OUTS.items() if not os.path.exists(os.path.join(REPO, k)) or open(os.path.join(REPO, k), encoding='utf-8').read() != v]
        print('differs: ' + ', '.join(bad) if bad else 'all generated files match')
        sys.exit(1 if bad else 0)
    if a[:1] == ['selftest']:
        sys.exit(selftest(green_ok=a[1:2] == ['--control-green-ok']))
    if a[:1] == ['verdict']:
        lines, ok = verdict([open(f, encoding='utf-8').read() for f in a[1:]])
        print('\n'.join(lines))
        sys.exit(0 if ok else 1)
    if a[:1] == ['report']:
        lines, ok = report(open(a[1], encoding='utf-8').read(), a[2] if len(a) > 2 else 'controls')
        print('\n'.join(lines))
        sys.exit(0 if ok else 1)
    for k, v in OUTS.items():
        with open(os.path.join(REPO, k), 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(v)
    print(json.dumps(FACTS, indent=1))
