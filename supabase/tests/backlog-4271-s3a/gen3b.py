#!/usr/bin/env python3
"""BACKLOG-4271 step 3, S3-A part 2: migration 20261209110000 (message scope storage) and its staged controls.

Writes, from lib/v3b-ddl.sql, lib/v3b-functions.sql and the two statements of 20261203100000 it replaces:

  supabase/migrations/20261209110000_backlog_4271_message_scope_storage.sql   the migration
  apply-20261209110000.sql      the migration text unchanged, then its ledger row (one call)
  rollback-20261209110000.sql   cloud_tombstone and cloud_list_install_rows back byte for byte; new objects dropped
  harness-s3b-*.sql             the staged controls (each ends in RAISE: nothing persists). Each runs the apply text of
                                20261209100000 first (the dry-run database holds it only during a committing sitting)
  two-session/tsb-*.sql         the two-session pairs (dry-run database only)
  cap-erase/*.sql               the C-CAP-ERASE fixture (COMMITTING setup/teardown with dry-run twins) and its measure
  README-v3b.md

The kit pieces (guard, helpers, fixture, unit shape, reporter) are imported from gen.py, whose outputs this file never
changes.

`python3 gen3b.py`             writes the files
`python3 gen3b.py check`       regenerates in memory and fails if any written file differs, or a static rule is red
`python3 gen3b.py bodies`      prints every body md5 and every mutant md5
`python3 gen3b.py report <answer> <stage> [<controls-fix answer>]`   reads one saved answer (OK / NOT OK, exit 0 / 1)
`python3 gen3b.py cpair <name> <s1 answer> <s2 answer>`   a two-session pair's verdict
`python3 gen3b.py predictions`  the predicted red units of every mutant (written before any send)
`python3 gen3b.py selftest [--control-green-ok]`
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen as A  # noqa: E402  (the 20261209100000 generator: its module-level texts only; its main never runs on import)

md5, rd, lit, once, statement, body = A.md5, A.rd, A.lit, A.once, A.statement, A.body
REL, REPO, HERE = A.REL, A.REPO, A.HERE
V = '20261209110000'
NAME = 'backlog_4271_message_scope_storage'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
VA = A.V
assert VA == '20261209100000'

# ------------------------------------------------------------------------------------------------ the two replaced statements
TOMB_SIG = 'public.cloud_tombstone(uuid,uuid,text,uuid[])'
LIST_SIG = 'public.cloud_list_install_rows(uuid,uuid,text,uuid,integer)'
_m1 = rd(A.M1)
OLD = {
    TOMB_SIG: statement(_m1, 'CREATE OR REPLACE FUNCTION public.cloud_tombstone(p_expected_user_id uuid',
                        ['REVOKE ALL ON FUNCTION public.cloud_tombstone(uuid, uuid, text, uuid[]) FROM PUBLIC, anon, authenticated, service_role;',
                         'GRANT EXECUTE ON FUNCTION public.cloud_tombstone(uuid, uuid, text, uuid[]) TO authenticated;']),
    LIST_SIG: statement(_m1, 'CREATE OR REPLACE FUNCTION public.cloud_list_install_rows(',
                        ['REVOKE ALL ON FUNCTION public.cloud_list_install_rows(uuid, uuid, text, uuid, integer) FROM PUBLIC, anon, authenticated, service_role;',
                         'GRANT EXECUTE ON FUNCTION public.cloud_list_install_rows(uuid, uuid, text, uuid, integer) TO authenticated;']),
}
OLD_MD5 = {TOMB_SIG: 'dbbeb05a945a1a0bebb638db8254f37c', LIST_SIG: 'a6946f271a8d9492595d36dbf4b51f11'}
for _k, _s in OLD.items():
    assert md5(body(_s)) == OLD_MD5[_k], ('the replaced body moved', _k, md5(body(_s)))

# The new kind of each is a separate branch placed before the deal join (a 'scope_message' arm of the existing CASE /
# VALUES would join cloud_deals and find nothing). Every other byte of the two statements stays as 20261203100000 wrote it.
TOMB_EDITS = [
    ('/*BODY:4263-4a*/\nDECLARE v_uid uuid := auth.uid(); v_tab text;', '/*BODY:4271-s3b*/\nDECLARE v_uid uuid := auth.uid(); v_tab text;'),
    ("        v_fence uuid[] := '{}'; v_now timestamptz;\n",
     "        v_fence uuid[] := '{}'; v_now timestamptz; v_ids uuid[]; v_live uuid[];\n"),
    ("                       WHEN 'file' THEN 'cloud_message_files' END;\n",
     "                       WHEN 'file' THEN 'cloud_message_files' WHEN 'scope_message' THEN 'cloud_messages' END;\n"),
    ("  EXECUTE format(\n    'SELECT array_agg(x.id) FROM (SELECT d.id FROM public.cloud_deals d",
     """  IF p_kind = 'scope_message' THEN                                                           /*TOMB:scope*/
    -- deal-less copies (ids = cloud_messages.id) of this computer's own messages: locked in key order first, no deal
    -- locked, no level, entitlement or switch gate
    SELECT coalesce(array_agg(x.id), '{}') INTO v_ids FROM (
      SELECT m.id FROM public.cloud_messages m
       WHERE m.owner_user_id = v_uid                                                           /*OWNER:scope_tombstone*/
         AND m.source_install_id = p_source_install_id                                         /*INSTALL:scope_tombstone*/
         AND m.id = ANY (p_cloud_ids)
       ORDER BY m.source_install_id, m.channel_kind, m.local_message_id FOR UPDATE) x;          /*TOMB:scope_lock*/
    SELECT coalesce(array_agg(m.id), '{}') INTO v_live FROM public.cloud_messages m
     WHERE m.id = ANY (v_ids) AND m.scope_reason = 'all' AND m.removed_at IS NULL;
    UPDATE public.cloud_messages m SET scope_reason = 'none', scope_content_hash = NULL, updated_at = now()
     WHERE m.id = ANY (v_live);                                                                /*TOMB:scope_clear*/
    -- a copy no live deal link holds goes, with its files; one a deal link holds stays as a deal message
    v_fence := public._cloud_message_orphans(v_uid, v_live);                                   /*TOMB:scope_orphans*/
    FOREACH v_id IN ARRAY p_cloud_ids LOOP
      out := out || jsonb_build_object('cloud_id', v_id, 'status',
               CASE WHEN v_id = ANY (v_live) THEN 'removed' WHEN v_id = ANY (v_ids) THEN 'unchanged' ELSE 'not_found' END);
    END LOOP;
    PERFORM public._cloud_fence_unreferenced(v_uid, v_fence);
    RETURN jsonb_build_object('ok', true, 'results', out);
  END IF;
  EXECUTE format(
    'SELECT array_agg(x.id) FROM (SELECT d.id FROM public.cloud_deals d"""),
]
LIST_EDITS = [
    ('/*BODY:4263-4a*/\nDECLARE v_uid uuid := auth.uid(); v_limit integer;', '/*BODY:4271-s3b*/\nDECLARE v_uid uuid := auth.uid(); v_limit integer;'),
    ("  IF p_source_install_id IS NULL OR p_kind IS NULL THEN RETURN jsonb_build_object('ok', false, 'error', 'invalid_input'); END IF;\n",
     """  IF p_source_install_id IS NULL OR p_kind IS NULL THEN RETURN jsonb_build_object('ok', false, 'error', 'invalid_input'); END IF;
  IF p_kind = 'scope_message' THEN                                                            /*LIST:scope*/
    -- this computer's deal-less copies (level 'all'); one written before the latest raise is listed removed (it is not
    -- readable until it is sent again)
    v_limit := least(greatest(coalesce(p_limit, 1000), 1), 1000);
    SELECT coalesce(jsonb_agg(jsonb_build_object('cloud_id', x.id, 'channel_kind', x.channel_kind, 'local_id', x.local_message_id,
                                                 'content_hash', x.scope_content_hash, 'version', x.scope_version, 'removed', x.removed)
                              ORDER BY x.id), '[]'::jsonb),
           count(*)::integer, (array_agg(x.id ORDER BY x.id DESC))[1]
      INTO v_rows, v_n, v_last
      FROM (SELECT m.id, m.channel_kind, m.local_message_id, m.scope_content_hash, m.scope_version,
                   coalesce(m.removed_at IS NOT NULL OR m.scope_written_at IS NULL
                            OR m.scope_written_at < (SELECT s.scope_raised_at FROM public.cloud_autosave_settings s WHERE s.user_id = v_uid),
                            false) AS removed                                                  /*LIST:scope_stale*/
              FROM public.cloud_messages m
             WHERE m.owner_user_id = v_uid                                                    /*OWNER:scope_list*/
               AND m.source_install_id = p_source_install_id AND m.scope_reason = 'all'
               AND (p_after IS NULL OR m.id > p_after)
             ORDER BY m.id LIMIT v_limit) x;
    RETURN jsonb_build_object('ok', true, 'rows', v_rows, 'next_after', CASE WHEN v_n = v_limit THEN v_last END);
  END IF;
"""),
]


def edited(stmt, edits, what):
    for a, b in edits:
        once(stmt, a, f'{what}: {a[:60]}')
        stmt = stmt.replace(a, b)
    return stmt


REPLACED = edited(OLD[TOMB_SIG], TOMB_EDITS, 'tombstone') + '\n\n' + edited(OLD[LIST_SIG], LIST_EDITS, 'list') + '\n'
DDL = rd(f'{REL}/lib/v3b-ddl.sql')
_fsrc = rd(f'{REL}/lib/v3b-functions.sql')
once(_fsrc, '@@REPLACED@@\n', 'replaced marker')
FUNCS = _fsrc.replace('@@REPLACED@@\n',
                      '-- ============================================================================ replaced: cloud_tombstone (kind scope_message) and cloud_list_install_rows (kind scope_message)\n'
                      + REPLACED)
assert '@@' not in FUNCS
# name -> (regprocedure text, security definer, the one API role holding EXECUTE or None)
FN = {
    '_cloud_scope_future_skew': ('public._cloud_scope_future_skew()', False, None),
    '_cloud_scope_arm': ('public._cloud_scope_arm(text,integer,integer,timestamp with time zone,text,timestamp with time zone,timestamp with time zone)', False, None),
    'cloud_upsert_scope_messages': ('public.cloud_upsert_scope_messages(uuid,uuid,jsonb)', True, 'authenticated'),
    'cloud_tombstone': (TOMB_SIG, True, 'authenticated'),
    'cloud_list_install_rows': (LIST_SIG, True, 'authenticated'),
    'cloud_scope_erase_owners': ('public.cloud_scope_erase_owners(uuid,boolean)', True, 'service_role'),
    'cloud_scope_erase': ('public.cloud_scope_erase(uuid,uuid,boolean,integer)', True, 'service_role'),
}
NEW_FN = [k for k in FN if FN[k][0] not in OLD]
STMT = {}
for _m in re.finditer(r'^CREATE OR REPLACE FUNCTION public\.(\w+)\(', FUNCS, re.M):
    _n = _m.group(1)
    _b = FUNCS.index('$f$;', FUNCS.index('AS $f$', _m.start()) + 6) + 4
    STMT[_n] = FUNCS[_m.start():_b]
assert list(STMT) == list(FN), (list(STMT), list(FN))
BODY_MD5 = {n: md5(body(s)) for n, s in STMT.items()}
for _n, (_sig, _def, _role) in FN.items():
    _s = STMT[_n]
    assert ('SECURITY DEFINER' in _s.split('AS $f$')[0]) == _def, _n
    assert "SET search_path = ''" in _s.split('AS $f$')[0], _n
    assert re.search(r'^REVOKE ALL ON FUNCTION public\.' + re.escape(_n) + r'\([^)]*\) FROM PUBLIC, anon, authenticated, service_role;$', FUNCS, re.M), _n
    _g = re.findall(r'^GRANT EXECUTE ON FUNCTION public\.' + re.escape(_n) + r'\([^)]*\) TO (\w+);$', FUNCS, re.M)
    assert _g == ([_role] if _role else []), (_n, _g)
    if _def:   # every SECURITY DEFINER function checks its caller inside
        assert ("auth.uid()" in body(_s)) or ("auth.role() IS DISTINCT FROM 'service_role'" in body(_s)), ('no caller check', _n)
    if _role == 'service_role':
        assert "IF auth.role() IS DISTINCT FROM 'service_role' THEN" in body(_s), ('service_role caller check', _n)
# the job-role bodies write none of the 19 relations of service-role-revoke-4265.test.ts (they read the settings row and
# fence blobs only through _cloud_fence_unreferenced, as cloud_blob_erase_scrub does)
WRITE = r'(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|TRUNCATE)\s+(?:public\.)?'
for _n, (_sig, _def, _role) in FN.items():
    if _role == 'service_role':
        _hit = [r for r in A.REL19 if re.search(WRITE + r + r'\b', body(STMT[_n]))]
        assert not _hit, ('a service_role body writes one of the 19 relations', _n, _hit)
# scope_step_at: written only by cloud_scope_erase_owners, only in its live branch
for _n in STMT:
    _w = re.findall(r'scope_step_at\s*=', body(STMT[_n]))
    assert (len(_w) == 1) == (_n == 'cloud_scope_erase_owners') and len(_w) <= 1, ('scope_step_at written', _n)
# scope_version only rises
for _m in re.finditer(r'scope_version\s*=\s*([^,\n]*)', FUNCS):
    assert _m.group(1).strip() == 'm.scope_version + 1', ('scope_version written other than +1', _m.group(0))
# every arm decision goes through the one helper
for _n in ('cloud_scope_erase_owners', 'cloud_scope_erase'):
    assert 'make_interval' not in body(STMT[_n]) and 'scope_lowered_at' in body(STMT[_n]), _n
# public function bodies (database-wide) that may name these words after this migration
NAMERS = {
    'scope_step_at': ['_cloud_erase_job_live', 'cloud_scope_erase_owners'],
    'scope_written_at': ['cloud_list_install_rows', 'cloud_scope_erase', 'cloud_scope_erase_owners',
                         'cloud_upsert_scope_messages'],
    'scope_content_hash': ['cloud_list_install_rows', 'cloud_scope_erase', 'cloud_tombstone', 'cloud_upsert_scope_messages'],
    '_cloud_scope_arm': ['cloud_scope_erase', 'cloud_scope_erase_owners'],
    '_cloud_scope_future_skew': ['_cloud_scope_arm', 'cloud_upsert_scope_messages'],
}
for _w, _names in NAMERS.items():
    _got = sorted(n for n in STMT if _w in body(STMT[n]) and n != _w)
    assert _got == sorted(n for n in _names if n in STMT), ('namers differ from the bodies', _w, _got)


def regp(n):
    return FN[n][0]


NEW_COLS = [('cloud_messages', 'scope_content_hash', 'text'), ('cloud_messages', 'scope_version', 'bigint'),
            ('cloud_messages', 'scope_written_at', 'timestamp with time zone')]
NEW_CONS = ['cloud_messages_scope_content_hash_ck', 'cloud_messages_scope_version_ck', 'cloud_messages_scope_all_ck']
NEW_IDX = 'cloud_messages_scope_owner_idx'

# ------------------------------------------------------------------------------------------------ pre-check and post-check
# Catalogue only before the first refusal: a database without 20261209100000 (or with this migration) is refused before
# any statement names a column this migration or 20261209100000 adds.
PRE = f"""DO $pre4271s3b$
DECLARE r record; bad text[] := '{{}}'; v text;
BEGIN
  FOR r IN SELECT * FROM (VALUES
{(','+chr(10)).join(f"      ('{s}', '{OLD_MD5[s]}')" for s in OLD)}
    ) x(sig, want) LOOP
    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.sig));
    IF v IS DISTINCT FROM r.want THEN bad := bad || (r.sig || ' ' || coalesce(v, 'missing')); END IF;
  END LOOP;
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{VA}')
     OR pg_catalog.to_regprocedure('public._cloud_scope_ready()') IS NULL
     OR pg_catalog.to_regprocedure('public._cloud_off_inline_max_bytes()') IS NULL THEN
    bad := bad || 'ledger and objects of {VA}'::text;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a
              WHERE a.attrelid = pg_catalog.to_regclass('public.cloud_messages')
                AND a.attname IN ({', '.join(f"'{c}'" for _, c, _ in NEW_COLS)}) AND NOT a.attisdropped)
     OR pg_catalog.to_regclass('public.{NEW_IDX}') IS NOT NULL
     OR {' OR '.join(f"pg_catalog.to_regprocedure('{regp(n)}') IS NOT NULL" for n in NEW_FN)} THEN
    bad := bad || 'objects of {V} already present'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'BACKLOG-4271 S3-A {V}: the database is not at the state this migration needs: %', bad;
  END IF;
END
$pre4271s3b$;
"""


def fn_rows():
    rows = []
    for n, (sig, sd, role) in FN.items():
        o = f"pg_catalog.to_regprocedure('{sig}')"
        rows.append(f"('{n} body', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {o}) IS NOT DISTINCT FROM '{BODY_MD5[n]}')")
        rows.append(f"('{n} definer owner config', (SELECT p.prosecdef = {str(sd).lower()} AND p.proowner::regrole::text = 'postgres' "
                    f"AND p.proconfig = ARRAY['search_path=\"\"'] FROM pg_catalog.pg_proc p WHERE p.oid = {o}) IS TRUE)")
        for r in ('public', 'anon', 'authenticated', 'service_role'):
            want = 'true' if r == role else 'false'
            rows.append(f"('{n} execute {r}', has_function_privilege('{r}', {o}, 'EXECUTE') = {want})")
    return rows


def post_rows():
    rows = fn_rows()
    for t, c, ty in NEW_COLS:
        rows.append(f"('{t}.{c} type', (SELECT pg_catalog.format_type(a.atttypid, a.atttypmod) FROM pg_catalog.pg_attribute a "
                    f"WHERE a.attrelid = 'public.{t}'::regclass AND a.attname = '{c}' AND NOT a.attisdropped) IS NOT DISTINCT FROM '{ty}')")
        for r in ('anon', 'authenticated', 'service_role'):
            rows.append(f"('{t}.{c} no write {r}', NOT has_column_privilege('{r}', 'public.{t}', '{c}', 'INSERT') "
                        f"AND NOT has_column_privilege('{r}', 'public.{t}', '{c}', 'UPDATE'))")
    for k in NEW_CONS:
        rows.append(f"('{k}', EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conrelid = 'public.cloud_messages'::regclass AND k.conname = '{k}' "
                    f"AND k.contype = 'c' AND k.convalidated))")
    rows.append(f"('{NEW_IDX}', EXISTS (SELECT 1 FROM pg_catalog.pg_index i WHERE i.indexrelid = pg_catalog.to_regclass('public.{NEW_IDX}') "
                "AND i.indrelid = 'public.cloud_messages'::regclass AND i.indisvalid))")
    for r in ('anon', 'authenticated'):
        rows.append(f"('cloud_messages no truncate {r}', NOT has_table_privilege('{r}', 'public.cloud_messages', 'TRUNCATE'))")
    for w, names in NAMERS.items():
        got = ("(SELECT coalesce(array_agg(p.proname::text ORDER BY p.proname::text), '{}') FROM pg_catalog.pg_proc p "
               f"WHERE p.pronamespace = 'public'::regnamespace AND p.proname::text <> '{w}' AND p.prosrc LIKE '%{w.replace('_', chr(92) + '_')}%')")
        rows.append(f"('bodies naming {w}', {got} = ARRAY[{', '.join(repr(n) for n in sorted(names))}]::text[])")
    rows.append("('bodies writing scope_step_at', (SELECT coalesce(array_agg(p.proname::text ORDER BY p.proname::text), '{}') FROM pg_catalog.pg_proc p "
                "WHERE p.pronamespace = 'public'::regnamespace AND strpos(p.prosrc, 'scope_step_at = ') > 0) = ARRAY['cloud_scope_erase_owners']::text[])")
    rows.append("('switch messages_all off', (SELECT w.messages_all FROM public.cloud_release_switches w WHERE w.id) IS FALSE)")
    return rows


POST = f"""DO $post4271s3b$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
    {(','+chr(10)+'    ').join(post_rows())}) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'POST-CHECK {V} FAILED: %', bad;
  END IF;
END
$post4271s3b$;
"""

HEADER = f"""-- ============================================================================
-- Migration {V}: message scope storage (BACKLOG-4271 step 3, S3-A part 2)
-- Generated by {REL}/gen3b.py from {REL}/lib/v3b-*.sql and 20261203100000; do not hand-edit.
--
-- cloud_messages: scope_content_hash (64 hex), scope_version (0 and up), scope_written_at; CHECK: a level-'all' copy has
--   both; index on an owner's live level-'all' copies by message time.
-- New functions: cloud_upsert_scope_messages (authenticated; writes deal-less copies at level 'all', inside the stored
--   window per channel, with a message time; new rows at version 1); cloud_scope_erase_owners, cloud_scope_erase
--   (service_role; the erase job's scope round: copies past their window or written before a lower); _cloud_scope_arm
--   (no API role).
-- Replaced functions (pre-check: each at its 20261203100000 body): cloud_tombstone and cloud_list_install_rows, each with
--   a separate branch for the kind 'scope_message' (this computer's deal-less copies, by cloud_messages.id); every
--   other kind unchanged.
-- The writer refuses while cloud_release_switches.messages_all or messages_upload is off (feature_off).
-- cloud_scope_erase_owners writes cloud_blob_erase_runs.scope_step_at on a live run (read by _cloud_erase_job_live): it
--   shows the scope round started on a live run, not that its work succeeded.
-- Lock order: the settings row first (writer FOR SHARE; erase FOR SHARE SKIP LOCKED), then messages in key order.
-- Every statement runs inside the one transaction; lock_timeout 3s first.
-- Rollback: {REL}/rollback-{V}.sql
-- ============================================================================

SET LOCAL lock_timeout = '3s';

"""
MIGRATION = HEADER + PRE + '\n' + DDL + '\n' + FUNCS + '\n' + POST

APPLY = f"""-- apply-{V}.sql (generated by {REL}/gen3b.py; do not hand-edit)
-- Migration: {MIG}  file md5 {md5(MIGRATION)}
-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.
-- Re-run: the pre-check refuses (the replaced bodies are no longer the old ones) and the whole call rolls back.

{MIGRATION}
INSERT INTO supabase_migrations.schema_migrations (version, name, statements)
VALUES ('{V}', '{NAME}', ARRAY[]::text[]);
"""

# Rollback: bodies first (catalogue only), so a database without this migration is refused before a new column is named;
# then any level-'all' copy (it depends on this migration's writer and erase) refuses.
# S3-B V_4a (BACKLOG-4271 PR-B1) depends on this migration: this rollback refuses while V_4a's ledger row or its helper
# exists. The version is a PLACEHOLDER until claimed; gen4a.py asserts V4A_DEPENDENT equals its version (re-stamp both).
V4A_DEPENDENT = '20261210110000'
RB_PRE = f"""DO $pre4271s3brb$
DECLARE bad text[] := '{{}}'; v text;
BEGIN
{chr(10).join(f"  v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{FN[n][0]}'));{chr(10)}  IF v IS DISTINCT FROM '{BODY_MD5[n]}' THEN bad := bad || ('{n} ' || coalesce(v, 'missing')); END IF;" for n in FN)}
  -- {V4A_DEPENDENT} (S3-B V_4a; V_4b builds on this migration and refuses V_4a's rollback while applied): refused while it is applied
  IF pg_catalog.to_regprocedure('public._mcp_scope_account_of(uuid)') IS NOT NULL
     OR EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V4A_DEPENDENT}') THEN
    bad := bad || '{V4A_DEPENDENT} is applied: roll it back first'::text;
  END IF;
  -- bodies first: a database without {V} (its columns absent) is refused here, before any statement names a new column
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
  IF EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.scope_reason = 'all') THEN
    bad := bad || 'a level-all copy is stored'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
END
$pre4271s3brb$;
"""
RB_DROP = '\n'.join(
    [f"DROP FUNCTION public.{n}({FN[n][0].split('(', 1)[1]};" for n in reversed(NEW_FN)]
    + [f'DROP INDEX public.{NEW_IDX};']
    + [f'ALTER TABLE public.cloud_messages DROP CONSTRAINT {k};' for k in reversed(NEW_CONS)]
    + [f'ALTER TABLE public.cloud_messages DROP COLUMN {c};' for _, c, _ in reversed(NEW_COLS)])
RB_POST = f"""DO $post4271s3brb$
DECLARE bad text[];
BEGIN
  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES
{(','+chr(10)).join(f"    ('{s} body', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{s}')) IS NOT DISTINCT FROM '{OLD_MD5[s]}')" for s in OLD)},
{(','+chr(10)).join(f"    ('{n} gone', pg_catalog.to_regprocedure('{regp(n)}') IS NULL)" for n in NEW_FN)},
    ('index gone', pg_catalog.to_regclass('public.{NEW_IDX}') IS NULL),
    ('columns gone', NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'public.cloud_messages'::regclass
                   AND a.attname IN ({', '.join(f"'{c}'" for _, c, _ in NEW_COLS)}) AND NOT a.attisdropped)),
    ('ledger', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations WHERE version = '{V}'))) c(k, ok)
   WHERE c.ok IS NOT TRUE;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'ROLLBACK POST-CHECK {V} FAILED: %', bad;
  END IF;
END
$post4271s3brb$;
"""
ROLLBACK = f"""-- rollback-{V}.sql (generated by {REL}/gen3b.py; do not hand-edit)
-- Undoes {MIG}: puts back the statements of cloud_tombstone and cloud_list_install_rows (20261203100000) byte for byte with
-- their grants, drops the new functions, the index, the constraints and the three columns, and removes the ledger row.
-- Pre-check: every body is the one {V} wrote (checked first, so a database without it is refused before a new column is
-- named); no level-'all' copy stored. Else nothing changes. Post-check: the two old bodies; the new objects gone; no
-- ledger row. Roll this back before {VA} (whose rollback refuses while this one is applied).
-- One transaction. lock_timeout 3s first.
SET LOCAL lock_timeout = '3s';
{RB_PRE}
{OLD[TOMB_SIG]}

{OLD[LIST_SIG]}
{RB_DROP}

DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';

{RB_POST}"""


# ------------------------------------------------------------------------------------------------ staged controls
# The dry-run database holds 20261209100000 only during a committing sitting, so every rolled-back stage runs its apply
# text (with its ledger row) first, then this migration's text.
APPLY_A = A.APPLY
E = 'fx4271s3b-'


def head(stage, what, commits=False):
    return (f"-- harness-s3b-{stage}.sql (generated by {REL}/gen3b.py; do not hand-edit)\n"
            + ("-- DRY-RUN DATABASE ONLY. ONE call that COMMITS (see the line below).\n" if commits else
               "-- DRY-RUN DATABASE ONLY. ONE call that ends in RAISE: the transaction rolls back and nothing persists.\n"
               "-- An answer that is not an error COMMITTED: stop and report.\n")
            + f"-- Read with: gen3b.py report <answer> {stage}\n-- {what}\n"
            + A.GUARD.replace('harness-s3a refuses', 'harness-s3b refuses').replace('$guard4271s3a$', '$guard4271s3b$'))


R0 = head('r0', 'read only: bodies, ledger, columns (catalogue only: runs on a database with or without either migration)') + f"""DO $r0$
DECLARE v jsonb;
BEGIN
  SELECT jsonb_build_object(
    'bodies', (SELECT jsonb_object_agg(x.n, (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(x.s)))
                 FROM (VALUES {', '.join(f"('{n}', '{FN[n][0]}')" for n in FN)}) x(n, s)),
    'ledger', (SELECT jsonb_agg(m.version ORDER BY m.version) FROM supabase_migrations.schema_migrations m WHERE m.version >= '20261203100000'),
    'columns', (SELECT coalesce(jsonb_agg(a.attname::text ORDER BY a.attname::text), '[]') FROM pg_catalog.pg_attribute a
                 WHERE a.attrelid = pg_catalog.to_regclass('public.cloud_messages') AND a.attname::text LIKE 'scope%' AND NOT a.attisdropped),
    'fixture_users', (SELECT count(*) FROM auth.users WHERE email LIKE 'fx4271s3b%@example.test'),
    -- the whole row: messages_all exists only once 20261209100000 is applied (r0 is sent before and after it)
    'switches', (SELECT to_jsonb(w) - 'id' FROM public.cloud_release_switches w WHERE w.id)
  ) INTO v;
  RAISE EXCEPTION 'S3B_R0 %', v::text;
END
$r0$;
"""

FX3B = """-- ---------------------------------------------------------------- 20261209110000 fixture helpers
-- a scope row as the desktop sends it; age NULL = no message time; subject carries the body text
CREATE FUNCTION pg_temp.sr(lid text, kind text, body text, age interval) RETURNS jsonb LANGUAGE sql STABLE AS $h$
  SELECT jsonb_build_object('local_id', lid, 'channel_kind', kind, 'content_hash', pg_temp.h('s:' || lid || coalesce(body, '')),
    'channel', CASE WHEN kind = 'text' THEN 'imessage' ELSE 'email' END, 'direction', 'inbound', 'subject', 'S3B ' || body,
    'body_text', body, 'participants', '{"from": "a@example.test", "to": [], "cc": []}'::jsonb,
    'thread_key', CASE WHEN kind = 'text' THEN 'th-' || lid END, 'sent_at', (now() - age)::text, 'received_at', NULL)
$h$;
CREATE FUNCTION pg_temp.sw(k text, inst text, rows jsonb) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.as_user(k, 'cloud_upsert_scope_messages', '%L::uuid, %L::uuid, %L::jsonb', pg_temp.s(k), pg_temp.s(inst), rows::text)
$h$;
-- the reasons / statuses of a writer answer, in row order
CREATE FUNCTION pg_temp.ws(a jsonb) RETURNS jsonb LANGUAGE sql IMMUTABLE AS $h$
  SELECT coalesce(jsonb_agg(coalesce(e ->> 'reason', e ->> 'status') ORDER BY n), '[]') FROM jsonb_array_elements(a -> 'results') WITH ORDINALITY x(e, n)
$h$;
CREATE FUNCTION pg_temp.mid(k text, lid text) RETURNS uuid LANGUAGE sql VOLATILE AS $h$
  SELECT m.id FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f(k) AND m.local_message_id = lid ORDER BY m.source_install_id = pg_temp.f('IA') DESC LIMIT 1
$h$;
CREATE FUNCTION pg_temp.mrec(k text, lid text) RETURNS jsonb LANGUAGE sql VOLATILE AS $h$
  SELECT coalesce((SELECT jsonb_build_object('scope', m.scope_reason, 'sv', m.scope_version, 'v', m.version, 'removed', m.removed_at IS NOT NULL,
      'hash', m.scope_content_hash IS NOT NULL, 'written', m.scope_written_at IS NOT NULL, 'subject', m.subject,
      'ia', m.source_install_id = pg_temp.f('IA'),
      'links', (SELECT count(*) FROM public.cloud_message_links l WHERE l.cloud_message_id = m.id AND l.removed_at IS NULL))
    FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f(k) AND m.local_message_id = lid
    ORDER BY m.source_install_id = pg_temp.f('IA') DESC LIMIT 1), '{"exists": false}'::jsonb)
$h$;
CREATE FUNCTION pg_temp.stb(k text, inst text, ids uuid[]) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.tomb(k, inst, 'scope_message', ids)
$h$;
CREATE FUNCTION pg_temp.sl(k text, inst text) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.as_user(k, 'cloud_list_install_rows', '%L::uuid, %L::uuid, %L, NULL::uuid, 1000', pg_temp.s(k), pg_temp.s(inst), 'scope_message')
$h$;
CREATE FUNCTION pg_temp.slrow(k text, inst text, lid text) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT (SELECT e FROM jsonb_array_elements(pg_temp.sl(k, inst) -> 'rows') e WHERE e ->> 'local_id' = lid)
$h$;
CREATE FUNCTION pg_temp.own(run text, dry boolean) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.cloud_scope_erase_owners(%L::uuid, %L::boolean)', pg_temp.s(run), dry), 'service_role'))
$h$;
-- the owners answer reduced to a boolean: answered ok / lists user k / says more / failed with SQLSTATE st
CREATE FUNCTION pg_temp.own_is(x jsonb, what text, arg text) RETURNS boolean LANGUAGE sql STABLE AS $h$
  SELECT CASE what WHEN 'ok' THEN x ->> 'ok' = 'true' WHEN 'has' THEN (x -> 'owners') ? pg_temp.s(arg) WHEN 'more' THEN (x ->> 'more')::boolean
                   WHEN 'err' THEN x::text LIKE '%ERR ' || arg || '%' END
$h$;
CREATE FUNCTION pg_temp.er(run text, k text, dry boolean, lim int) RETURNS jsonb LANGUAGE sql AS $h$
  SELECT pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.cloud_scope_erase(%L::uuid, %L::uuid, %L::boolean, %L::integer)',
                                                pg_temp.s(run), pg_temp.s(k), dry, lim), 'service_role'))
$h$;
-- user k at level 'all' (the release switch and a live run with the scope step, then the real setter)
CREATE FUNCTION pg_temp.go(k text, td int, ed int) RETURNS void LANGUAGE plpgsql AS $h$
DECLARE a jsonb;
BEGIN
  IF pg_temp.f('RUNOK') IS NULL THEN PERFORM pg_temp.ready(); END IF;
  a := pg_temp.sc(k, 'IA', 'all', td, ed, 1);
  PERFORM pg_temp.fx_check('raise ' || k, a ->> 'ok' = 'true', a);
END $h$;
-- DIRECT: the time between two calls (one transaction has one now()): user k's copies were written iv earlier
CREATE FUNCTION pg_temp.back(k text, iv interval) RETURNS void LANGUAGE sql AS $h$
  UPDATE public.cloud_messages SET scope_written_at = scope_written_at - iv WHERE owner_user_id = pg_temp.f(k) AND scope_written_at IS NOT NULL
$h$;
-- DIRECT: time passing for one message (its message time moved)
CREATE FUNCTION pg_temp.redate(k text, lid text, t timestamptz) RETURNS void LANGUAGE sql AS $h$
  UPDATE public.cloud_messages SET sent_at = t, received_at = NULL WHERE owner_user_id = pg_temp.f(k) AND local_message_id = lid
$h$;
-- the erase's byte cap reads fx.thr_bytes through the fixture threshold (20261209100000's harness): large by default
CREATE FUNCTION pg_temp.lim_try(lim int) RETURNS bigint LANGUAGE plpgsql AS $h$
DECLARE a bigint;
BEGIN
  BEGIN
    a := (pg_temp.er('RUNOK', 'A', false, lim) ->> 'aged')::bigint;
    RAISE EXCEPTION 'undo-cell';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'undo-cell' THEN a := -1; END IF;
  END;
  RETURN a;
END $h$;
DO $fx3b$
DECLARE r jsonb;
BEGIN
  PERFORM set_config('fx.thr_bytes', '1000000000', true);
  r := pg_temp.turn_on('B');
  PERFORM pg_temp.fx_check('enable B', r ->> 'success' = 'true', r);
END
$fx3b$;
"""

OK, ERR = A.OK, A.ERR
unit, err_of = A.unit, A.err_of
q = lambda s: "'" + s + "'"
SR = lambda lid, kind, body, age: f"pg_temp.sr('{E}{lid}', '{kind}', '{body}', {age})"
ROWS = lambda *rs: 'jsonb_build_array(' + ', '.join(rs) + ')'
DAY = lambda n: f"interval '{n}'"

W2ROWS = ROWS(SR('e31', 'email', 'e31', DAY('31 days')) + ' || ' + q('{"window_days": 400, "scope_email_days": 400}') + '::jsonb',
              SR('e29', 'email', 'e29', DAY('29 days')), SR('t11', 'text', 't11', DAY('11 days')), SR('t9', 'text', 't9', DAY('9 days')))
UNITS = [
    # C-W-1: at 'deal' the writer refuses and writes nothing; at 'all' the same row is applied at version 1 with a deal version >= 1
    unit('W1_level_gate', 'a jsonb; b jsonb; x1 jsonb;',
         "      UPDATE public.cloud_release_switches SET messages_all = true WHERE id;   -- the switch on: only the level refuses\n"
         f"      a := pg_temp.sw('A', 'IA', {ROWS(SR('w1', 'email', 'w1', DAY('1 day')))});\n"
         f"      x1 := pg_temp.mrec('A', '{E}w1');\n      PERFORM pg_temp.go('A', 30, 30);\n"
         f"      b := pg_temp.sw('A', 'IA', {ROWS(SR('w1', 'email', 'w1', DAY('1 day')))});\n",
         f"a {ERR('level_not_allowed')} AND x1 = '{{\"exists\": false}}' AND b {OK} AND pg_temp.ws(b) = '[\"applied\"]'"
         f" AND (b -> 'results' -> 0 ->> 'version')::int = 1 AND pg_temp.mrec('A', '{E}w1') ->> 'scope' = 'all' AND (pg_temp.mrec('A', '{E}w1') ->> 'v')::int >= 1",
         "jsonb_build_object('a', a, 'b', b, 'x1', x1)"),
    # C-W-2: the stored window per channel (texts 10, e-mails 30 days); a window named in the row is ignored
    unit('W2_window', 'a jsonb;',
         "      PERFORM pg_temp.go('A', 10, 30);\n"
         f"      a := pg_temp.sw('A', 'IA', {W2ROWS});\n",
         f"a {OK} AND pg_temp.ws(a) = '[\"outside_window\", \"applied\", \"outside_window\", \"applied\"]'"
         f" AND pg_temp.mrec('A', '{E}e31') = '{{\"exists\": false}}' AND pg_temp.mrec('A', '{E}t11') = '{{\"exists\": false}}'"
         f" AND pg_temp.mrec('A', '{E}e29') ->> 'scope' = 'all' AND pg_temp.mrec('A', '{E}t9') ->> 'scope' = 'all'",
         "jsonb_build_object('a', pg_temp.ws(a))"),
    # C-W-NODATE: no message time -> rejected no_date, nothing written
    unit('W_NODATE', 'a jsonb;',
         f"      PERFORM pg_temp.go('A', 30, 30);\n      a := pg_temp.sw('A', 'IA', {ROWS(SR('nd', 'email', 'nd', 'NULL::interval'))});\n",
         f"a {OK} AND pg_temp.ws(a) = '[\"no_date\"]' AND pg_temp.mrec('A', '{E}nd') = '{{\"exists\": false}}'",
         "jsonb_build_object('a', a)"),
    # future message times (review finding): up to the skew accepted, beyond refused; a stored time beyond it ages out
    unit('FUT1_future_date', 'a jsonb; r jsonb;',
         "      PERFORM pg_temp.go('A', 30, 30);\n"
         f"      a := pg_temp.sw('A', 'IA', {ROWS(SR('f1m', 'email', 'f1m', DAY('-1 day') + ' + interval ' + q('1 second')), SR('f0', 'email', 'f0', DAY('-1 day')), SR('f1p', 'email', 'f1p', DAY('-1 day') + ' - interval ' + q('1 second')))});\n"
         "      INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, channel, subject, body_text, sent_at,\n"
         "                                         scope_reason, scope_content_hash, scope_version, scope_written_at)\n"
         f"      VALUES (pg_temp.f('A'), pg_temp.f('IA'), 'email', '{E}fplant', 'email', 'S3B fplant', 'fplant', now() + interval '1 day 1 second',\n"
         "              'all', pg_temp.h('fplant'), 1, now());   -- DIRECT: a stored time beyond the skew (the writer refuses it)\n"
         "      r := pg_temp.er('RUNOK', 'A', false, 1000);\n",
         f"pg_temp.ws(a) = '[\"applied\", \"applied\", \"future_date\"]' AND r ->> 'state' = 'erased' AND (r ->> 'aged')::int = 1"
         f" AND pg_temp.mrec('A', '{E}fplant') = '{{\"exists\": false}}' AND pg_temp.mrec('A', '{E}f0') ->> 'scope' = 'all'"
         f" AND pg_temp.mrec('A', '{E}f1m') ->> 'scope' = 'all' AND pg_temp.mrec('A', '{E}f1p') = '{{\"exists\": false}}'",
         "jsonb_build_object('a', pg_temp.ws(a), 'r', r)"),
    # C-W-3: another account's id, the release switches, a non-active computer
    unit('W3_gates', 'a jsonb; b jsonb; c jsonb; d jsonb; e jsonb;',
         "      PERFORM pg_temp.go('A', 30, 30);\n"
         f"      a := pg_temp.j(pg_temp.call_as(pg_temp.f('B'), format('SELECT to_jsonb(public.cloud_upsert_scope_messages(%L::uuid, %L::uuid, %L::jsonb))', pg_temp.s('A'), pg_temp.s('IA'), {ROWS(SR('g', 'email', 'g', DAY('1 day')))}::text), 'authenticated'));\n"
         "      UPDATE public.cloud_release_switches SET messages_all = false WHERE id;\n"
         f"      b := pg_temp.sw('A', 'IA', {ROWS(SR('g', 'email', 'g', DAY('1 day')))});\n"
         "      UPDATE public.cloud_release_switches SET messages_all = true, messages_upload = false WHERE id;\n"
         f"      c := pg_temp.sw('A', 'IA', {ROWS(SR('g', 'email', 'g', DAY('1 day')))});\n"
         "      UPDATE public.cloud_release_switches SET messages_upload = true, one_computer = true WHERE id;\n"
         "      PERFORM pg_temp.fx_check('claim IA', pg_temp.claim('A', 'IA', false) ->> 'ok' = 'true', NULL);\n"
         f"      d := pg_temp.sw('A', 'IB', {ROWS(SR('g', 'email', 'g', DAY('1 day')))});\n"
         f"      e := pg_temp.sw('A', 'IA', {ROWS(SR('g', 'email', 'g', DAY('1 day')))});\n",
         f"a {ERR('wrong_account')} AND b {ERR('feature_off')} AND c {ERR('feature_off')} AND d {ERR('computer_not_active')} AND e {OK}",
         "jsonb_build_object('a', a, 'b', b, 'c', c, 'd', d, 'e', e)"),
    # C-W-4: one message through the deal path and the scope path: one row; each path's re-send is unchanged
    unit('W4_one_row', 'a jsonb; b jsonb; c jsonb;',
         "      PERFORM pg_temp.go('A', 30, 30);\n"
         "      a := pg_temp.sw('A', 'IA', jsonb_build_array(pg_temp.sr('mL', 'email', 'mL', interval '1 day')));\n"
         "      b := pg_temp.sw('A', 'IA', jsonb_build_array(pg_temp.sr('mL', 'email', 'mL', interval '1 day')));\n"
         "      c := pg_temp.as_user('A', 'cloud_upsert_messages', '%L::uuid, %L::uuid, %L::uuid, %L::jsonb', pg_temp.s('A'), pg_temp.s('IA'), pg_temp.s('dD'),\n"
         "             jsonb_build_array(pg_temp.mrow('mL', 'email', 'Linked', 'Linked body', '{\"from\": \"a@example.test\", \"to\": [], \"cc\": []}'::jsonb,\n"
         "                                            '2026-12-01T10:00:00Z', NULL, 'contact', false, NULL))::text);\n",
         "pg_temp.ws(a) = '[\"applied\"]' AND pg_temp.ws(b) = '[\"unchanged\"]' AND c ->> 'ok' = 'true' AND pg_temp.ws(c) = '[\"unchanged\"]'"
         " AND (SELECT count(*) FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f('A') AND m.local_message_id = 'mL') = 1",
         "jsonb_build_object('a', pg_temp.ws(a), 'b', pg_temp.ws(b), 'c', c)"),
    # C-W-5: a deal call naming a deal-less copy's key (its link refused) does not delete it
    unit('W5_unused_delete', 'a jsonb; c jsonb;',
         "      PERFORM pg_temp.go('A', 30, 30);\n"
         f"      a := pg_temp.sw('A', 'IA', {ROWS(SR('w5', 'email', 'w5', DAY('1 day')))});\n"
         "      c := pg_temp.as_user('A', 'cloud_upsert_messages', '%L::uuid, %L::uuid, %L::uuid, %L::jsonb', pg_temp.s('A'), pg_temp.s('IA'), pg_temp.s('dD'),\n"
         f"             jsonb_build_array(pg_temp.mrow('{E}w5', 'email', 'W5', 'w5', NULL, '2026-12-01T10:00:00Z', NULL, 'contact', false, NULL)\n"
         "                               || '{\"link_origin\": \"review_queue\"}'::jsonb)::text);\n",
         f"pg_temp.ws(a) = '[\"applied\"]' AND c ->> 'ok' = 'true' AND pg_temp.ws(c) = '[\"review_queue_not_accepted\"]'"
         f" AND pg_temp.mrec('A', '{E}w5') ->> 'scope' = 'all'",
         f"jsonb_build_object('a', pg_temp.ws(a), 'c', c, 'm', pg_temp.mrec('A', '{E}w5'))"),
    # C-W-OWN and C-OWN-W: owner and computer come from the caller; another owner's copy of the same key is never written
    unit('W_OWN', 'a jsonb; b jsonb;',
         "      PERFORM pg_temp.go('A', 30, 30);\n      PERFORM pg_temp.go('B', 30, 30);\n"
         f"      b := pg_temp.sw('B', 'IA', {ROWS(SR('own', 'email', 'B body', DAY('1 day')))});\n"
         f"      a := pg_temp.sw('A', 'IA', {ROWS(SR('own', 'email', 'A body', DAY('1 day')) + ' || jsonb_build_object(' + q('owner_user_id') + ', pg_temp.s(' + q('B') + '), ' + q('source_install_id') + ', pg_temp.s(' + q('IB') + '))')});\n",
         f"pg_temp.ws(a) = '[\"applied\"]' AND pg_temp.ws(b) = '[\"applied\"]'"
         f" AND pg_temp.mrec('A', '{E}own') ->> 'subject' = 'S3B A body' AND (pg_temp.mrec('A', '{E}own') ->> 'ia')::boolean"
         f" AND pg_temp.mrec('B', '{E}own') ->> 'subject' = 'S3B B body'",
         f"jsonb_build_object('a', pg_temp.ws(a), 'b', pg_temp.ws(b), 'ma', pg_temp.mrec('A', '{E}own'), 'mb', pg_temp.mrec('B', '{E}own'))"),
    # C-LOW-3 / C-LOW-3b (writer and list half): a copy written before a lower and a new raise is listed removed; the
    # identical re-send is applied and restamped (not unchanged), then listed live
    unit('STALE1_restamp', 'a jsonb; l1 jsonb; l2 jsonb; b jsonb; l3 jsonb;',
         "      PERFORM pg_temp.go('A', 30, 30);\n"
         f"      a := pg_temp.sw('A', 'IA', {ROWS(SR('st', 'email', 'st', DAY('1 day')))});\n"
         f"      l1 := pg_temp.slrow('A', 'IA', '{E}st');\n      PERFORM pg_temp.back('A', interval '1 minute');\n"
         "      PERFORM pg_temp.fx_check('lower', pg_temp.sc('A', 'IA', 'deal', NULL, NULL, NULL) ->> 'ok' = 'true', NULL);\n"
         "      PERFORM pg_temp.fx_check('raise again', pg_temp.sc('A', 'IA', 'all', 30, 30, 1) ->> 'ok' = 'true', NULL);\n"
         f"      l2 := pg_temp.slrow('A', 'IA', '{E}st');\n"
         f"      b := pg_temp.sw('A', 'IA', {ROWS(SR('st', 'email', 'st', DAY('1 day')))});\n      l3 := pg_temp.slrow('A', 'IA', '{E}st');\n",
         "pg_temp.ws(a) = '[\"applied\"]' AND (l1 ->> 'removed')::boolean = false AND (l2 ->> 'removed')::boolean = true"
         " AND pg_temp.ws(b) = '[\"applied\"]' AND (b -> 'results' -> 0 ->> 'version')::int = 2 AND (l3 ->> 'removed')::boolean = false",
         "jsonb_build_object('l1', l1, 'l2', l2, 'b', pg_temp.ws(b), 'l3', l3)"),
    # C-LIST-1 and C-OWN-L: this computer's own copies, the published keys, nothing of another owner or computer
    unit('LIST1', 'l jsonb; ks jsonb;',
         "      PERFORM pg_temp.go('A', 30, 30);\n      PERFORM pg_temp.go('B', 30, 30);\n"
         f"      PERFORM pg_temp.sw('A', 'IA', {ROWS(SR('lx', 'email', 'lx', DAY('1 day')), SR('lt', 'text', 'lt', DAY('1 day')))});\n"
         f"      PERFORM pg_temp.sw('A', 'IB', {ROWS(SR('lib', 'email', 'lib', DAY('1 day')))});\n"
         f"      PERFORM pg_temp.sw('B', 'IA', {ROWS(SR('lx', 'email', 'lb', DAY('1 day')), SR('lbo', 'email', 'lbo', DAY('1 day')))});\n"
         "      l := pg_temp.sl('A', 'IA');\n"
         "      SELECT jsonb_agg(DISTINCT k ORDER BY k) INTO ks FROM jsonb_array_elements(l -> 'rows') e, jsonb_object_keys(e) k;\n",
         f"l {OK} AND (SELECT jsonb_agg(e ->> 'local_id' ORDER BY e ->> 'local_id') FROM jsonb_array_elements(l -> 'rows') e) = '[\"{E}lt\", \"{E}lx\"]'"
         " AND ks = '[\"channel_kind\", \"cloud_id\", \"content_hash\", \"local_id\", \"removed\", \"version\"]'"
         f" AND (SELECT bool_and((e ->> 'cloud_id')::uuid = pg_temp.mid('A', e ->> 'local_id') AND e ->> 'content_hash' = pg_temp.h('s:' || (e ->> 'local_id') || replace(e ->> 'local_id', '{E}', ''))"
         " AND (e ->> 'version')::int = 1 AND NOT (e ->> 'removed')::boolean) FROM jsonb_array_elements(l -> 'rows') e) AND l -> 'next_after' = 'null'",
         "jsonb_build_object('l', l, 'ks', ks)"),
    # C-TOMB-1: at 'deal' (after a lower) the scope tombstone works: a copy no deal holds goes, a deal message stays
    unit('TOMB1', 't jsonb; t2 jsonb; x uuid; l uuid;',
         "      PERFORM pg_temp.go('A', 30, 30);\n"
         f"      PERFORM pg_temp.sw('A', 'IA', {ROWS(SR('t1', 'email', 't1', DAY('1 day')))} || jsonb_build_array(pg_temp.sr('mL', 'email', 'mL', interval '1 day')));\n"
         f"      x := pg_temp.mid('A', '{E}t1');\n      l := pg_temp.mid('A', 'mL');\n"
         "      PERFORM pg_temp.fx_check('lower', pg_temp.sc('A', 'IA', 'deal', NULL, NULL, NULL) ->> 'ok' = 'true', NULL);\n"
         "      t := pg_temp.stb('A', 'IA', ARRAY[x, l, gen_random_uuid()]);\n      t2 := pg_temp.stb('A', 'IA', ARRAY[l]);\n",
         f"t {OK} AND pg_temp.ws(t) = '[\"removed\", \"removed\", \"not_found\"]' AND pg_temp.mrec('A', '{E}t1') = '{{\"exists\": false}}'"
         " AND pg_temp.mrec('A', 'mL') ->> 'scope' = 'none' AND (pg_temp.mrec('A', 'mL') ->> 'links')::int = 1"
         " AND NOT (pg_temp.mrec('A', 'mL') ->> 'removed')::boolean AND pg_temp.ws(t2) = '[\"unchanged\"]'",
         "jsonb_build_object('t', t, 't2', t2, 'ml', pg_temp.mrec('A', 'mL'))"),
    # C-TOMB-INST and C-OWN-T: another computer of the same owner, another owner on the same computer: not_found, untouched
    unit('TOMB_INST_OWN', 'a jsonb; b jsonb;',
         "      PERFORM pg_temp.go('A', 30, 30);\n      PERFORM pg_temp.go('B', 30, 30);\n"
         f"      PERFORM pg_temp.sw('A', 'IA', {ROWS(SR('ti', 'email', 'ti', DAY('1 day')))});\n"
         f"      PERFORM pg_temp.sw('B', 'IA', {ROWS(SR('to', 'email', 'to', DAY('1 day')))});\n"
         f"      a := pg_temp.stb('A', 'IB', ARRAY[pg_temp.mid('A', '{E}ti')]);\n"
         f"      b := pg_temp.stb('A', 'IA', ARRAY[pg_temp.mid('B', '{E}to')]);\n",
         f"pg_temp.ws(a) = '[\"not_found\"]' AND pg_temp.ws(b) = '[\"not_found\"]' AND pg_temp.mrec('A', '{E}ti') ->> 'scope' = 'all'"
         f" AND pg_temp.mrec('B', '{E}to') ->> 'scope' = 'all'",
         "jsonb_build_object('a', a, 'b', b)"),
    # C-AGE-1 and C-WIN-NULL (arm a): per-channel windows swept at -1 s / 0 / +1 s; a deal message only loses 'all'; no
    # message time ages out
    unit('AGE1', 'r jsonb;',
         "      PERFORM pg_temp.go('A', 10, 30);\n"
         f"      PERFORM pg_temp.sw('A', 'IA', {ROWS(*[SR(n, k, n, DAY(d)) for n, k, d in [('eo', 'email', '1 day'), ('ee', 'email', '1 day'), ('ei', 'email', '1 day'), ('to', 'text', '1 day'), ('te', 'text', '1 day'), ('ti', 'text', '1 day')]])} || jsonb_build_array(pg_temp.sr('mL', 'email', 'mL', interval '1 day')));\n"
         + ''.join(f"      PERFORM pg_temp.redate('A', '{E}{n}', now() - interval '{d}');\n" for n, d in
                   [('eo', '30 days 1 second'), ('ee', '30 days'), ('ei', '29 days 23 hours 59 minutes 59 seconds'),
                    ('to', '10 days 1 second'), ('te', '10 days'), ('ti', '9 days 23 hours 59 minutes 59 seconds')])
         + "      PERFORM pg_temp.redate('A', 'mL', now() - interval '31 days');\n"
         "      INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, channel, subject, body_text,\n"
         "                                         scope_reason, scope_content_hash, scope_version, scope_written_at)\n"
         f"      VALUES (pg_temp.f('A'), pg_temp.f('IA'), 'email', '{E}nul', 'email', 'S3B nul', 'nul', 'all', pg_temp.h('nul'), 1, now());   -- DIRECT: no message time (the writer refuses it)\n"
         "      r := pg_temp.er('RUNOK', 'A', false, 1000);\n",
         "r ->> 'state' = 'erased' AND (r ->> 'aged')::int = 4 AND (r ->> 'lowered')::int = 0 AND (r ->> 'more')::boolean = false"
         + ''.join(f" AND pg_temp.mrec('A', '{E}{n}') = '{{\"exists\": false}}'" for n in ('eo', 'to', 'nul'))
         + ''.join(f" AND pg_temp.mrec('A', '{E}{n}') ->> 'scope' = 'all'" for n in ('ee', 'ei', 'te', 'ti'))
         + " AND pg_temp.mrec('A', 'mL') ->> 'scope' = 'none' AND (pg_temp.mrec('A', 'mL') ->> 'links')::int = 1",
         f"jsonb_build_object('r', r, 'ee', pg_temp.mrec('A', '{E}ee') ->> 'scope', 'te', pg_temp.mrec('A', '{E}te') ->> 'scope', 'ml', pg_temp.mrec('A', 'mL'))"),
    # C-LOW-2: after a lower, arm (b) erases copies written before it: a copy no deal holds goes, a deal message stays live
    unit('LOW2', 'r jsonb;',
         "      PERFORM pg_temp.go('A', 30, 30);\n"
         f"      PERFORM pg_temp.sw('A', 'IA', {ROWS(SR('lo', 'email', 'lo', DAY('1 day')))} || jsonb_build_array(pg_temp.sr('mL', 'email', 'mL', interval '1 day')));\n"
         "      PERFORM pg_temp.back('A', interval '1 minute');\n"
         "      PERFORM pg_temp.fx_check('lower', pg_temp.sc('A', 'IA', 'deal', NULL, NULL, NULL) ->> 'ok' = 'true', NULL);\n"
         "      r := pg_temp.er('RUNOK', 'A', false, 1000);\n",
         f"r ->> 'state' = 'erased' AND (r ->> 'lowered')::int = 2 AND (r ->> 'aged')::int = 0 AND pg_temp.mrec('A', '{E}lo') = '{{\"exists\": false}}'"
         " AND pg_temp.mrec('A', 'mL') ->> 'scope' = 'none' AND (pg_temp.mrec('A', 'mL') ->> 'links')::int = 1 AND NOT (pg_temp.mrec('A', 'mL') ->> 'removed')::boolean",
         "jsonb_build_object('r', r, 'ml', pg_temp.mrec('A', 'mL'))"),
    # C-OWN-E: one owner per call: another owner's aged copy is untouched
    unit('OWN_E', 'r jsonb;',
         "      PERFORM pg_temp.go('A', 30, 30);\n      PERFORM pg_temp.go('B', 30, 30);\n"
         f"      PERFORM pg_temp.sw('A', 'IA', {ROWS(SR('ea', 'email', 'ea', DAY('1 day')))});\n"
         f"      PERFORM pg_temp.sw('B', 'IA', {ROWS(SR('eb', 'email', 'eb', DAY('1 day')))});\n"
         f"      PERFORM pg_temp.redate('A', '{E}ea', now() - interval '60 days');\n      PERFORM pg_temp.redate('B', '{E}eb', now() - interval '60 days');\n"
         "      r := pg_temp.er('RUNOK', 'A', false, 1000);\n",
         f"(r ->> 'aged')::int = 1 AND pg_temp.mrec('A', '{E}ea') = '{{\"exists\": false}}' AND pg_temp.mrec('B', '{E}eb') ->> 'scope' = 'all'",
         f"jsonb_build_object('r', r, 'b', pg_temp.mrec('B', '{E}eb'))"),
    # ACID of one erase call: a real failure inside it (a declared fixture trigger on the hard delete) undoes all of it
    unit('ERASE_ACID', 'r text; r2 jsonb;',
         "      PERFORM pg_temp.go('A', 30, 30);\n"
         f"      PERFORM pg_temp.sw('A', 'IA', {ROWS(SR('ac1', 'email', 'ac1', DAY('1 day')), SR('ac2', 'email', 'ac2', DAY('1 day')))});\n"
         f"      PERFORM pg_temp.redate('A', '{E}ac1', now() - interval '60 days');\n      PERFORM pg_temp.redate('A', '{E}ac2', now() - interval '60 days');\n"
         "      CREATE FUNCTION public.fx4271s3b_fail() RETURNS trigger LANGUAGE plpgsql AS $t$ BEGIN RAISE EXCEPTION 'fx4271s3b injected failure'; END $t$;\n"
         "      CREATE TRIGGER fx4271s3b_fail BEFORE DELETE ON public.cloud_messages FOR EACH ROW EXECUTE FUNCTION public.fx4271s3b_fail();   -- DECLARED FIXTURE (undone with the unit)\n"
         "      r := pg_temp.call_as(NULL, format('SELECT public.cloud_scope_erase(%L::uuid, %L::uuid, false, 1000)', pg_temp.s('RUNOK'), pg_temp.s('A')), 'service_role');\n"
         "      DROP TRIGGER fx4271s3b_fail ON public.cloud_messages;\n"
         "      r2 := pg_temp.er('RUNOK', 'A', false, 1000);\n",
         f"r LIKE 'ERR P0001 fx4271s3b injected failure%' AND (r2 ->> 'aged')::int = 2",
         "jsonb_build_object('r', left(r, 80), 'r2', r2)"),
    # C-GATE-2 with the real writer of scope_step_at: a live finished run without the step refuses the raise; the owners
    # call writes the step on a live run only; then the raise is allowed
    unit('GATE2_real', 'a jsonb; g_ok boolean; g_dry boolean; b jsonb; g_unf boolean; g_mode boolean; ru uuid;',
         "      UPDATE public.cloud_release_switches SET messages_all = true WHERE id;\n"
         "      PERFORM pg_temp.run('R', 'live', 'ok', interval '30 minutes', false);\n"
         "      PERFORM pg_temp.run('RD', 'dry_run', 'ok', interval '30 minutes', false);\n"
         "      INSERT INTO public.cloud_blob_erase_runs (mode) VALUES ('live') RETURNING id INTO STRICT ru;\n      PERFORM pg_temp.put('RU', ru);\n"
         "      a := pg_temp.sc('A', 'IA', 'all', 30, 30, 1);\n      g_dry := pg_temp.own_is(pg_temp.own('RD', true), 'ok', NULL);\n"
         "      g_unf := pg_temp.own_is(pg_temp.own('RU', false), 'err', '22023');\n      g_mode := pg_temp.own_is(pg_temp.own('R', true), 'err', '22023');\n"
         "      g_ok := pg_temp.own_is(pg_temp.own('R', false), 'ok', NULL);\n      b := pg_temp.sc('A', 'IA', 'all', 30, 30, 1);\n",
         f"a {ERR('level_not_available')} AND g_dry AND (SELECT r.scope_step_at IS NULL FROM public.cloud_blob_erase_runs r WHERE r.id = pg_temp.f('RD'))"
         " AND g_unf AND g_mode AND g_ok"
         f" AND (SELECT r.scope_step_at IS NOT NULL FROM public.cloud_blob_erase_runs r WHERE r.id = pg_temp.f('R')) AND b {OK} AND b ->> 'changed' = 'true'",
         "jsonb_build_object('a', a, 'g_dry', g_dry, 'g_unf', g_unf, 'g_mode', g_mode, 'g_ok', g_ok, 'b', b)"),
    # the owners list: an owner with a candidate is listed, one without is not (answer reduced to booleans)
    unit('OWNERS1', 'o_ok boolean; o_a boolean; o_b boolean; o_more boolean;',
         "      PERFORM pg_temp.go('A', 30, 30);\n      PERFORM pg_temp.go('B', 30, 30);\n"
         f"      PERFORM pg_temp.sw('A', 'IA', {ROWS(SR('oa', 'email', 'oa', DAY('1 day')))});\n"
         f"      PERFORM pg_temp.sw('B', 'IA', {ROWS(SR('ob', 'email', 'ob', DAY('1 day')))});\n"
         f"      PERFORM pg_temp.redate('A', '{E}oa', now() - interval '60 days');\n"
         "      o_ok := pg_temp.own_is(pg_temp.own('RUNOK', false), 'ok', NULL);\n      o_a := pg_temp.own_is(pg_temp.own('RUNOK', false), 'has', 'A');\n"
         "      o_b := pg_temp.own_is(pg_temp.own('RUNOK', false), 'has', 'B');\n      o_more := pg_temp.own_is(pg_temp.own('RUNOK', false), 'more', NULL);\n",
         "o_ok AND o_a AND NOT o_b AND o_more = false",
         "jsonb_build_object('ok', o_ok, 'a_listed', o_a, 'b_listed', o_b, 'more', o_more)"),
    # the erase functions: job role only (inside check past the grant), run mode, dry run counts without writing
    unit('CALLER_DRY', 'a text; b text; c_own boolean; d_mode text; x jsonb; y jsonb;',
         "      PERFORM pg_temp.go('A', 30, 30);\n"
         f"      PERFORM pg_temp.sw('A', 'IA', {ROWS(SR('dr', 'email', 'dr', DAY('1 day')))});\n"
         f"      PERFORM pg_temp.redate('A', '{E}dr', now() - interval '60 days');\n"
         "      PERFORM pg_temp.run('RD', 'dry_run', 'ok', interval '30 minutes', false);\n"
         "      a := pg_temp.call_as(pg_temp.f('A'), format('SELECT public.cloud_scope_erase(%L::uuid, %L::uuid, false, 10)', pg_temp.s('RUNOK'), pg_temp.s('A')), 'authenticated');\n"
         "      b := pg_temp.call_claim('service_role', 'authenticated', format('SELECT public.cloud_scope_erase(%L::uuid, %L::uuid, false, 10)', pg_temp.s('RUNOK'), pg_temp.s('A')));\n"
         "      c_own := pg_temp.call_claim('service_role', 'authenticated', format('SELECT public.cloud_scope_erase_owners(%L::uuid, false)', pg_temp.s('RUNOK'))) LIKE 'ERR 42501 service_role only%';\n"
         "      d_mode := pg_temp.call_as(NULL, format('SELECT public.cloud_scope_erase(%L::uuid, %L::uuid, true, 10)', pg_temp.s('RUNOK'), pg_temp.s('A')), 'service_role');\n"
         "      x := pg_temp.er('RD', 'A', true, 10);\n      y := pg_temp.mrec('A', 'fx4271s3b-dr');\n",
         "a LIKE 'ERR 42501%' AND b LIKE 'ERR 42501 service_role only%' AND c_own AND d_mode LIKE 'ERR 22023%' AND x ->> 'state' = 'dry_run'"
         " AND (x ->> 'aged')::int = 1 AND y ->> 'scope' = 'all'",
         "jsonb_build_object('a', left(a, 40), 'b', left(b, 40), 'c_own', c_own, 'd_mode', left(d_mode, 40), 'x', x)"),
    # C-V3-READ: a deal-less copy is not readable through the AI-app readers (positive control: the deal message is)
    unit('V3_READ', 'g jsonb; l jsonb; gl jsonb;',
         "      PERFORM pg_temp.go('A', 30, 30);\n"
         f"      PERFORM pg_temp.sw('A', 'IA', {ROWS(SR('rd', 'email', 'S3BHIDDENBODY', DAY('1 day')))});\n"
         "      PERFORM pg_temp.conn('K', pg_temp.f('A'), (SELECT s.notice_version FROM public.mcp_settings s WHERE s.id));\n"
         f"      g := pg_temp.getm('K', pg_temp.mid('A', '{E}rd')::text, 1);\n"
         "      l := pg_temp.lst('K', pg_temp.s('dD'), NULL, NULL, 50, NULL);\n"
         "      gl := pg_temp.getm('K', pg_temp.mid('A', 'mL')::text, 1);\n",
         "l::text LIKE '%Linked%' AND gl::text LIKE '%Linked body%' AND g::text NOT LIKE '%S3BHIDDENBODY%' AND l::text NOT LIKE '%S3BHIDDENBODY%'",
         "jsonb_build_object('g_hidden', g::text LIKE '%S3BHIDDENBODY%', 'l_hidden', l::text LIKE '%S3BHIDDENBODY%', 'l_has_linked', l::text LIKE '%Linked%', 'get_linked', gl::text LIKE '%Linked body%')"),
]
UNITS += [
    # MF-1 (review): a row deleted and committed by another transaction between this call's insert and its lock (here: a
    # DECLARED FIXTURE statement trigger on cloud_messages, created and undone inside the unit) is written again, never
    # answered applied without its stored row
    unit('W_VANISH', 'a jsonb; b jsonb;',
         "      PERFORM pg_temp.go('A', 30, 30);\n"
         f"      a := pg_temp.sw('A', 'IA', {ROWS(SR('van', 'email', 'van one', DAY('1 day')))});\n"
         "      CREATE FUNCTION public.fx4271s3b_vanish() RETURNS trigger LANGUAGE plpgsql AS $t$\n"
         "      BEGIN\n"
         "        IF coalesce(current_setting('fx.vanish', true), '') = 'armed' THEN\n"
         "          PERFORM set_config('fx.vanish', 'done', true);\n"
         f"          DELETE FROM public.cloud_messages WHERE local_message_id = '{E}van';\n"
         "        END IF;\n"
         "        RETURN NULL;\n"
         "      END $t$;\n"
         "      CREATE TRIGGER fx4271s3b_vanish AFTER INSERT ON public.cloud_messages FOR EACH STATEMENT EXECUTE FUNCTION public.fx4271s3b_vanish();\n"
         "      PERFORM set_config('fx.vanish', 'armed', true);\n"
         f"      b := pg_temp.sw('A', 'IA', {ROWS(SR('van', 'email', 'van two', DAY('1 day')))});\n"
         "      DROP TRIGGER fx4271s3b_vanish ON public.cloud_messages;\n",
         f"pg_temp.ws(a) = '[\"applied\"]' AND current_setting('fx.vanish', true) = 'done' AND b {OK} AND pg_temp.ws(b) = '[\"applied\"]'"
         f" AND (b -> 'results' -> 0 ->> 'cloud_id')::uuid = pg_temp.mid('A', '{E}van') AND pg_temp.mrec('A', '{E}van') ->> 'subject' = 'S3B van two'",
         f"jsonb_build_object('b', b, 'fired', current_setting('fx.vanish', true), 'm', pg_temp.mrec('A', '{E}van'))"),
    # the batch limits of one erase call (review SF-2): row limit, byte cap past the first row, and 'more'
    unit('ERASE_LIMIT', 'r1 jsonb; r2 jsonb; r3 jsonb; b bigint;',
         "      PERFORM pg_temp.go('A', 30, 30);\n"
         f"      PERFORM pg_temp.sw('A', 'IA', {ROWS(SR('k1', 'email', 'kkkk', DAY('1 day')), SR('k2', 'email', 'kkkk', DAY('1 day')), SR('k3', 'email', 'kkkk', DAY('1 day')))});\n"
         + ''.join(f"      PERFORM pg_temp.redate('A', '{E}k{i}', now() - interval '60 days');\n" for i in (1, 2, 3))
         + "      r1 := pg_temp.er('RUNOK', 'A', false, 1);\n"
         f"      SELECT pg_column_size(m.body_text) INTO b FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f('A') AND m.local_message_id = '{E}k2';\n"
         "      PERFORM set_config('fx.thr_bytes', b::text, true);\n"
         "      r2 := pg_temp.er('RUNOK', 'A', false, 1000);\n"
         "      PERFORM set_config('fx.thr_bytes', '1000000000', true);\n"
         "      r3 := pg_temp.er('RUNOK', 'A', false, 1000);\n",
         "(r1 ->> 'aged')::int = 1 AND (r1 ->> 'more')::boolean AND (r2 ->> 'aged')::int = 1 AND (r2 ->> 'more')::boolean"
         " AND (r3 ->> 'aged')::int = 1 AND (r3 ->> 'more')::boolean = false",
         "jsonb_build_object('r1', r1, 'r2', r2, 'r3', r3, 'b', b)"),
    # p_limit swept at its boundaries (review SF-5): NULL means the default 1000
    unit('LIMIT_SWEEP', 'x jsonb;',
         "      PERFORM pg_temp.go('A', 30, 30);\n"
         "      INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, channel, sent_at,\n"
         "                                         scope_reason, scope_content_hash, scope_version, scope_written_at)\n"
         f"      SELECT pg_temp.f('A'), pg_temp.f('IA'), 'email', '{E}sw' || g, 'email', now() - interval '60 days', 'all', repeat('c', 64), 1, now()\n"
         "        FROM generate_series(1, 1002) g;   -- DIRECT: 1002 aged copies, no body\n"
         "      x := jsonb_build_array(pg_temp.lim_try(NULL), pg_temp.lim_try(0), pg_temp.lim_try(1), pg_temp.lim_try(999), pg_temp.lim_try(1000), pg_temp.lim_try(1001));\n",
         "x = '[1000, 1, 1, 999, 1000, 1001]'",
         "jsonb_build_object('x', x)"),
]
UNIT_NAMES = [re.search(r"res \|\| jsonb_build_object\('(\w+)'", u).group(1) for u in UNITS]
assert len(set(UNIT_NAMES)) == len(UNIT_NAMES)

# ------------------------------------------------------------------------------------------------ mutants
# name -> (function, [(anchor, replacement)], the most likely wrong build it stands for, the units it must turn red)
WIN = "CASE v_kind WHEN 'text' THEN s.scope_text_days ELSE s.scope_email_days END"
MUTANTS = {
    'no_level_gate': ('cloud_upsert_scope_messages', [("  IF s.message_scope IS DISTINCT FROM 'all' THEN                                              /*SCOPEW:level*/\n    RETURN jsonb_build_object('ok', false, 'error', 'level_not_allowed');\n  END IF;\n", '')],
                      'the writer trusts the desktop to call it only at level all', ['W1_level_gate']),
    'window_one_channel': ('cloud_upsert_scope_messages', [(WIN, 's.scope_text_days')], 'one window for both channels', ['W2_window']),
    'window_from_row': ('cloud_upsert_scope_messages', [(WIN, "coalesce((r ->> 'window_days')::integer, " + WIN + ")")],
                        'the window read from the row', ['W2_window']),
    'no_date_check': ('cloud_upsert_scope_messages', [("      IF v_when IS NULL THEN\n        v_reason := 'no_date';", "      IF false THEN\n        v_reason := 'no_date';")],
                      'a row with no message time accepted (then never aged by its window)', ['W_NODATE']),
    'future_none': ('cloud_upsert_scope_messages', [("      ELSIF v_when > now() + public._cloud_scope_future_skew() THEN\n        v_reason := 'future_date';", "      ELSIF false THEN\n        v_reason := 'future_date';")],
                    'the writer accepts any future message time', ['FUT1_future_date']),
    'future_ge': ('cloud_upsert_scope_messages', [("      ELSIF v_when > now() + public._cloud_scope_future_skew() THEN", "      ELSIF v_when >= now() + public._cloud_scope_future_skew() THEN")],
                  'the skew boundary off by one', ['FUT1_future_date']),
    'future_writer_only': ('_cloud_scope_arm', [("         AND (p_when IS NULL OR p_when > now() + public._cloud_scope_future_skew()                                   /*ARM:future*/\n              OR ", "         AND (p_when IS NULL\n              OR ")],
                           'the likely wrong fix: the writer refuses, the erase still trusts a stored future time', ['FUT1_future_date']),
    'no_active_gate': ('cloud_upsert_scope_messages', [("  IF public._cloud_install_inactive(v_uid, p_source_install_id) THEN                         /*GATE:active:scope_messages*/\n    RETURN jsonb_build_object('ok', false, 'error', 'computer_not_active');\n  END IF;\n", '')],
                       'the one-computer gate not copied', ['W3_gates']),
    'no_all_switch': ('cloud_upsert_scope_messages', [('w.messages_upload AND w.messages_all', 'w.messages_upload')],
                      'the release switch not read by the writer', ['W3_gates']),
    'version0': ('cloud_upsert_scope_messages', [("k.thread_key, 'none', 1                 /*SCOPEW:version1*/", "k.thread_key, 'none', 0                 /*SCOPEW:version1*/"),
                                                 ('scope_written_at = now(), version = m.version + 1,', 'scope_written_at = now(), version = m.version,')],
                 'new copies left at version 0', ['W5_unused_delete']),
    'w_no_owner': ('cloud_upsert_scope_messages', [("     WHERE m.owner_user_id = v_uid AND m.source_install_id = p_source_install_id\n       AND m.channel_kind = v_kind AND m.local_message_id = r ->> 'local_id';",
                                                    "     WHERE m.source_install_id = p_source_install_id\n       AND m.channel_kind = v_kind AND m.local_message_id = r ->> 'local_id' ORDER BY m.owner_user_id = v_uid LIMIT 1;"),
                                                   ('       WHERE m.id = cur.id AND m.owner_user_id = v_uid\n', '       WHERE m.id = cur.id\n')],
                   "the row looked up by computer and key without the owner (the other owner's row taken first)", ['W_OWN']),
    'no_stale_rule': ('cloud_upsert_scope_messages', [(' AND cur.scope_written_at >= s.scope_raised_at\n', '\n')],
                      'status from the stored scope version alone (a re-raised copy stays hidden for good)', ['STALE1_restamp']),
    'list_no_stale': ('cloud_list_install_rows', [("\n                            OR m.scope_written_at < (SELECT s.scope_raised_at FROM public.cloud_autosave_settings s WHERE s.user_id = v_uid),\n", ',\n')],
                      'the list shows a stale copy as live (the desktop never re-sends it)', ['STALE1_restamp']),
    'list_no_owner': ('cloud_list_install_rows', [('             WHERE m.owner_user_id = v_uid                                                    /*OWNER:scope_list*/\n               AND m.source_install_id',
                                                   '             WHERE m.source_install_id')],
                      'the scope list keyed on the computer alone', ['LIST1']),
    'tomb_level_gate': ('cloud_tombstone', [("  IF p_kind = 'scope_message' THEN                                                           /*TOMB:scope*/\n",
                                              "  IF p_kind = 'scope_message' THEN                                                           /*TOMB:scope*/\n"
                                              "    IF (SELECT x.message_scope FROM public.cloud_autosave_settings x WHERE x.user_id = v_uid) IS DISTINCT FROM 'all' THEN\n"
                                              "      RETURN jsonb_build_object('ok', false, 'error', 'level_not_allowed');\n    END IF;\n")],
                        'the scope tombstone gated by level like the writer', ['TOMB1']),
    'tomb_delete': ('cloud_tombstone', [("    UPDATE public.cloud_messages m SET scope_reason = 'none', scope_content_hash = NULL, updated_at = now()\n     WHERE m.id = ANY (v_live);",
                                          '    DELETE FROM public.cloud_messages m WHERE m.id = ANY (v_live);')],
                    'the scope tombstone deletes instead of the orphan rule (a deal message lost)', ['TOMB1']),
    'tomb_no_install': ('cloud_tombstone', [('         AND m.source_install_id = p_source_install_id                                         /*INSTALL:scope_tombstone*/\n', '')],
                        'the deal join removed with nothing in its place', ['TOMB_INST_OWN']),
    'tomb_no_owner': ('cloud_tombstone', [('       WHERE m.owner_user_id = v_uid                                                           /*OWNER:scope_tombstone*/\n         AND m.source_install_id',
                                           '       WHERE m.source_install_id')],
                      'a tombstone by id and computer alone', ['TOMB_INST_OWN']),
    'arm_one_window': ('_cloud_scope_arm', [("CASE p_kind WHEN 'text' THEN p_text_days ELSE p_email_days END", 'p_text_days')],
                       'one window for both channels in the erase', ['AGE1']),
    'arm_le': ('_cloud_scope_arm', [('OR p_when < now() - make_interval', 'OR p_when <= now() - make_interval')], 'the window boundary off by one', ['AGE1']),
    'arm_no_null': ('_cloud_scope_arm', [('         AND (p_when IS NULL OR p_when > now()', '         AND (p_when > now()')],
                    'a copy with no message time never aged', ['AGE1']),
    'arm_b_off': ('_cloud_scope_arm', [("    WHEN p_scope IS DISTINCT FROM 'all' AND p_written_at < p_lowered_at THEN 'lowered'", "    WHEN false THEN 'lowered'")],
                  'arm (b) missing: a lower is never erased', ['LOW2']),
    'erase_delete': ('cloud_scope_erase', [("    UPDATE public.cloud_messages m SET scope_reason = 'none', scope_content_hash = NULL, updated_at = now()\n     WHERE m.id = ANY (v_ids)",
                                             "    DELETE FROM public.cloud_messages m\n     WHERE m.id = ANY (v_ids)")],
                     'the arms delete instead of the orphan rule (deal messages lost)', ['AGE1', 'LOW2']),
    'erase_no_owner': ('cloud_scope_erase', [("             WHERE m.owner_user_id = p_owner AND m.scope_reason = 'all' AND m.removed_at IS NULL   /*OWNER:scope_erase*/",
                                               "             WHERE m.scope_reason = 'all' AND m.removed_at IS NULL   /*OWNER:scope_erase*/"),
                                              ('     WHERE m.id = ANY (v_ids) AND m.owner_user_id = p_owner AND', '     WHERE m.id = ANY (v_ids) AND')],
                       "the erase batch not limited to the call's owner", ['OWN_E']),
    'owners_no_step': ('cloud_scope_erase_owners', [('    UPDATE public.cloud_blob_erase_runs r SET scope_step_at = now() WHERE r.id = p_run_id;      /*SCOPEO:step*/\n', '    NULL;\n')],
                       'the scope round never marks the run (the level can never be raised)', ['GATE2_real']),
    'owners_no_caller_check': ('cloud_scope_erase_owners', [("  IF auth.role() IS DISTINCT FROM 'service_role' THEN                                            /*CALLER:scope_erase_owners*/", '  IF false THEN')],
                               'the grant as the only caller check', ['CALLER_DRY']),
    'erase_no_caller_check': ('cloud_scope_erase', [("  IF auth.role() IS DISTINCT FROM 'service_role' THEN                                            /*CALLER:scope_erase*/", '  IF false THEN')],
                              'the grant as the only caller check', ['CALLER_DRY']),
    'vanish_unhandled': ('cloud_upsert_scope_messages', [
        (STMT['cloud_upsert_scope_messages'][STMT['cloud_upsert_scope_messages'].index('    IF cur.id IS NULL THEN                                                                    /*SCOPEW:vanished*/'):
                                             STMT['cloud_upsert_scope_messages'].index('    -- A row counts')], ''),
        (STMT['cloud_upsert_scope_messages'][STMT['cloud_upsert_scope_messages'].index('  -- no answer names a stored row'):
                                             STMT['cloud_upsert_scope_messages'].index("  RETURN jsonb_build_object('ok', true, 'results', out);")], '')],
                         'the text before the review: a vanished row answered applied with no stored row', ['W_VANISH']),
    'vanish_no_relock': ('cloud_upsert_scope_messages', [
        (STMT['cloud_upsert_scope_messages'][STMT['cloud_upsert_scope_messages'].index('      SELECT m.id, m.scope_reason, m.removed_at, m.scope_written_at, m.scope_version, m.scope_content_hash, m.body_truncated INTO cur\n        FROM'):
                                             STMT['cloud_upsert_scope_messages'].index('       FOR UPDATE;                                                                              /*SCOPEW:relock*/\n') + len('       FOR UPDATE;                                                                              /*SCOPEW:relock*/\n')], '')],
                         'the likely wrong fix: inserted again but never looked up and locked', ['W_VANISH']),
    'no_byte_cap': ('cloud_scope_erase', [('   WHERE w.n = 1 OR w.run <= v_cap;', '   WHERE true;')], 'the byte cap dropped', ['ERASE_LIMIT']),
    'more_false': ('cloud_scope_erase', [("'more', EXISTS (SELECT 1 FROM public.cloud_messages m", "'more', false AND EXISTS (SELECT 1 FROM public.cloud_messages m")],
                   "'more' never set (the job stops after one batch)", ['ERASE_LIMIT']),
    'limit_null_one': ('cloud_scope_erase', [('coalesce(p_limit, 1000)', 'coalesce(p_limit, 0)')], 'a NULL limit read as 1', ['LIMIT_SWEEP']),
    'erase_dry_writes': ('cloud_scope_erase', [("  IF p_dry_run THEN\n    SELECT count(*) FILTER", "  IF false THEN\n    SELECT count(*) FILTER")],
                         'a dry run that erases', ['CALLER_DRY']),
}
# Units with no mutant (stated): W4_one_row (two rows are impossible under cloud_messages_local_uq), ERASE_ACID (one
# transaction by construction; its control is the injected failure), OWNERS1, V3_READ (a reader change is caught by the
# production kit's body pins of the M2 readers).


def mutant_stmt(k):
    fn, edits, _w, _u = MUTANTS[k]
    s = STMT[fn]
    for a, b in edits:
        once(s, a, f'mutant {k}')
        s = s.replace(a, b)
    return s


_CONT = {'AND', 'OR', 'NOT', 'IS', 'IN', 'THEN', 'ELSE', 'WHEN', 'END', 'SELECT', 'FROM', 'WHERE', 'BY', 'ON', 'AS', 'LIMIT',
         'ORDER', 'GROUP', 'SET', 'INTO', 'VALUES', 'RETURNING', 'USING', 'JOIN', 'LOOP', 'IF', 'BEGIN', 'DECLARE', 'CASE',
         'FILTER', 'OVER', 'DISTINCT', 'WITH', 'FOR', 'UPDATE', 'DELETE', 'INSERT', 'PERFORM', 'RETURN', 'RAISE', 'EXCEPTION',
         'ELSIF', 'NULL;', 'LIKE', 'BETWEEN', 'EXISTS', 'ANY', 'ALL', 'ASC', 'DESC', 'SKIP', 'LOCKED', 'STRICT', 'CONTINUE'}


def _bare(t):
    t = re.sub(r'--[^\n]*', lambda m: ' ' * len(m.group(0)), t)
    t = re.sub(r'/\*.*?\*/', lambda m: ' ' * len(m.group(0)), t, flags=re.S)
    return re.sub(r"'(?:[^']|'')*'", lambda m: "'" + 'x' * (len(m.group(0)) - 2) + "'", t)


def mutant_shape_problems(k):
    """what a mutant edit can break without a parser: unbalanced parentheses in the mutated statement, or two expressions
    joined at an edit point with no operator, comma or keyword between them (the a26 shape: 'IS NULL' then 'false)').
    It cannot see type errors, unknown names, or a wrong token away from an edit point."""
    fn, edits, _w, _u = MUTANTS[k]
    out, st = [], STMT[fn]
    for a, b in edits:
        i = st.index(a)
        st = st[:i] + b + st[i + len(a):]
        bare = _bare(st)
        for j in sorted({i, i + len(b)}):
            left = re.findall(r"[A-Za-z_0-9.]+|'[^']*'|[^\sA-Za-z_0-9.']", bare[:j])
            right = re.findall(r"[A-Za-z_0-9.]+|'[^']*'|[^\sA-Za-z_0-9.']", bare[j:])
            if not left or not right:
                continue
            l, r = left[-1], right[0]
            lw = re.fullmatch(r"[A-Za-z_0-9.]+|'[^']*'|\)", l) and l.upper() not in _CONT
            # a word then '(' is a call; '(' counts only after ')' or a literal
            rw = (re.fullmatch(r"[A-Za-z_0-9.]+|'[^']*'", r) and r.upper() not in _CONT) or (r == '(' and (l == ')' or l.startswith("'")))
            if lw and rw:
                out.append(f'mutant {k}: {l!r} then {r!r} with no separator at an edit point')
    bare = _bare(body(st))
    if bare.count('(') != bare.count(')'):
        out.append(f'mutant {k}: unbalanced parentheses')
    return out


assert not [p for k in MUTANTS for p in mutant_shape_problems(k)], [p for k in MUTANTS for p in mutant_shape_problems(k)]
MUT_MD5 = {k: md5(body(mutant_stmt(k))) for k in MUTANTS}
for _k in MUTANTS:
    assert MUT_MD5[_k] != BODY_MD5[MUTANTS[_k][0]], _k
    assert set(MUTANTS[_k][3]) <= set(UNIT_NAMES), _k


def mutant_block(k):
    fn = MUTANTS[k][0]
    return (f"-- MUTANT {k}: {MUTANTS[k][2]}. Created directly after the migration text (its post-check would refuse it).\n"
            + mutant_stmt(k) + f"""
DO $mut$
BEGIN
  IF (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = pg_catalog.to_regprocedure('{FN[fn][0]}')) IS DISTINCT FROM '{MUT_MD5[k]}' THEN
    RAISE EXCEPTION 'MUTANT {k} NOT APPLIED';
  END IF;
END
$mut$;
""")


BUILD = md5(rd(A.HELPERS) + APPLY_A + MIGRATION + A.FIXTURE_THRESHOLD + A.FIXTURE + FX3B + ''.join(UNITS))


def controls(mode):
    mut = mutant_block(mode) if mode in MUTANTS else ''
    what = 'the apply text of 20261209100000, this migration, fixture, units' + ('' if mode == 'fix' else f', mutant {mode}')
    return (head(f'controls-{mode}', what) + rd(A.HELPERS) + APPLY_A + '\n' + MIGRATION + '\n' + A.FIXTURE_THRESHOLD + A.FIXTURE + FX3B + mut
            + "DO $units$\nDECLARE res jsonb := '{}'::jsonb;\nBEGIN\n" + ''.join(UNITS)
            + f"  RAISE EXCEPTION 'S3B_CONTROLS %', jsonb_build_object('mode', '{mode}', 'build', '{BUILD}', 'units', res)::text;\nEND\n$units$;\n")


# C6: the migration's own checks, broken one at a time (each must be refused naming its row); 'clean' must pass.
C6 = {
    'grant_writer_anon': ('GRANT EXECUTE ON FUNCTION public.cloud_upsert_scope_messages(uuid, uuid, jsonb) TO authenticated;\n',
                          'GRANT EXECUTE ON FUNCTION public.cloud_upsert_scope_messages(uuid, uuid, jsonb) TO authenticated;\n'
                          'GRANT EXECUTE ON FUNCTION public.cloud_upsert_scope_messages(uuid, uuid, jsonb) TO anon;\n',
                          'cloud_upsert_scope_messages execute anon'),
    'grant_erase_authenticated': ('GRANT EXECUTE ON FUNCTION public.cloud_scope_erase(uuid, uuid, boolean, integer) TO service_role;\n',
                                  'GRANT EXECUTE ON FUNCTION public.cloud_scope_erase(uuid, uuid, boolean, integer) TO service_role, authenticated;\n',
                                  'cloud_scope_erase execute authenticated'),
    'arm_public': ('REVOKE ALL ON FUNCTION public._cloud_scope_arm(text, integer, integer, timestamptz, text, timestamptz, timestamptz) FROM PUBLIC, anon, authenticated, service_role;\n',
                   '', '_cloud_scope_arm execute public'),
    'writer_not_definer': ("RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $f$\nDECLARE v_uid uuid := auth.uid(); s record; r jsonb;",
                           "RETURNS jsonb LANGUAGE plpgsql VOLATILE SET search_path = '' AS $f$\nDECLARE v_uid uuid := auth.uid(); s record; r jsonb;",
                           'cloud_upsert_scope_messages definer owner config'),
    'step_written_elsewhere': ("  -- the arm is read again in the write",
                               "  UPDATE public.cloud_blob_erase_runs r SET scope_step_at = now() WHERE false;\n  -- the arm is read again in the write",
                               'bodies writing scope_step_at'),
    'run_twice': (None, None, 'objects of 20261209110000 already present'),
    'no_v3a': (None, None, 'ledger and objects of 20261209100000'),
}
C6_EXPECT = {k: v[2] for k, v in C6.items()}


def c6(variant):
    if variant == 'clean':
        text = APPLY_A + '\n' + MIGRATION
    elif variant == 'run_twice':
        text = APPLY_A + '\n' + MIGRATION + '\n' + MIGRATION
    elif variant == 'no_v3a':
        text = MIGRATION
    else:
        a, b, _ = C6[variant]
        once(MIGRATION, a, f'c6 {variant}')
        text = APPLY_A + '\n' + MIGRATION.replace(a, b)
    return (head(f'c6-{variant}', 'the migration text ' + ('as written: its post-check must pass' if variant == 'clean'
                                                          else f'changed ({variant}): it must be refused naming {C6_EXPECT[variant]}'))
            + text + "\nDO $c6$ BEGIN RAISE EXCEPTION 'S3B_C6 clean applied'; END $c6$;\n")


C6_VARIANTS = ['clean'] + list(C6)

# The production kit's post-check of this migration, run on the real catalogue inside a rolled-back stage (after the
# migration text): 'pc-clean' must pass (it measures pg_get_indexdef's text of the expression key before part B);
# 'pc-index-owner-only' builds the scan index without its expression key and must be refused by that post-check.
PROD_PC = 'supabase/tests/backlog-4263-prod/postcheck-20261209110000.sql'
IDX_DDL = 'ON public.cloud_messages (owner_user_id, (coalesce(sent_at, received_at)))'
once(APPLY, IDX_DDL, 'scan index DDL')
# the apply text (the migration and its ledger row: the production post-check requires the ledger row)
PC = {'pc-clean': APPLY, 'pc-index-owner-only': APPLY.replace(IDX_DDL, 'ON public.cloud_messages (owner_user_id)')}
PC_EXPECT = {'pc-index-owner-only': 'POSTCHECK 20261209110000 FAILED: index cloud_messages_scope_owner_idx: want'}


def pc_stage(v):
    return (head(v, 'the migration text' + (' as written' if v == 'pc-clean' else ' with the scan index on (owner_user_id) only')
                 + ', then the production post-check of 20261209110000 (it must ' + ('pass' if v == 'pc-clean' else 'refuse it') + ')')
            + APPLY_A + '\n' + PC[v] + '\n' + rd(PROD_PC).rstrip().rstrip(';') + ';\n'
            + f"DO $pc$ BEGIN RAISE EXCEPTION 'S3B_PC {v} passed'; END $pc$;\n")


# PR-2 part B's REAL answer b05 (window-nas-pr2b, 2026-12-10, first line byte for byte; no id, no address): the production
# post-check refusing the scan index as the old reader saw it
REAL_B05 = '{"message": "Failed to run sql query: ERROR:  22P02: invalid input syntax for type integer: \\"POSTCHECK 20261209110000 FAILED: index cloud_messages_scope_owner_idx: want cloud_messages unique=false (owner_user_id,(coalesce(sent_at,received_at))) partial=true, got cloud_messages unique=false (owner_user_id) partial=true || REPORT ONLY: none\\"\\n"}'


# Rollback stages (all rolled back). 'order' rolls this migration back, then 20261209100000.
RB_READ = """DO $rbr$
BEGIN
  RAISE EXCEPTION 'S3B_ROLLBACK %', jsonb_build_object(
    'tomb', (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = pg_catalog.to_regprocedure('""" + TOMB_SIG + """')),
    'list', (SELECT md5(prosrc) FROM pg_catalog.pg_proc WHERE oid = pg_catalog.to_regprocedure('""" + LIST_SIG + """')),
    'writer', pg_catalog.to_regprocedure('public.cloud_upsert_scope_messages(uuid,uuid,jsonb)') IS NOT NULL,
    'v3a', pg_catalog.to_regprocedure('public._cloud_scope_ready()') IS NOT NULL,
    'ledger', (SELECT jsonb_agg(m.version ORDER BY m.version) FROM supabase_migrations.schema_migrations m WHERE m.version >= '20261209100000'))::text;
END
$rbr$;
"""
PLANT_ALL = """DO $plant$
BEGIN
  INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, channel, subject, body_text, sent_at,
                                     scope_reason, scope_content_hash, scope_version, scope_written_at)
  VALUES (pg_temp.f('A'), pg_temp.f('IA'), 'email', 'fx4271s3b-rb', 'email', 'S3B rb', 'rb', now(), 'all', repeat('a', 64), 1, now());   -- DIRECT
END
$plant$;
"""
RB_STAGES = {
    'rollback': ('apply 20261209100000 and this migration, roll this one back, read', APPLY_A + '\n' + APPLY + '\n' + ROLLBACK + '\n' + RB_READ),
    'rollback-order': ('apply both, roll back this one, then 20261209100000, read', APPLY_A + '\n' + APPLY + '\n' + ROLLBACK + '\n' + A.ROLLBACK + '\n' + RB_READ),
    'rollback-alone': ('this rollback on a database without this migration: refused before a new column is named', APPLY_A + '\n' + ROLLBACK),
    'rollback-rows': ('apply both, a level-all copy, this rollback: refused', rd(A.HELPERS) + APPLY_A + '\n' + APPLY + '\n' + A.FIXTURE + PLANT_ALL + ROLLBACK),
    'rollback-a-first': ('apply both, then the rollback of 20261209100000: refused while this one is applied', APPLY_A + '\n' + APPLY + '\n' + A.ROLLBACK),
}
NOT_REFUSED = "DO $nr$ BEGIN RAISE EXCEPTION 'S3B_ROLLBACK_NOT_REFUSED the rollback above was not refused (rolled back here)'; END $nr$;\n"
for _k in ('rollback-alone', 'rollback-rows', 'rollback-a-first'):
    RB_STAGES[_k] = (RB_STAGES[_k][0], RB_STAGES[_k][1] + '\n' + NOT_REFUSED)
RB_EXPECT = {'rollback-alone': 'cloud_upsert_scope_messages missing', 'rollback-rows': 'a level-all copy is stored',
             'rollback-a-first': '20261209110000 is applied: roll it back first'}

# ------------------------------------------------------------------------------------------------ two-session pairs
# A committed fixture (tsb-setup, run in the committing sitting with both migrations applied): one owner at level 'all'
# (windows 30/30), a deal with one linked message m1 (also a scope copy), a deal-less copy m2 dated 60 days back (aged),
# the release switch messages_all on, one finished live run. tsb-teardown removes all of it and turns the switch off.
# Each pair: session 1 calls and holds its transaction until it sees a backend blocked by it (or 3 s for a pair where
# session 2 must not wait), then RAISEs (rolled back); session 2 waits for session 1's advisory lock, calls, reports.
RACE_EMAIL = 'fx4271s3b-race@example.test'
RACE_SLUG = 'fx4271s3b-race'
_UID = f"(SELECT u.id FROM auth.users u WHERE u.email = '{RACE_EMAIL}')"
_INST = f"(SELECT d.source_install_id FROM public.cloud_deals d WHERE d.owner_user_id = {_UID} ORDER BY d.id LIMIT 1)"
_DEAL = f"(SELECT d.id FROM public.cloud_deals d WHERE d.owner_user_id = {_UID} ORDER BY d.id LIMIT 1)"
_RUN = "(SELECT r.id FROM public.cloud_blob_erase_runs r WHERE r.counts ? 'fx4271s3b_race' ORDER BY r.started_at DESC LIMIT 1)"
_SROW = ("jsonb_build_array(jsonb_build_object('local_id', 'fx4271s3b-race-' || %s, 'channel_kind', 'email', 'content_hash', "
         "encode(sha256(convert_to('race' || %s || clock_timestamp()::text, 'UTF8')), 'hex'), 'channel', 'email', 'direction', 'inbound', "
         "'subject', 'S3B race', 'body_text', 'race body ' || clock_timestamp()::text, 'participants', NULL, 'sent_at', (now() - interval '1 day')::text))")
TSB_CALL = {
    'scope_m1': ('authenticated', f"format('SELECT to_jsonb(public.cloud_upsert_scope_messages(%L::uuid, %L::uuid, %L::jsonb))', v_uid, v_inst, {_SROW % (q('m1'), q('m1'))})"),
    'scope_m2': ('authenticated', f"format('SELECT to_jsonb(public.cloud_upsert_scope_messages(%L::uuid, %L::uuid, %L::jsonb))', v_uid, v_inst, {_SROW % (q('m2'), q('m2'))})"),
    'deal_m1': ('authenticated', "format('SELECT to_jsonb(public.cloud_upsert_messages(%L::uuid, %L::uuid, %L::uuid, %L::jsonb))', v_uid, v_inst, v_deal, "
                "jsonb_build_array(pg_temp.mrow('fx4271s3b-race-m1', 'email', 'Race', 'race deal body ' || clock_timestamp()::text, NULL, '2026-12-01T10:00:00Z', NULL, 'contact', false, NULL)))"),
    'deal_m3': ('authenticated', "format('SELECT to_jsonb(public.cloud_upsert_messages(%L::uuid, %L::uuid, %L::uuid, %L::jsonb))', v_uid, v_inst, v_deal, "
                "jsonb_build_array(pg_temp.mrow('fx4271s3b-race-m3', 'email', 'Race', 'race deal body m3', NULL, '2026-12-01T10:00:00Z', NULL, 'contact', false, NULL)))"),
    'off': ('authenticated', "format('SELECT to_jsonb(public.set_my_cloud_autosave(%L::uuid, false, NULL::integer, NULL::uuid))', v_uid)"),
    'lower': ('authenticated', "format('SELECT to_jsonb(public.set_my_cloud_message_scope(%L::uuid, NULL::uuid, %L, NULL::integer, NULL::integer, NULL::integer))', v_uid, 'deal')"),
    'erase': ('service_role', f"format('SELECT public.cloud_scope_erase(%L::uuid, %L::uuid, false, 1000)', {_RUN}, v_uid)"),
}
# name -> (session 1 call, session 2 call, expectation, the race control, session 1 commits, session 1's statement before its call,
#          the local id session 2 reports on)
# expectation: 'wait' (session 2 waits >= 900 ms, then succeeds), 'skip_aged0' (no wait, erase answers aged 0),
# 'skip_state' (no wait, erase answers state skipped: the settings row is held FOR UPDATE by the setter,
# 20261209100000 migration :169 /*SCOPE:lock*/, and the erase takes it FOR SHARE SKIP LOCKED, /*SCOPEE:settings_lock*/)
_M3_AGED = "UPDATE public.cloud_messages SET sent_at = now() - interval '60 days' WHERE owner_user_id = v_uid AND local_message_id = 'fx4271s3b-race-m3';   -- DIRECT: aged"
TSB_PAIRS = {
    'scope-vs-deal': ('scope_m1', 'deal_m1', 'wait', 'C-RACE-1', False, '', 'm1'), 'deal-vs-scope': ('deal_m1', 'scope_m1', 'wait', 'C-RACE-1', False, '', 'm1'),
    'scope-vs-off': ('scope_m1', 'off', 'wait', 'C-RACE-2', False, '', 'm1'), 'off-vs-scope': ('off', 'scope_m1', 'wait', 'C-RACE-2', False, '', 'm1'),
    'scope-vs-lower': ('scope_m1', 'lower', 'wait', 'C-RACE-3', False, '', 'm1'), 'lower-vs-scope': ('lower', 'scope_m1', 'wait', 'C-RACE-3', False, '', 'm1'),
    'erase-vs-resend': ('erase', 'scope_m2', 'wait', 'C-RACE-4', False, '', 'm2'), 'resend-vs-erase': ('scope_m2', 'erase', 'skip_aged0', 'C-RACE-4', False, '', 'm2'),
    'setter-vs-erase': ('lower', 'erase', 'skip_state', 'C-RACE-6/6a', False, '', 'm2'),
    # committing pairs (run last, in this order): session 1 COMMITS, session 2 rolls back; tsb-teardown removes what remains
    'erase-then-resend': ('erase', 'scope_m2', 'wait', 'C-RACE-4 commit order', True, '', 'm2'),
    'arm-then-deal': ('erase', 'deal_m3', 'wait', 'C-RACE-7', True, _M3_AGED, 'm3'),
}
TSB_COMMIT = [n for n, v in TSB_PAIRS.items() if v[4]]
assert list(TSB_PAIRS)[-len(TSB_COMMIT):] == TSB_COMMIT, 'committing pairs run last'
TSB_SETUP = (head('tsb-setup', 'two-session setup (needs 20261209100000 and 20261209110000 COMMITTED): COMMITS one race owner, its rows, the switches messages_upload and messages_all on (prior values kept in the run row), one finished live run', commits=True)
             + rd(A.HELPERS) + A.FIXTURE.split('DO $fx$')[0] + FX3B.split('DO $fx3b$')[0] + f"""DO $tsbfx$
DECLARE r jsonb; u uuid := gen_random_uuid(); o uuid := gen_random_uuid(); cur integer := public._cloud_autosave_current_notice_version(); w record;
BEGIN
  IF pg_catalog.to_regprocedure('public.cloud_upsert_scope_messages(uuid,uuid,jsonb)') IS NULL OR EXISTS (SELECT 1 FROM auth.users WHERE email = '{RACE_EMAIL}')
     OR EXISTS (SELECT 1 FROM public.cloud_blob_erase_runs WHERE counts ? 'fx4271s3b_race') THEN
    RAISE EXCEPTION 'S3B_TS_REFUSED 20261209110000 not applied, or the race fixture already exists';
  END IF;
  SELECT x.messages_upload, x.messages_all INTO w FROM public.cloud_release_switches x WHERE x.id;
  -- DIRECT: the finished live run the erase calls name; it also keeps the switches' prior values for the teardown
  INSERT INTO public.cloud_blob_erase_runs (mode, outcome, started_at, ended_at, counts)
  VALUES ('live', 'ok', now() - interval '10 minutes', now() - interval '9 minutes',
          jsonb_build_object('fx4271s3b_race', 1, 'prior_upload', w.messages_upload, 'prior_all', w.messages_all));
  PERFORM pg_temp.put('A', u);
  PERFORM pg_temp.put('IA', gen_random_uuid());
  SET LOCAL session_replication_role = replica;   -- DIRECT (as the kit's BASE): user, organization, membership, plan
  INSERT INTO public.organizations (id, name, slug) VALUES (o, 'Fixture S3B race', '{RACE_SLUG}');
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (o, (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1), '{{"cloud_autosave_assignable":{{"enabled":true}}}}');
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  VALUES (u, '{RACE_EMAIL}', 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000', '{{"provider":"email"}}', '{{}}', now(), now());
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name) VALUES (u, '{RACE_EMAIL}', 'email', u::text, 'Fixture S3B race') ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status) VALUES (gen_random_uuid(), o, u, 'agent', 'active');
  SET LOCAL session_replication_role = origin;
  PERFORM set_config('fx.O', o::text, true);
  PERFORM set_config('fx.u', u::text, true);
  r := pg_temp.j(pg_temp.call_as(NULL, '{lit(A.ASSIGN)}', 'service_role'));
  PERFORM pg_temp.fx_check('assign', r ->> 'state' = 'assigned', r);
  INSERT INTO public.cloud_autosave_settings (user_id, enabled, notice_version, accepted_at, enabled_at) VALUES (u, true, cur, now(), now());   -- DIRECT
  PERFORM set_config('keepr.scope_setter', 'on', true);   -- DIRECT through the setter's flag: level 'all', windows 30/30
  UPDATE public.cloud_autosave_settings SET message_scope = 'all', scope_text_days = 30, scope_email_days = 30, scope_raised_at = now() - interval '1 hour' WHERE user_id = u;
  PERFORM set_config('keepr.scope_setter', 'off', true);
  UPDATE public.cloud_release_switches SET messages_upload = true, messages_all = true WHERE id;   -- DIRECT, for the sitting; teardown restores both
  PERFORM pg_temp.deal('A', 'IA', 'dR', 'active');
  PERFORM pg_temp.msgs('A', 'IA', 'dR', jsonb_build_array(pg_temp.mrow('fx4271s3b-race-m1', 'email', 'Race', 'race deal body', NULL, '2026-12-01T10:00:00Z', NULL, 'contact', false, NULL)));
  r := pg_temp.as_user('A', 'cloud_upsert_scope_messages', '%L::uuid, %L::uuid, %L::jsonb', pg_temp.s('A'), pg_temp.s('IA'),
         jsonb_build_array(jsonb_build_object('local_id', 'fx4271s3b-race-m2', 'channel_kind', 'email', 'content_hash', repeat('b', 64), 'channel', 'email',
                                              'subject', 'S3B race', 'body_text', 'race body', 'sent_at', (now() - interval '1 day')::text),
                           jsonb_build_object('local_id', 'fx4271s3b-race-m3', 'channel_kind', 'email', 'content_hash', repeat('d', 64), 'channel', 'email',
                                              'subject', 'S3B race', 'body_text', 'race body m3', 'sent_at', (now() - interval '1 day')::text))::text);
  PERFORM pg_temp.fx_check('scope copies m2 m3', r ->> 'ok' = 'true' AND pg_temp.ws(r) = '["applied", "applied"]', r);
  UPDATE public.cloud_messages SET sent_at = now() - interval '60 days' WHERE owner_user_id = u AND local_message_id = 'fx4271s3b-race-m2';   -- DIRECT: aged
END
$tsbfx$;
SELECT 'S3B_TS_SETUP done' AS result;
""")
_PRIOR = lambda k: f"(SELECT (r.counts ->> 'prior_{k}')::boolean FROM public.cloud_blob_erase_runs r WHERE r.counts ? 'fx4271s3b_race' ORDER BY r.started_at LIMIT 1)"
TSB_TEARDOWN = (head('tsb-teardown', 'two-session teardown: COMMITS the removal of the race fixture and restores both switches to their values before tsb-setup', commits=True)
                + f"""CREATE TEMP TABLE t_org ON COMMIT DROP AS SELECT o.id FROM public.organizations o WHERE o.slug = '{RACE_SLUG}';
CREATE TEMP TABLE t_prior ON COMMIT DROP AS SELECT {_PRIOR('upload')} AS upload, {_PRIOR('all')} AS all_;
UPDATE public.cloud_release_switches w SET messages_upload = coalesce(p.upload, false), messages_all = coalesce(p.all_, false) FROM t_prior p WHERE w.id;
DELETE FROM public.organizations WHERE id IN (SELECT id FROM t_org);
DELETE FROM auth.users WHERE email = '{RACE_EMAIL}';
DELETE FROM public.users WHERE email = '{RACE_EMAIL}';
DELETE FROM public.billing_change_log WHERE organization_id IN (SELECT id FROM t_org);
DELETE FROM public.cloud_blob_erase_runs WHERE counts ? 'fx4271s3b_race';
SELECT 'S3B_TS_TEARDOWN ' || jsonb_build_object(
  'users', (SELECT count(*) FROM auth.users WHERE email = '{RACE_EMAIL}'),
  'messages', (SELECT count(*) FROM public.cloud_messages WHERE local_message_id LIKE 'fx4271s3b-race-%'),
  'runs', (SELECT count(*) FROM public.cloud_blob_erase_runs WHERE counts ? 'fx4271s3b_race'),
  'prior_upload', (SELECT p.upload FROM t_prior p), 'prior_all', (SELECT p.all_ FROM t_prior p),
  'messages_upload', (SELECT w.messages_upload FROM public.cloud_release_switches w WHERE w.id),
  'messages_all', (SELECT w.messages_all FROM public.cloud_release_switches w WHERE w.id))::text AS result;
""")


def tsb_session(name, which):
    c1, c2, expect, ctl, commits, pre, lid = TSB_PAIRS[name]
    role, call = TSB_CALL[c1 if which == 1 else c2]
    k1 = 4271300 + 2 * list(TSB_PAIRS).index(name)
    who = 'NULL' if role == 'service_role' else 'v_uid'
    wait = expect == 'wait'
    if which == 1:
        end = (f"""  RAISE NOTICE 'session 1 commits';
  PERFORM set_config('fx.c1', jsonb_build_object('pair', '{name}', 'answer_ok', a ->> 'ok' = 'true' OR a ->> 'success' = 'true',
                                                 'seen_blocked', other IS NOT NULL, 'held_ms', (extract(epoch FROM clock_timestamp() - t0) * 1000)::int,
                                                 'aged', a ->> 'aged')::text, true);""" if commits else
               f"""  RAISE EXCEPTION 'S3B_TS_S1 %', jsonb_build_object('pair', '{name}', 'answer_ok', a ->> 'ok' = 'true' OR a ->> 'success' = 'true',
                                                    'seen_blocked', other IS NOT NULL, 'held_ms', (extract(epoch FROM clock_timestamp() - t0) * 1000)::int,
                                                    'aged', a ->> 'aged', 'state', a ->> 'state')::text;""")
        body_ = f"""{('  ' + pre + chr(10)) if pre else ''}  a := pg_temp.j(pg_temp.call_as({who}, {call}, '{role}'));
  PERFORM pg_advisory_xact_lock({k1});
  t0 := clock_timestamp();
  LOOP
    SELECT x.pid INTO other FROM pg_catalog.pg_stat_activity x WHERE pg_backend_pid() = ANY (pg_catalog.pg_blocking_pids(x.pid)) LIMIT 1;
    EXIT WHEN other IS NOT NULL OR clock_timestamp() - t0 > interval '{'15' if wait else '3'} seconds';
    PERFORM pg_sleep(0.05);
  END LOOP;
  IF other IS NOT NULL THEN PERFORM pg_sleep(1.0); END IF;
{end}"""
    else:
        body_ = f"""  t0 := clock_timestamp();
  LOOP
    EXIT WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE l.locktype = 'advisory' AND l.objid = {k1} AND l.granted AND l.pid <> pg_backend_pid())
           OR clock_timestamp() - t0 > interval '15 seconds';
    PERFORM pg_sleep(0.05);
  END LOOP;
  seen := EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE l.locktype = 'advisory' AND l.objid = {k1} AND l.granted AND l.pid <> pg_backend_pid());
  t0 := clock_timestamp();
  SET LOCAL lock_timeout = '20s';
  a := pg_temp.j(pg_temp.call_as({who}, {call}, '{role}'));
  RAISE EXCEPTION 'S3B_TS_S2 %', jsonb_build_object('pair', '{name}', 'saw_session1', seen, 'waited_ms', (extract(epoch FROM clock_timestamp() - t0) * 1000)::int,
      'answer_ok', a ->> 'ok' = 'true' OR a ->> 'success' = 'true', 'error', a ->> 'error', 'aged', a ->> 'aged', 'state', a ->> 'state',
      'statuses', pg_temp.ws(a),
      'ids_null', EXISTS (SELECT 1 FROM jsonb_array_elements(a -> 'results') e WHERE e ->> 'status' <> 'rejected' AND e ->> 'cloud_id' IS NULL),
      'm_scope', (SELECT m.scope_reason FROM public.cloud_messages m WHERE m.owner_user_id = v_uid AND m.local_message_id = 'fx4271s3b-race-{lid}'),
      'm_live_links', (SELECT count(*) FROM public.cloud_message_links l JOIN public.cloud_messages m ON m.id = l.cloud_message_id
                        WHERE m.owner_user_id = v_uid AND m.local_message_id = 'fx4271s3b-race-{lid}' AND l.removed_at IS NULL))::text;"""
    txt = (head(f'tsb-{name}-s{which}', f'two-session pair {name} ({ctl}), session {which} '
                + ('(COMMITS)' if commits and which == 1 else '(rolled back)'), commits=commits and which == 1)
           + rd(A.HELPERS) + A.FIXTURE.split('DO $fx$')[0] + FX3B.split('DO $fx3b$')[0] + f"""DO $ts$
DECLARE v_uid uuid := {_UID}; v_inst uuid := {_INST}; v_deal uuid := {_DEAL}; a jsonb; t0 timestamptz; other int; seen boolean;
BEGIN
  IF v_uid IS NULL OR v_inst IS NULL OR current_setting('transaction_isolation') <> 'read committed' THEN
    RAISE EXCEPTION 'S3B_TS_REFUSED fixture owner missing or not READ COMMITTED';
  END IF;
{body_}
END
$ts$;
""")
    if commits and which == 1:
        txt += "SELECT 'S3B_TS_C1 ' || current_setting('fx.c1') AS result;\n"
    return txt


def pair3b(name, s1_raw, s2_raw):
    c1, c2, expect, ctl, commits, pre, lid = TSB_PAIRS[name]
    if commits:
        last = A.success_last_line(s1_raw)
        if last is None or not last.startswith('S3B_TS_C1 {'):
            st, text = A.message_of(s1_raw)
            return False, (f'NO RESULT pair {name}: session 1 did not commit ({st} {str(text)[:160]})' if st else f'NOT OK pair {name}: session 1 answer unreadable')
        try:
            a = json.loads(last[len('S3B_TS_C1 '):])
        except ValueError:
            return False, f'NOT OK pair {name}: session 1 answer is not complete JSON'
        rest = [(s2_raw, 'S3B_TS_S2 ')]
    else:
        rest = [(s1_raw, 'S3B_TS_S1 '), (s2_raw, 'S3B_TS_S2 ')]
    out = []
    for raw, mk in rest:
        st, text = A.message_of(raw)
        if st is None:
            return False, f'NOT OK pair {name}: {mk.strip()} {text}'
        if st != 'P0001' or not text.startswith(mk + '{'):
            return False, f'NO RESULT pair {name}: {mk.strip()} answered {st} {text[:160]}'
        try:
            out.append(json.loads(text[len(mk):]))
        except ValueError:
            return False, f'NO RESULT pair {name}: {mk.strip()} answer is not complete JSON'
    if commits:
        b = out[0]
    else:
        a, b = out
    if a.get('pair') != name or b.get('pair') != name:
        return False, f'NOT OK pair {name}: answers of another pair'
    if not a.get('answer_ok'):
        return False, f'NOT OK pair {name}: session 1 call refused ({a})'
    if not b.get('saw_session1'):
        return False, f'NO RESULT pair {name}: session 2 never saw session 1 ({b})'
    w = b.get('waited_ms')
    if not isinstance(w, int) or not b.get('answer_ok') or b.get('ids_null'):
        return False, f'NOT OK pair {name}: session 2 failed or answered without a stored row ({b})'
    if expect == 'wait' and not (a.get('seen_blocked') and w >= 900):
        return False, f'NOT OK pair {name}: session 2 did not wait on session 1 ({a}, {b})'
    if expect == 'skip_aged0' and (a.get('seen_blocked') or w >= 500 or str(b.get('aged')) != '0'):
        return False, f'NOT OK pair {name}: session 2 waited or erased a row session 1 held ({a}, {b})'
    if expect == 'skip_state' and (a.get('seen_blocked') or w >= 500 or b.get('state') != 'skipped'):
        return False, f'NOT OK pair {name}: the erase did not skip the held settings row ({a}, {b})'
    if name == 'erase-then-resend' and not (str(a.get('aged')) not in ('0', 'None') and b.get('statuses') == ['applied'] and b.get('m_scope') == 'all'):
        return False, f'NOT OK pair {name}: the copy was not erased then written again ({a}, {b})'
    if name == 'arm-then-deal' and not (str(a.get('aged')) not in ('0', 'None') and b.get('statuses') == ['applied'] and b.get('m_live_links') == 1):
        return False, f'NOT OK pair {name}: the message is not present with a live link ({a}, {b})'
    return True, f'OK pair {name}: waited {w} ms'


# ------------------------------------------------------------------------------------------------ C-CAP-ERASE
# The fixture the hand-over requests (one size): one owner, CAP_ROWS level-'all' copies with no deal link, bodies of
# CAP_BODY characters, CAP_AGED of them past the window. Built by one committing call (DIRECT inserts as postgres) in the
# committing sitting, after both applies; removed by one committing call. Each has a dry-run twin (same text, ends in RAISE).
CAP_EMAIL = 'fx4271s3b-cap@example.test'
CAP_ROWS, CAP_AGED, CAP_BODY, CAP_KEPT_EMPTY = 12000, 11000, 400, 20000
CAP_SETUP_BODY = f"""DO $cap$
DECLARE u uuid := gen_random_uuid(); i uuid := gen_random_uuid(); t0 timestamptz := clock_timestamp();
BEGIN
  IF pg_catalog.to_regprocedure('public.cloud_scope_erase(uuid,uuid,boolean,integer)') IS NULL OR EXISTS (SELECT 1 FROM auth.users WHERE email = '{CAP_EMAIL}') THEN
    RAISE EXCEPTION 'S3B_CAP_REFUSED 20261209110000 not applied, or the fixture owner exists';
  END IF;
  SET LOCAL session_replication_role = replica;   -- DIRECT: one user, no organization (the erase reads only settings and messages)
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  VALUES (u, '{CAP_EMAIL}', 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000', '{{"provider":"email"}}', '{{}}', now(), now());
  SET LOCAL session_replication_role = origin;
  INSERT INTO public.cloud_autosave_settings (user_id, enabled, notice_version, accepted_at, enabled_at)
  VALUES (u, true, public._cloud_autosave_current_notice_version(), now(), now());
  PERFORM set_config('keepr.scope_setter', 'on', true);
  UPDATE public.cloud_autosave_settings SET message_scope = 'all', scope_text_days = 30, scope_email_days = 30, scope_raised_at = now() - interval '2 hours' WHERE user_id = u;
  PERFORM set_config('keepr.scope_setter', 'off', true);
  INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, channel, subject, body_text, sent_at,
                                     scope_reason, scope_content_hash, scope_version, scope_written_at, version)
  SELECT u, i, 'email', 'fx4271s3b-cap-' || lpad(g::text, 6, '0'), 'email', 'S3B cap', left(repeat(md5(g::text), {CAP_BODY // 32 + 1}), {CAP_BODY}),
         CASE WHEN g <= {CAP_AGED} THEN now() - interval '60 days' ELSE now() - interval '1 day' END, 'all', md5(g::text) || md5(g::text), 1, now() - interval '1 hour', 1
    FROM generate_series(1, {CAP_ROWS}) g;
  -- kept copies with no body (inside the window): the owners scan and the 'more' probe read them
  INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, channel, subject, sent_at,
                                     scope_reason, scope_content_hash, scope_version, scope_written_at, version)
  SELECT u, i, 'email', 'fx4271s3b-cap-k' || lpad(g::text, 6, '0'), 'email', NULL, now() - interval '1 day', 'all', md5(g::text) || md5(g::text), 1, now() - interval '1 hour', 1
    FROM generate_series(1, {CAP_KEPT_EMPTY}) g;
  RAISE NOTICE 'S3B_CAP_SETUP rows % ms %', {CAP_ROWS}, (extract(epoch FROM clock_timestamp() - t0) * 1000)::int;
END
$cap$;
"""
CAP_STATE = f"""SELECT 'S3B_CAP_STATE ' || jsonb_build_object(
  'owner', EXISTS (SELECT 1 FROM auth.users WHERE email = '{CAP_EMAIL}'),
  'rows', (SELECT count(*) FROM public.cloud_messages m JOIN auth.users u ON u.id = m.owner_user_id WHERE u.email = '{CAP_EMAIL}'),
  'stored_bytes', (SELECT coalesce(sum(pg_column_size(m.body_text)), 0) FROM public.cloud_messages m JOIN auth.users u ON u.id = m.owner_user_id WHERE u.email = '{CAP_EMAIL}'))::text AS result;
"""
CAP_TEARDOWN_BODY = f"""DELETE FROM public.cloud_messages m USING auth.users u WHERE u.id = m.owner_user_id AND u.email = '{CAP_EMAIL}';
DELETE FROM auth.users WHERE email = '{CAP_EMAIL}';
"""
_dry = lambda t: t + "DO $dry$ BEGIN RAISE EXCEPTION 'S3B_CAP_DRY rolled back'; END $dry$;\n"
CAP_FILES = {
    'cap-erase/cap-setup.sql': head('cap-setup', f'C-CAP-ERASE fixture: COMMITS one owner and {CAP_ROWS} copies (needs both migrations committed)', commits=True)
                               + CAP_SETUP_BODY + CAP_STATE,
    'cap-erase/cap-dry-setup.sql': head('cap-dry-setup', 'the setup text, then RAISE: a rehearsal on the live state') + _dry(CAP_SETUP_BODY + CAP_STATE.replace('SELECT ', 'SELECT NULL; SELECT ', 1)),
    'cap-erase/cap-teardown.sql': head('cap-teardown', 'C-CAP-ERASE fixture removal: COMMITS', commits=True) + CAP_TEARDOWN_BODY + CAP_STATE,
    'cap-erase/cap-dry-teardown.sql': head('cap-dry-teardown', 'the teardown text, then RAISE') + _dry(CAP_TEARDOWN_BODY),
    'cap-erase/cap-measure.sql': head('cap-measure', 'rolled back: one owners call, cloud_scope_erase at limit 5000, 5000, 1000, then one finding nothing (the more probe), one scope tombstone of 1000 ids, each timed')
                                 + rd(A.HELPERS) + A.FIXTURE.split('DO $fx$')[0] + FX3B.split('DO $fx3b$')[0] + f"""DO $m$
DECLARE u uuid := (SELECT x.id FROM auth.users x WHERE x.email = '{CAP_EMAIL}'); run uuid; i uuid; t0 timestamptz; r jsonb; out jsonb := '{{}}'::jsonb;
        ids uuid[]; wal0 pg_lsn; ook boolean;
BEGIN
  IF u IS NULL THEN RAISE EXCEPTION 'S3B_CAP_REFUSED fixture absent'; END IF;
  INSERT INTO public.cloud_blob_erase_runs (mode, outcome, started_at, ended_at) VALUES ('live', 'ok', now() - interval '2 minutes', now() - interval '1 minute')
  RETURNING id INTO run;
  PERFORM pg_temp.put('A', u);
  PERFORM pg_temp.put('CAPRUN', run);
  t0 := clock_timestamp();
  ook := pg_temp.own_is(pg_temp.own('CAPRUN', false), 'ok', NULL);   -- the owners answer reduced to booleans (it lists every owner)
  out := out || jsonb_build_object('owners', jsonb_build_object('ms', (extract(epoch FROM clock_timestamp() - t0) * 1000)::int,
           'ok', CASE WHEN ook THEN 'true' END, 'listed', pg_temp.own_is(pg_temp.own('CAPRUN', false), 'has', 'A'),
           'err', CASE WHEN ook IS NOT TRUE THEN 'owners call failed' END));
  FOR n IN 1..4 LOOP
    wal0 := pg_current_wal_insert_lsn(); t0 := clock_timestamp();
    r := pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.cloud_scope_erase(%L::uuid, %L::uuid, false, %s)', run, u, CASE WHEN n < 3 THEN 5000 ELSE 1000 END), 'service_role'));
    out := out || jsonb_build_object('erase' || n, jsonb_build_object('ms', (extract(epoch FROM clock_timestamp() - t0) * 1000)::int,
             'wal', pg_wal_lsn_diff(pg_current_wal_insert_lsn(), wal0), 'state', r ->> 'state', 'aged', r ->> 'aged', 'more', r ->> 'more', 'err', CASE WHEN r ->> 'ok' IS NULL THEN left(r::text, 60) END));
  END LOOP;   -- the fourth call finds nothing to erase: the worst case of the 'more' probe over the kept copies
  SELECT m.source_install_id INTO i FROM public.cloud_messages m WHERE m.owner_user_id = u LIMIT 1;
  SELECT array_agg(m.id) INTO ids FROM (SELECT m.id FROM public.cloud_messages m WHERE m.owner_user_id = u AND m.scope_reason = 'all' ORDER BY m.id LIMIT 1000) m;
  wal0 := pg_current_wal_insert_lsn(); t0 := clock_timestamp();
  r := pg_temp.j(pg_temp.call_as(u, format('SELECT to_jsonb(public.cloud_tombstone(%L::uuid, %L::uuid, %L, %L::uuid[]))', u, i, 'scope_message', ids), 'authenticated'));
  out := out || jsonb_build_object('tomb1000', jsonb_build_object('ms', (extract(epoch FROM clock_timestamp() - t0) * 1000)::int,
           'wal', pg_wal_lsn_diff(pg_current_wal_insert_lsn(), wal0), 'ok', r ->> 'ok', 'n', jsonb_array_length(r -> 'results'), 'err', CASE WHEN r ->> 'ok' IS NULL THEN left(r::text, 60) END));
  RAISE EXCEPTION 'S3B_CAP_MEASURE %', out::text;
END
$m$;
""",
}


# ------------------------------------------------------------------------------------------------ reporter
def controls_payload(raw):
    st, text = A.message_of(raw)
    if st is None:
        return None, text
    if st != 'P0001' or not text.startswith('S3B_CONTROLS {'):
        return None, f'{st} {text[:200]}'
    try:
        return json.loads(text[len('S3B_CONTROLS '):]), None
    except ValueError:
        return None, 'answer is not complete JSON'


def red(units):
    return sorted(k for k, v in units.items() if v != 'PASS')


def report(raw, stage, fix_raw=None):
    """-> (ok, line)"""
    if stage.startswith('controls-'):
        mode = stage[len('controls-'):]
        p, why = controls_payload(raw)
        if p is None:
            return False, f'NOT OK {stage}: {why}'
        if p.get('mode') != mode or p.get('build') != BUILD:
            return False, f'NOT OK {stage}: an answer of another stage or generation ({p.get("mode")}, {p.get("build")})'
        units = p.get('units') or {}
        if sorted(units) != sorted(UNIT_NAMES):
            return False, f'NOT OK {stage}: units missing {sorted(set(UNIT_NAMES) - set(units))}'
        if mode == 'fix':
            r = red(units)
            return (not r), (f'OK {stage}: {len(units)} units PASS' if not r else f'NOT OK {stage}: red {r}')
        if fix_raw is None:
            return False, f'NOT OK {stage}: a mutant is read only against a passing controls-fix answer'
        fp, why = controls_payload(fix_raw)
        if fp is None or fp.get('mode') != 'fix' or fp.get('build') != BUILD:
            return False, f'NOT OK {stage}: the controls-fix answer given is not readable as this generation ({why})'
        if red(fp.get('units') or {}):
            return False, f'NOT OK {stage}: the controls-fix answer given does not pass (red {red(fp["units"])})'
        catching = red(units)
        want = MUTANTS[mode][3]
        if not catching:
            return False, f'NOT OK {stage}: NOT PROVEN caught (no unit red)'
        if not set(want) <= set(catching):
            return False, f'NOT OK {stage}: predicted {want}, red {catching}'
        return True, f'OK {stage}: mutant caught by {catching}'
    if stage in ('tsb-setup', 'tsb-teardown', 'cap-setup', 'cap-teardown'):
        last = A.success_last_line(raw)
        if last is None:
            st, text = A.message_of(raw)
            return False, f'NOT OK {stage}: not a committed answer ({st} {str(text)[:200]})'
        if stage == 'tsb-setup':
            ok = last == 'S3B_TS_SETUP done'
            return ok, (f'OK {stage}' if ok else f'NOT OK {stage}: last row {last[:200]}')
        mk = 'S3B_TS_TEARDOWN ' if stage == 'tsb-teardown' else 'S3B_CAP_STATE '
        if not last.startswith(mk + '{'):
            return False, f'NOT OK {stage}: last row {last[:200]}'
        try:
            d = json.loads(last[len(mk):])
        except ValueError:
            return False, f'NOT OK {stage}: last row is not complete JSON'
        if stage == 'tsb-teardown':
            ok = (d.get('users') == 0 and d.get('messages') == 0 and d.get('runs') == 0 and isinstance(d.get('prior_upload'), bool)
                  and isinstance(d.get('prior_all'), bool) and d.get('messages_upload') == d.get('prior_upload') and d.get('messages_all') == d.get('prior_all'))
        elif stage == 'cap-setup':
            ok = d.get('owner') is True and d.get('rows') == CAP_ROWS + CAP_KEPT_EMPTY
        else:
            ok = d.get('owner') is False and d.get('rows') == 0
        return ok, (f'OK {stage}: {d}' if ok else f'NOT OK {stage}: {d}')
    st, text = A.message_of(raw)
    if st is None:
        return False, f'NOT OK {stage}: {text}'
    if stage in ('cap-dry-setup', 'cap-dry-teardown'):
        ok = st == 'P0001' and text.startswith('S3B_CAP_DRY rolled back')
        return ok, (f'OK {stage}' if ok else f'NOT OK {stage}: {st} {text[:200]}')
    if stage == 'cap-measure':
        if st != 'P0001' or not text.startswith('S3B_CAP_MEASURE {'):
            return False, f'NOT OK {stage}: {st} {text[:200]}'
        try:
            d = json.loads(text[len('S3B_CAP_MEASURE '):])
        except ValueError:
            return False, f'NOT OK {stage}: answer is not complete JSON'
        need = ['owners', 'erase1', 'erase2', 'erase3', 'erase4', 'tomb1000']
        if sorted(d) != sorted(need) or any(d[k].get('err') is not None or not isinstance(d[k].get('ms'), int) for k in need):
            return False, f'NOT OK {stage}: a call failed or a timing is missing: {d}'
        ok = (d['owners'].get('ok') == 'true' and d['owners'].get('listed') is True
              and [d[f'erase{i}'].get('aged') for i in (1, 2, 3, 4)] == ['5000', '5000', '1000', '0']
              and all(d[f'erase{i}'].get('state') == 'erased' for i in (1, 2, 3, 4))
              and d['erase3'].get('more') == 'false' and d['erase4'].get('more') == 'false'
              and d['tomb1000'].get('ok') == 'true' and d['tomb1000'].get('n') == 1000)
        over = [k for k in need if d[k]['ms'] > 3000]
        return ok, ((f'OK {stage}: ' + ', '.join(f"{k} {d[k]['ms']} ms" for k in need) + (f'; OVER BUDGET (a result, not a stop): {over}' if over else ''))
                    if ok else f'NOT OK {stage}: {d}')
    if stage == 'r0':
        if st != 'P0001' or not text.startswith('S3B_R0 {'):
            return False, f'NOT OK r0: {st} {text[:200]}'
        try:
            d = json.loads(text[len('S3B_R0 '):])
        except ValueError:
            return False, 'NOT OK r0: answer is not complete JSON'
        ok = sorted(d) == ['bodies', 'columns', 'fixture_users', 'ledger', 'switches'] and isinstance(d['switches'], dict)
        return ok, (f'OK r0: {text[7:300]}' if ok else f'NOT OK r0: keys {sorted(d)}')
    if stage.startswith('c6-'):
        v = stage[3:]
        if v == 'clean':
            ok = st == 'P0001' and text.startswith('S3B_C6 clean applied')
        else:
            ok = st == 'P0001' and C6_EXPECT[v] in text and not text.startswith('S3B_C6')
        return ok, (f'OK {stage}' if ok else f'NOT OK {stage}: {st} {text[:240]}')
    if stage in ('rollback', 'rollback-order'):
        if st != 'P0001' or not text.startswith('S3B_ROLLBACK {'):
            return False, f'NOT OK {stage}: {st} {text[:240]}'
        r = json.loads(text[len('S3B_ROLLBACK '):])
        want_v3a = stage == 'rollback'
        ok = (r.get('tomb') == OLD_MD5[TOMB_SIG] and r.get('list') == OLD_MD5[LIST_SIG] and r.get('writer') is False
              and r.get('v3a') is want_v3a and (r.get('ledger') or []) == (['20261209100000'] if want_v3a else []))
        return ok, (f'OK {stage}' if ok else f'NOT OK {stage}: {r}')
    if stage == 'dry-partb':
        if st != 'P0001' or not text.startswith('S3B_DRY {'):
            return False, f'NOT OK {stage}: {st} {text[:300]}'
        try:
            d = json.loads(text[len('S3B_DRY '):])
        except ValueError:
            return False, f'NOT OK {stage}: answer is not complete JSON'
        bad = []
        halves = d.get('halves') or {}
        for p_, (_a, _b, _e, _c, commits, _x, _l) in TSB_PAIRS.items():
            for w in (1, 2):
                r = halves.get(f'{p_}-s{w}')
                if r is None:
                    bad.append(f'{p_}-s{w} missing'); continue
                if commits and w == 1:
                    pre, mk = 'returned ', ''
                else:
                    pre, mk = 'P0001 ', f'S3B_TS_S{w} '
                if not r.startswith(pre + mk + '{'):
                    bad.append(f'{p_}-s{w}: {r[:160]}'); continue
                try:
                    j = json.loads(r[len(pre + mk):])
                except ValueError:
                    bad.append(f'{p_}-s{w}: not complete JSON'); continue
                if not j.get('answer_ok') or j.get('ids_null') or j.get('pair') != p_:
                    bad.append(f'{p_}-s{w}: {j}')
        td = d.get('teardown') or ''
        try:
            t = json.loads(td[len('S3B_TS_TEARDOWN '):]) if td.startswith('S3B_TS_TEARDOWN {') else None
        except ValueError:
            t = None
        if not t or not (t.get('users') == 0 and t.get('messages') == 0 and t.get('runs') == 0 and isinstance(t.get('prior_upload'), bool)
                         and t.get('messages_upload') == t.get('prior_upload') and t.get('messages_all') == t.get('prior_all')):
            bad.append(f'teardown: {td[:200]}')
        return (not bad), (f'OK {stage}: 22 halves answered, teardown clean' if not bad else f'NOT OK {stage}: {bad[:4]}')
    if stage == 'pc-clean':
        ok = st == 'P0001' and text.startswith('S3B_PC pc-clean passed')
        return ok, (f'OK {stage}' if ok else f'NOT OK {stage}: {st} {text[:300]}')
    if stage in PC_EXPECT:
        # the index entry must be the ONLY must-hold failure (entries are joined by ' | ' before ' || REPORT ONLY')
        must = text.split('FAILED: ', 1)[1].split(' || REPORT ONLY', 1)[0] if 'FAILED: ' in text else ''
        ok = st == '22P02' and PC_EXPECT[stage] in text and ' | ' not in must and must.startswith('index cloud_messages_scope_owner_idx: want')
        return ok, (f'OK {stage}' if ok else f'NOT OK {stage}: {st} {text[:300]}')
    if stage in RB_EXPECT:
        ok = st == 'P0001' and 'REFUSED, nothing changed' in text and RB_EXPECT[stage] in text
        return ok, (f'OK {stage}' if ok else f'NOT OK {stage}: {st} {text[:240]}')
    return False, f'NOT OK {stage}: unknown stage'


# PR-1's REAL saved r0 answer from the dry-run database (window-nas-partb p24, 20261209100000 rolled back, first line
# byte for byte; it holds no id and no address): the switch row as that database answers it before 20261209100000
REAL_P24_R0 = '{"message": "Failed to run sql query: ERROR:  P0001: S3A_R0 {\\"bodies\\": {\\"cloud_off_purge\\": null, \\"_cloud_scope_ready\\": null, \\"_cloud_erase_job_live\\": null, \\"set_my_cloud_autosave\\": \\"4af58ae42a0b2bb90deec5793599f704\\", \\"_cloud_message_scope_gate\\": \\"168a10b46aa5a23fcd7e27d4d81b430a\\", \\"cloud_account_notice_done\\": null, \\"_cloud_off_inline_max_rows\\": null, \\"cloud_account_notice_claim\\": null, \\"set_my_cloud_message_scope\\": null, \\"_cloud_off_inline_max_bytes\\": null, \\"_cloud_scope_notice_current\\": null, \\"get_my_cloud_autosave_state\\": \\"b6218470f03cbd8e63cd26d82106e8f9\\"}, \\"ledger\\": [\\"20261203100000\\", \\"20261203110000\\", \\"20261207100000\\"], \\"tables\\": [\\"cloud_messages\\"], \\"switches\\": {\\"id\\": true, \\"one_computer\\": false, \\"messages_upload\\": false}, \\"live_runs_2h\\": 0, \\"fixture_users\\": 0}\\nCONTEXT:  PL/pgSQL function inline_code_block line 14 at RAISE\\n"}'


# PR-2 part B attempt 3's REAL answers (window-nas-pr2b d02, d08, d09-d19, d20; 2026-12-10 04:16-04:19 UTC; first line of
# each answer byte for byte; no id, no address): the dry pass, the race setup and teardown, both sessions of every pair
REAL_PARTB = {'dry-partb': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_DRY {\\"halves\\": {\\"off-vs-scope-s1\\": \\"P0001 S3B_TS_S1 {\\\\\\"aged\\\\\\": null, \\\\\\"pair\\\\\\": \\\\\\"off-vs-scope\\\\\\", \\\\\\"state\\\\\\": null, \\\\\\"held_ms\\\\\\": 1, \\\\\\"answer_ok\\\\\\": true, \\\\\\"seen_blocked\\\\\\": false}\\", \\"off-vs-scope-s2\\": \\"P0001 S3B_TS_S2 {\\\\\\"aged\\\\\\": null, \\\\\\"pair\\\\\\": \\\\\\"off-vs-scope\\\\\\", \\\\\\"error\\\\\\": null, \\\\\\"state\\\\\\": null, \\\\\\"m_scope\\\\\\": \\\\\\"all\\\\\\", \\\\\\"ids_null\\\\\\": false, \\\\\\"statuses\\\\\\": [\\\\\\"applied\\\\\\"], \\\\\\"answer_ok\\\\\\": true, \\\\\\"waited_ms\\\\\\": 4, \\\\\\"m_live_links\\\\\\": 1, \\\\\\"saw_session1\\\\\\": false}\\", \\"scope-vs-off-s1\\": \\"P0001 S3B_TS_S1 {\\\\\\"aged\\\\\\": null, \\\\\\"pair\\\\\\": \\\\\\"scope-vs-off\\\\\\", \\\\\\"state\\\\\\": null, \\\\\\"held_ms\\\\\\": 1, \\\\\\"answer_ok\\\\\\": true, \\\\\\"seen_blocked\\\\\\": false}\\", \\"scope-vs-off-s2\\": \\"P0001 S3B_TS_S2 {\\\\\\"aged\\\\\\": null, \\\\\\"pair\\\\\\": \\\\\\"scope-vs-off\\\\\\", \\\\\\"error\\\\\\": null, \\\\\\"state\\\\\\": null, \\\\\\"m_scope\\\\\\": null, \\\\\\"ids_null\\\\\\": false, \\\\\\"statuses\\\\\\": [], \\\\\\"answer_ok\\\\\\": true, \\\\\\"waited_ms\\\\\\": 105, \\\\\\"m_live_links\\\\\\": 0, \\\\\\"saw_session1\\\\\\": false}\\", \\"arm-then-deal-s1\\": \\"returned {\\\\\\"aged\\\\\\": \\\\\\"1\\\\\\", \\\\\\"pair\\\\\\": \\\\\\"arm-then-deal\\\\\\", \\\\\\"held_ms\\\\\\": 1, \\\\\\"answer_ok\\\\\\": true, \\\\\\"seen_blocked\\\\\\": false}\\", \\"arm-then-deal-s2\\": \\"P0001 S3B_TS_S2 {\\\\\\"aged\\\\\\": null, \\\\\\"pair\\\\\\": \\\\\\"arm-then-deal\\\\\\", \\\\\\"error\\\\\\": null, \\\\\\"state\\\\\\": null, \\\\\\"m_scope\\\\\\": \\\\\\"none\\\\\\", \\\\\\"ids_null\\\\\\": false, \\\\\\"statuses\\\\\\": [\\\\\\"applied\\\\\\"], \\\\\\"answer_ok\\\\\\": true, \\\\\\"waited_ms\\\\\\": 5, \\\\\\"m_live_links\\\\\\": 1, \\\\\\"saw_session1\\\\\\": false}\\", \\"deal-vs-scope-s1\\": \\"P0001 S3B_TS_S1 {\\\\\\"aged\\\\\\": null, \\\\\\"pair\\\\\\": \\\\\\"deal-vs-scope\\\\\\", \\\\\\"state\\\\\\": null, \\\\\\"held_ms\\\\\\": 0, \\\\\\"answer_ok\\\\\\": true, \\\\\\"seen_blocked\\\\\\": false}\\", \\"deal-vs-scope-s2\\": \\"P0001 S3B_TS_S2 {\\\\\\"aged\\\\\\": null, \\\\\\"pair\\\\\\": \\\\\\"deal-vs-scope\\\\\\", \\\\\\"error\\\\\\": null, \\\\\\"state\\\\\\": null, \\\\\\"m_scope\\\\\\": \\\\\\"all\\\\\\", \\\\\\"ids_null\\\\\\": false, \\\\\\"statuses\\\\\\": [\\\\\\"applied\\\\\\"], \\\\\\"answer_ok\\\\\\": true, \\\\\\"waited_ms\\\\\\": 2, \\\\\\"m_live_links\\\\\\": 1, \\\\\\"saw_session1\\\\\\": false}\\", \\"scope-vs-deal-s1\\": \\"P0001 S3B_TS_S1 {\\\\\\"aged\\\\\\": null, \\\\\\"pair\\\\\\": \\\\\\"scope-vs-deal\\\\\\", \\\\\\"state\\\\\\": null, \\\\\\"held_ms\\\\\\": 1, \\\\\\"answer_ok\\\\\\": true, \\\\\\"seen_blocked\\\\\\": false}\\", \\"scope-vs-deal-s2\\": \\"P0001 S3B_TS_S2 {\\\\\\"aged\\\\\\": null, \\\\\\"pair\\\\\\": \\\\\\"scope-vs-deal\\\\\\", \\\\\\"error\\\\\\": null, \\\\\\"state\\\\\\": null, \\\\\\"m_scope\\\\\\": \\\\\\"none\\\\\\", \\\\\\"ids_null\\\\\\": false, \\\\\\"statuses\\\\\\": [\\\\\\"applied\\\\\\"], \\\\\\"answer_ok\\\\\\": true, \\\\\\"waited_ms\\\\\\": 3, \\\\\\"m_live_links\\\\\\": 1, \\\\\\"saw_session1\\\\\\": false}\\", \\"lower-vs-scope-s1\\": \\"P0001 S3B_TS_S1 {\\\\\\"aged\\\\\\": null, \\\\\\"pair\\\\\\": \\\\\\"lower-vs-scope\\\\\\", \\\\\\"state\\\\\\": null, \\\\\\"held_ms\\\\\\": 1, \\\\\\"answer_ok\\\\\\": true, \\\\\\"seen_blocked\\\\\\": false}\\", \\"lower-vs-scope-s2\\": \\"P0001 S3B_TS_S2 {\\\\\\"aged\\\\\\": null, \\\\\\"pair\\\\\\": \\\\\\"lower-vs-scope\\\\\\", \\\\\\"error\\\\\\": null, \\\\\\"state\\\\\\": null, \\\\\\"m_scope\\\\\\": \\\\\\"all\\\\\\", \\\\\\"ids_null\\\\\\": false, \\\\\\"statuses\\\\\\": [\\\\\\"applied\\\\\\"], \\\\\\"answer_ok\\\\\\": true, \\\\\\"waited_ms\\\\\\": 2, \\\\\\"m_live_links\\\\\\": 1, \\\\\\"saw_session1\\\\\\": false}\\", \\"scope-vs-lower-s1\\": \\"P0001 S3B_TS_S1 {\\\\\\"aged\\\\\\": null, \\\\\\"pair\\\\\\": \\\\\\"scope-vs-lower\\\\\\", \\\\\\"state\\\\\\": null, \\\\\\"held_ms\\\\\\": 1, \\\\\\"answer_ok\\\\\\": true, \\\\\\"seen_blocked\\\\\\": false}\\", \\"scope-vs-lower-s2\\": \\"P0001 S3B_TS_S2 {\\\\\\"aged\\\\\\": null, \\\\\\"pair\\\\\\": \\\\\\"scope-vs-lower\\\\\\", \\\\\\"error\\\\\\": null, \\\\\\"state\\\\\\": null, \\\\\\"m_scope\\\\\\": \\\\\\"none\\\\\\", \\\\\\"ids_null\\\\\\": false, \\\\\\"statuses\\\\\\": [], \\\\\\"answer_ok\\\\\\": true, \\\\\\"waited_ms\\\\\\": 2, \\\\\\"m_live_links\\\\\\": 1, \\\\\\"saw_session1\\\\\\": false}\\", \\"erase-vs-resend-s1\\": \\"P0001 S3B_TS_S1 {\\\\\\"aged\\\\\\": \\\\\\"1\\\\\\", \\\\\\"pair\\\\\\": \\\\\\"erase-vs-resend\\\\\\", \\\\\\"state\\\\\\": \\\\\\"erased\\\\\\", \\\\\\"held_ms\\\\\\": 1, \\\\\\"answer_ok\\\\\\": true, \\\\\\"seen_blocked\\\\\\": false}\\", \\"erase-vs-resend-s2\\": \\"P0001 S3B_TS_S2 {\\\\\\"aged\\\\\\": null, \\\\\\"pair\\\\\\": \\\\\\"erase-vs-resend\\\\\\", \\\\\\"error\\\\\\": null, \\\\\\"state\\\\\\": null, \\\\\\"m_scope\\\\\\": \\\\\\"all\\\\\\", \\\\\\"ids_null\\\\\\": false, \\\\\\"statuses\\\\\\": [\\\\\\"applied\\\\\\"], \\\\\\"answer_ok\\\\\\": true, \\\\\\"waited_ms\\\\\\": 2, \\\\\\"m_live_links\\\\\\": 0, \\\\\\"saw_session1\\\\\\": false}\\", \\"resend-vs-erase-s1\\": \\"P0001 S3B_TS_S1 {\\\\\\"aged\\\\\\": null, \\\\\\"pair\\\\\\": \\\\\\"resend-vs-erase\\\\\\", \\\\\\"state\\\\\\": null, \\\\\\"held_ms\\\\\\": 0, \\\\\\"answer_ok\\\\\\": true, \\\\\\"seen_blocked\\\\\\": false}\\", \\"resend-vs-erase-s2\\": \\"P0001 S3B_TS_S2 {\\\\\\"aged\\\\\\": \\\\\\"1\\\\\\", \\\\\\"pair\\\\\\": \\\\\\"resend-vs-erase\\\\\\", \\\\\\"error\\\\\\": null, \\\\\\"state\\\\\\": \\\\\\"erased\\\\\\", \\\\\\"m_scope\\\\\\": null, \\\\\\"ids_null\\\\\\": false, \\\\\\"statuses\\\\\\": [], \\\\\\"answer_ok\\\\\\": true, \\\\\\"waited_ms\\\\\\": 4, \\\\\\"m_live_links\\\\\\": 0, \\\\\\"saw_session1\\\\\\": false}\\", \\"setter-vs-erase-s1\\": \\"P0001 S3B_TS_S1 {\\\\\\"aged\\\\\\": null, \\\\\\"pair\\\\\\": \\\\\\"setter-vs-erase\\\\\\", \\\\\\"state\\\\\\": null, \\\\\\"held_ms\\\\\\": 0, \\\\\\"answer_ok\\\\\\": true, \\\\\\"seen_blocked\\\\\\": false}\\", \\"setter-vs-erase-s2\\": \\"P0001 S3B_TS_S2 {\\\\\\"aged\\\\\\": \\\\\\"1\\\\\\", \\\\\\"pair\\\\\\": \\\\\\"setter-vs-erase\\\\\\", \\\\\\"error\\\\\\": null, \\\\\\"state\\\\\\": \\\\\\"erased\\\\\\", \\\\\\"m_scope\\\\\\": null, \\\\\\"ids_null\\\\\\": false, \\\\\\"statuses\\\\\\": [], \\\\\\"answer_ok\\\\\\": true, \\\\\\"waited_ms\\\\\\": 2, \\\\\\"m_live_links\\\\\\": 0, \\\\\\"saw_session1\\\\\\": false}\\", \\"erase-then-resend-s1\\": \\"returned {\\\\\\"aged\\\\\\": \\\\\\"1\\\\\\", \\\\\\"pair\\\\\\": \\\\\\"erase-then-resend\\\\\\", \\\\\\"held_ms\\\\\\": 1, \\\\\\"answer_ok\\\\\\": true, \\\\\\"seen_blocked\\\\\\": false}\\", \\"erase-then-resend-s2\\": \\"P0001 S3B_TS_S2 {\\\\\\"aged\\\\\\": null, \\\\\\"pair\\\\\\": \\\\\\"erase-then-resend\\\\\\", \\\\\\"error\\\\\\": null, \\\\\\"state\\\\\\": null, \\\\\\"m_scope\\\\\\": \\\\\\"all\\\\\\", \\\\\\"ids_null\\\\\\": false, \\\\\\"statuses\\\\\\": [\\\\\\"applied\\\\\\"], \\\\\\"answer_ok\\\\\\": true, \\\\\\"waited_ms\\\\\\": 3, \\\\\\"m_live_links\\\\\\": 0, \\\\\\"saw_session1\\\\\\": false}\\"}, \\"teardown\\": \\"S3B_TS_TEARDOWN {\\\\\\"runs\\\\\\": 0, \\\\\\"users\\\\\\": 0, \\\\\\"messages\\\\\\": 0, \\\\\\"prior_all\\\\\\": false, \\\\\\"messages_all\\\\\\": false, \\\\\\"prior_upload\\\\\\": false, \\\\\\"messages_upload\\\\\\": false}\\"}\\nCONTEXT:  PL/pgSQL function inline_code_block line 3 at RAISE\\n"}', 'tsb-setup': '[{"line": "SET"}, {"line": "SET"}, {"line": "DO"}, {"line": "SET"}, {"line": "CREATE TABLE"}, {"line": "CREATE TABLE"}, {"line": "CREATE TABLE"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "DO"}, {"line": "S3B_TS_SETUP done"}]', 'tsb-teardown': '[{"line": "SET"}, {"line": "SET"}, {"line": "DO"}, {"line": "SET"}, {"line": "SELECT 1"}, {"line": "SELECT 1"}, {"line": "UPDATE 1"}, {"line": "DELETE 1"}, {"line": "DELETE 1"}, {"line": "DELETE 1"}, {"line": "DELETE 0"}, {"line": "DELETE 1"}, {"line": "S3B_TS_TEARDOWN {\\"runs\\": 0, \\"users\\": 0, \\"messages\\": 0, \\"prior_all\\": false, \\"messages_all\\": false, \\"prior_upload\\": false, \\"messages_upload\\": false}"}]', 'scope-vs-deal-s1': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S1 {\\"aged\\": null, \\"pair\\": \\"scope-vs-deal\\", \\"state\\": null, \\"held_ms\\": 1053, \\"answer_ok\\": true, \\"seen_blocked\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 16 at RAISE\\n"}', 'scope-vs-deal-s2': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S2 {\\"aged\\": null, \\"pair\\": \\"scope-vs-deal\\", \\"error\\": null, \\"state\\": null, \\"m_scope\\": \\"none\\", \\"ids_null\\": false, \\"statuses\\": [\\"applied\\"], \\"answer_ok\\": true, \\"waited_ms\\": 1033, \\"m_live_links\\": 1, \\"saw_session1\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 17 at RAISE\\n"}', 'deal-vs-scope-s1': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S1 {\\"aged\\": null, \\"pair\\": \\"deal-vs-scope\\", \\"state\\": null, \\"held_ms\\": 1103, \\"answer_ok\\": true, \\"seen_blocked\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 16 at RAISE\\n"}', 'deal-vs-scope-s2': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S2 {\\"aged\\": null, \\"pair\\": \\"deal-vs-scope\\", \\"error\\": null, \\"state\\": null, \\"m_scope\\": \\"all\\", \\"ids_null\\": false, \\"statuses\\": [\\"applied\\"], \\"answer_ok\\": true, \\"waited_ms\\": 1066, \\"m_live_links\\": 1, \\"saw_session1\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 17 at RAISE\\n"}', 'scope-vs-off-s1': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S1 {\\"aged\\": null, \\"pair\\": \\"scope-vs-off\\", \\"state\\": null, \\"held_ms\\": 1053, \\"answer_ok\\": true, \\"seen_blocked\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 16 at RAISE\\n"}', 'scope-vs-off-s2': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S2 {\\"aged\\": null, \\"pair\\": \\"scope-vs-off\\", \\"error\\": null, \\"state\\": null, \\"m_scope\\": null, \\"ids_null\\": false, \\"statuses\\": [], \\"answer_ok\\": true, \\"waited_ms\\": 1030, \\"m_live_links\\": 0, \\"saw_session1\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 17 at RAISE\\n"}', 'off-vs-scope-s1': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S1 {\\"aged\\": null, \\"pair\\": \\"off-vs-scope\\", \\"state\\": null, \\"held_ms\\": 1053, \\"answer_ok\\": true, \\"seen_blocked\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 16 at RAISE\\n"}', 'off-vs-scope-s2': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S2 {\\"aged\\": null, \\"pair\\": \\"off-vs-scope\\", \\"error\\": null, \\"state\\": null, \\"m_scope\\": \\"all\\", \\"ids_null\\": false, \\"statuses\\": [\\"applied\\"], \\"answer_ok\\": true, \\"waited_ms\\": 1024, \\"m_live_links\\": 1, \\"saw_session1\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 17 at RAISE\\n"}', 'scope-vs-lower-s1': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S1 {\\"aged\\": null, \\"pair\\": \\"scope-vs-lower\\", \\"state\\": null, \\"held_ms\\": 1053, \\"answer_ok\\": true, \\"seen_blocked\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 16 at RAISE\\n"}', 'scope-vs-lower-s2': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S2 {\\"aged\\": null, \\"pair\\": \\"scope-vs-lower\\", \\"error\\": null, \\"state\\": null, \\"m_scope\\": \\"none\\", \\"ids_null\\": false, \\"statuses\\": [], \\"answer_ok\\": true, \\"waited_ms\\": 1020, \\"m_live_links\\": 1, \\"saw_session1\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 17 at RAISE\\n"}', 'lower-vs-scope-s1': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S1 {\\"aged\\": null, \\"pair\\": \\"lower-vs-scope\\", \\"state\\": null, \\"held_ms\\": 1053, \\"answer_ok\\": true, \\"seen_blocked\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 16 at RAISE\\n"}', 'lower-vs-scope-s2': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S2 {\\"aged\\": null, \\"pair\\": \\"lower-vs-scope\\", \\"error\\": null, \\"state\\": null, \\"m_scope\\": \\"all\\", \\"ids_null\\": false, \\"statuses\\": [\\"applied\\"], \\"answer_ok\\": true, \\"waited_ms\\": 1030, \\"m_live_links\\": 1, \\"saw_session1\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 17 at RAISE\\n"}', 'erase-vs-resend-s1': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S1 {\\"aged\\": \\"1\\", \\"pair\\": \\"erase-vs-resend\\", \\"state\\": \\"erased\\", \\"held_ms\\": 1053, \\"answer_ok\\": true, \\"seen_blocked\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 16 at RAISE\\n"}', 'erase-vs-resend-s2': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S2 {\\"aged\\": null, \\"pair\\": \\"erase-vs-resend\\", \\"error\\": null, \\"state\\": null, \\"m_scope\\": \\"all\\", \\"ids_null\\": false, \\"statuses\\": [\\"applied\\"], \\"answer_ok\\": true, \\"waited_ms\\": 1058, \\"m_live_links\\": 0, \\"saw_session1\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 17 at RAISE\\n"}', 'resend-vs-erase-s1': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S1 {\\"aged\\": null, \\"pair\\": \\"resend-vs-erase\\", \\"state\\": null, \\"held_ms\\": 3024, \\"answer_ok\\": true, \\"seen_blocked\\": false}\\nCONTEXT:  PL/pgSQL function inline_code_block line 16 at RAISE\\n"}', 'resend-vs-erase-s2': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S2 {\\"aged\\": \\"0\\", \\"pair\\": \\"resend-vs-erase\\", \\"error\\": null, \\"state\\": \\"erased\\", \\"m_scope\\": \\"all\\", \\"ids_null\\": false, \\"statuses\\": [], \\"answer_ok\\": true, \\"waited_ms\\": 9, \\"m_live_links\\": 0, \\"saw_session1\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 17 at RAISE\\n"}', 'setter-vs-erase-s1': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S1 {\\"aged\\": null, \\"pair\\": \\"setter-vs-erase\\", \\"state\\": null, \\"held_ms\\": 3022, \\"answer_ok\\": true, \\"seen_blocked\\": false}\\nCONTEXT:  PL/pgSQL function inline_code_block line 16 at RAISE\\n"}', 'setter-vs-erase-s2': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S2 {\\"aged\\": \\"0\\", \\"pair\\": \\"setter-vs-erase\\", \\"error\\": null, \\"state\\": \\"skipped\\", \\"m_scope\\": \\"all\\", \\"ids_null\\": false, \\"statuses\\": [], \\"answer_ok\\": true, \\"waited_ms\\": 6, \\"m_live_links\\": 0, \\"saw_session1\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 17 at RAISE\\n"}', 'erase-then-resend-s1': '[{"line": "SET"}, {"line": "SET"}, {"line": "DO"}, {"line": "SET"}, {"line": "CREATE TABLE"}, {"line": "CREATE TABLE"}, {"line": "CREATE TABLE"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "DO"}, {"line": "S3B_TS_C1 {\\"aged\\": \\"1\\", \\"pair\\": \\"erase-then-resend\\", \\"held_ms\\": 1053, \\"answer_ok\\": true, \\"seen_blocked\\": true}"}]', 'erase-then-resend-s2': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S2 {\\"aged\\": null, \\"pair\\": \\"erase-then-resend\\", \\"error\\": null, \\"state\\": null, \\"m_scope\\": \\"all\\", \\"ids_null\\": false, \\"statuses\\": [\\"applied\\"], \\"answer_ok\\": true, \\"waited_ms\\": 1037, \\"m_live_links\\": 0, \\"saw_session1\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 17 at RAISE\\n"}', 'arm-then-deal-s1': '[{"line": "SET"}, {"line": "SET"}, {"line": "DO"}, {"line": "SET"}, {"line": "CREATE TABLE"}, {"line": "CREATE TABLE"}, {"line": "CREATE TABLE"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "DO"}, {"line": "S3B_TS_C1 {\\"aged\\": \\"1\\", \\"pair\\": \\"arm-then-deal\\", \\"held_ms\\": 1103, \\"answer_ok\\": true, \\"seen_blocked\\": true}"}]', 'arm-then-deal-s2': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_TS_S2 {\\"aged\\": null, \\"pair\\": \\"arm-then-deal\\", \\"error\\": null, \\"state\\": null, \\"m_scope\\": \\"none\\", \\"ids_null\\": false, \\"statuses\\": [\\"applied\\"], \\"answer_ok\\": true, \\"waited_ms\\": 1068, \\"m_live_links\\": 1, \\"saw_session1\\": true}\\nCONTEXT:  PL/pgSQL function inline_code_block line 17 at RAISE\\n"}'}


# The cap sitting's REAL answers (window-nas-pr2b e06-e10, 2026-12-10 05:15-05:16 UTC; first line of each answer byte for
# byte; no id, no address): the C-CAP-ERASE fixture's setup, measure and teardown and their dry-run twins
REAL_CAP = {'cap-dry-setup': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_CAP_DRY rolled back\\nCONTEXT:  PL/pgSQL function inline_code_block line 1 at RAISE\\n"}', 'cap-setup': '[{"line": "SET"}, {"line": "SET"}, {"line": "DO"}, {"line": "SET"}, {"line": "DO"}, {"line": "S3B_CAP_STATE {\\"rows\\": 32000, \\"owner\\": true, \\"stored_bytes\\": 4848000}"}]', 'cap-measure': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_CAP_MEASURE {\\"erase1\\": {\\"ms\\": 241, \\"err\\": null, \\"wal\\": 6458008, \\"aged\\": \\"5000\\", \\"more\\": \\"true\\", \\"state\\": \\"erased\\"}, \\"erase2\\": {\\"ms\\": 356, \\"err\\": null, \\"wal\\": 6498640, \\"aged\\": \\"5000\\", \\"more\\": \\"true\\", \\"state\\": \\"erased\\"}, \\"erase3\\": {\\"ms\\": 231, \\"err\\": null, \\"wal\\": 1309208, \\"aged\\": \\"1000\\", \\"more\\": \\"false\\", \\"state\\": \\"erased\\"}, \\"erase4\\": {\\"ms\\": 181, \\"err\\": null, \\"wal\\": 0, \\"aged\\": \\"0\\", \\"more\\": \\"false\\", \\"state\\": \\"erased\\"}, \\"owners\\": {\\"ms\\": 159, \\"ok\\": \\"true\\", \\"err\\": null, \\"listed\\": true}, \\"tomb1000\\": {\\"n\\": 1000, \\"ms\\": 119, \\"ok\\": \\"true\\", \\"err\\": null, \\"wal\\": 924208}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 27 at RAISE\\n"}', 'cap-teardown': '[{"line": "SET"}, {"line": "SET"}, {"line": "DO"}, {"line": "SET"}, {"line": "DELETE 32000"}, {"line": "DELETE 1"}, {"line": "S3B_CAP_STATE {\\"rows\\": 0, \\"owner\\": false, \\"stored_bytes\\": 0}"}]', 'cap-dry-teardown': '{"message": "Failed to run sql query: ERROR:  P0001: S3B_CAP_DRY rolled back\\nCONTEXT:  PL/pgSQL function inline_code_block line 1 at RAISE\\n"}'}


# ------------------------------------------------------------------------------------------------ outputs
def readme():
    return f"""# BACKLOG-4271 step 3, S3-A part 2: migration {V} (message scope storage)

Generated by `gen3b.py` from `lib/v3b-ddl.sql`, `lib/v3b-functions.sql` and the two statements of 20261203100000 it
replaces. Do not hand-edit. `python3 gen3b.py check` regenerates in memory and fails on any difference.

**Not run on any database yet.** The run list is in the S3-A PR-2 hand-over on the tracker.

Every `harness-s3b-*` stage is one call that ends in RAISE and runs the apply text of 20261209100000 first. The
two-session files need both migrations committed (`tsb-setup` commits a fixture; `tsb-teardown` removes it). The
`cap-erase/` files: setup and teardown COMMIT (with dry-run twins); the measure is rolled back.

Bodies (md5 of the text between the dollar quotes):

{chr(10).join(f'- `{n}`: `{BODY_MD5[n]}`' + (f' (replaces `{OLD_MD5[FN[n][0]]}`)' if FN[n][0] in OLD else '') for n in FN)}

Units: {', '.join(f'`{u}`' for u in UNIT_NAMES)}.

Mutants (the units each must turn red):

{chr(10).join(f'- `{k}` ({MUTANTS[k][0]}): {MUTANTS[k][2]} -> {", ".join(MUTANTS[k][3])}' for k in MUTANTS)}

C6 variants: {', '.join(f'`{v}`' for v in C6_VARIANTS)}. Rollback stages: {', '.join(f'`{k}`' for k in RB_STAGES)}.
Pairs: {', '.join(f'`{k}`' for k in TSB_PAIRS)}.

Which named production final runs last after this migration: `final-s3a2`.

Declaration: the stage files of `backlog-4271-m1` and `backlog-4271-m2` that pin a body this migration replaces
(`git grep -l` of the two old md5s above: 28 and 17 files at the branch point) describe the database before {V}; they
are not sent to a database that holds it. Their bytes are unchanged (the m1 files exempted by result_detail.py keep theirs).
"""


OUTS = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK, f'{REL}/harness-s3b-r0.sql': R0}
for _m in ['fix'] + list(MUTANTS):
    OUTS[f'{REL}/harness-s3b-controls-{_m}.sql'] = controls(_m)
for _v in C6_VARIANTS:
    OUTS[f'{REL}/harness-s3b-c6-{_v}.sql'] = c6(_v)
for _v in PC:
    OUTS[f'{REL}/harness-s3b-{_v}.sql'] = pc_stage(_v)
for _k, (_w, _t) in RB_STAGES.items():
    OUTS[f'{REL}/harness-s3b-{_k}.sql'] = head(_k, _w) + _t
OUTS[f'{REL}/two-session/tsb-setup.sql'] = TSB_SETUP
OUTS[f'{REL}/two-session/tsb-teardown.sql'] = TSB_TEARDOWN
for _p in TSB_PAIRS:
    for _w in (1, 2):
        OUTS[f'{REL}/two-session/tsb-{_p}-s{_w}.sql'] = tsb_session(_p, _w)
for _p, _t in CAP_FILES.items():
    OUTS[f'{REL}/{_p}'] = _t
# ------------------------------------------------------------------------------------------------ part B dry pass
# One rolled-back stage that runs, after both apply texts, the race setup, every session half of the 11 pairs in order and
# the teardown, each taken from the REAL file's bytes with these listed substitutions only:
#   every file: its head (comment lines and guard) and its helper prefix (HELPERS + both fixture helper blocks) are dropped
#     (the stage carries them once: one guard, one helper prefix);
#   a session half: 'DO $ts$' -> a pg_temp function (so its closing RAISE is caught per half), its waits bounded to
#     0 seconds, and a committing half's final SELECT of fx.c1 dropped (the wrapper reads fx.c1);
#   the teardown: its final SELECT of S3B_TS_TEARDOWN is kept as a temp table the stage reads at the end.
# Each half runs in its own subtransaction: a rolled-back half is undone, a committing half's effects stay (as they would).
# It CANNOT show: waits, blocked_on, lock order or any overlap between the two sessions (they run one after the other,
# session 1 undone before session 2 except for the two committing pairs), so session 2's answers are those of a call
# without its partner (erase answers aged 1, not 0 or skipped); nor the committed outcome under real concurrency.
PREFIX = rd(A.HELPERS) + A.FIXTURE.split('DO $fx$')[0] + FX3B.split('DO $fx3b$')[0]


def _body_after_prefix(t):
    once(t, PREFIX, 'helper prefix')
    return t[t.index(PREFIX) + len(PREFIX):]


def _sub(t, a, b, n):
    assert t.count(a) == n, ('dry substitution', a[:50], t.count(a), n)
    return t.replace(a, b)


DRY_HALVES = []
for _i, _p in enumerate(TSB_PAIRS):
    for _w in (1, 2):
        _real = OUTS[f'{REL}/two-session/tsb-{_p}-s{_w}.sql']
        _b = _body_after_prefix(_real)
        _commits = TSB_PAIRS[_p][4] and _w == 1
        _d = _sub(_b, 'DO $ts$\n', f'CREATE FUNCTION pg_temp.dry_{_i}_{_w}() RETURNS void LANGUAGE plpgsql AS $ts$\n', 1)
        for _iv in ("interval '15 seconds'", "interval '3 seconds'"):
            _d = _d.replace(_iv, "interval '0 seconds'")
        assert _d.count("interval '0 seconds'") == 1 and "interval '15 seconds'" not in _d and "interval '3 seconds'" not in _d, (_p, _w)
        if _commits:
            _d = _sub(_d, "SELECT 'S3B_TS_C1 ' || current_setting('fx.c1') AS result;\n", '', 1)
        DRY_HALVES.append((_p, _w, _commits, _real, _d))


def _undo_half(i, w, commits, d, b):
    """the real body back from the dry text by reversing the listed substitutions: proves no other byte differs"""
    u = d.replace(f'CREATE FUNCTION pg_temp.dry_{i}_{w}() RETURNS void LANGUAGE plpgsql AS $ts$\n', 'DO $ts$\n')
    u = u.replace("interval '0 seconds'", "interval '15 seconds'" if "interval '15 seconds'" in b else "interval '3 seconds'")
    if commits:
        u += "SELECT 'S3B_TS_C1 ' || current_setting('fx.c1') AS result;\n"
    return u


for _n, (_p, _w, _c, _real, _d) in enumerate(DRY_HALVES):
    _b = _body_after_prefix(_real)
    assert _undo_half(_n // 2, _w, _c, _d, _b) == _b, ('dry half drifted from the real file', _p, _w)
_TD_HEAD = A.GUARD
DRY_TD_REAL = OUTS[f'{REL}/two-session/tsb-teardown.sql']
_td = DRY_TD_REAL[DRY_TD_REAL.index(A.GUARD.replace('harness-s3a refuses', 'harness-s3b refuses').replace('$guard4271s3a$', '$guard4271s3b$')) +
                  len(A.GUARD.replace('harness-s3a refuses', 'harness-s3b refuses').replace('$guard4271s3a$', '$guard4271s3b$')):]
DRY_TD = _sub(_td, "SELECT 'S3B_TS_TEARDOWN ' ||", "CREATE TEMP TABLE t_drytd ON COMMIT DROP AS SELECT 'S3B_TS_TEARDOWN ' ||", 1)
assert DRY_TD.replace("CREATE TEMP TABLE t_drytd ON COMMIT DROP AS SELECT 'S3B_TS_TEARDOWN ' ||", "SELECT 'S3B_TS_TEARDOWN ' ||") == _td
DRY_SETUP = _body_after_prefix(OUTS[f'{REL}/two-session/tsb-setup.sql'])
DRY = (head('dry-partb', 'part B dry pass (rolled back): both apply texts, the race setup, all 22 session halves in solo mode, the teardown; '
            'every piece is the real file\'s text with the listed substitutions (gen3b.py "part B dry pass")')
       + APPLY_A + '\n' + APPLY + '\n' + PREFIX + 'CREATE TEMP TABLE t_dry (n int, label text, r text) ON COMMIT DROP;\n' + DRY_SETUP
       + ''.join(d + f"""DO $w$
DECLARE r text;
BEGIN
  PERFORM set_config('fx.c1', '', true);
  BEGIN
    PERFORM pg_temp.dry_{n // 2}_{w}();
    r := 'returned ' || coalesce(current_setting('fx.c1', true), '');
  EXCEPTION WHEN OTHERS THEN r := SQLSTATE || ' ' || SQLERRM;
  END;
  INSERT INTO pg_temp.t_dry VALUES ({n}, '{p}-s{w}', r);
END
$w$;
""" for n, (p, w, c, _r, d) in enumerate(DRY_HALVES))
       + DRY_TD
       + """DO $fin$
BEGIN
  RAISE EXCEPTION 'S3B_DRY %', jsonb_build_object('halves', (SELECT jsonb_object_agg(t.label, left(t.r, 700)) FROM pg_temp.t_dry t),
                                                 'teardown', (SELECT x.result FROM pg_temp.t_drytd x))::text;
END
$fin$;
""")
OUTS[f'{REL}/harness-s3b-dry-partb.sql'] = DRY
OUTS[f'{REL}/README-v3b.md'] = readme()
COMMITTING = (['two-session/tsb-setup.sql', 'two-session/tsb-teardown.sql', 'cap-erase/cap-setup.sql', 'cap-erase/cap-teardown.sql']
              + [f'two-session/tsb-{n}-s1.sql' for n in TSB_COMMIT])


def stray_braces(t):
    """braces outside single-quoted literals and -- comments: an unsubstituted template token ({OK}, {E}, {ERR(...)}). In this
    kit braces are legitimate only inside single-quoted literals (JSON objects such as '{"provider":"email"}', array literals
    such as '{}', RAISE/format texts); dollar-quoted bodies are NOT exempt, since the generated plpgsql lives in them."""
    t = re.sub(r'--[^\n]*', '', t)
    t = re.sub(r"'(?:[^']|'')*'", "''", t)
    return [(t.count('\n', 0, m.start()) + 1, t[max(0, m.start() - 20):m.start() + 20]) for m in re.finditer(r'[{}]', t)]


def jsonb_assign_problems(units):
    """in each unit: INTO [STRICT] v / v := <call_as or put> where v is declared jsonb. call_as returns text and put a uuid;
    plpgsql coerces them into jsonb by text I/O, which fails (22P02) on anything that is not JSON (the a12 GATE2_real red)."""
    bad = []
    for u in units:
        name = re.search(r"res \|\| jsonb_build_object\('(\w+)'", u).group(1)
        decl = re.search(r'DECLARE ([^\n]*)', u).group(1)
        js = set(re.findall(r'(\w+) jsonb;', decl))
        for v in re.findall(r'\bINTO\s+(?:STRICT\s+)?(\w+)\s*;', u):
            if v in js:
                bad.append(f'{name}: INTO {v} (jsonb) from a statement that does not return jsonb')
        for v, rhs in re.findall(r'\b(\w+) := (pg_temp\.(?:call_as|call_claim|put)\()', u):
            if v in js:
                bad.append(f'{name}: {v} (jsonb) := {rhs}')
    return bad


def undefined_helpers(t):
    """pg_temp functions a file calls but does not create (the part B attempt-2 failure: tsb-setup called pg_temp.ws)"""
    return sorted(set(re.findall(r'pg_temp\.(\w+)\(', t)) - set(re.findall(r'CREATE (?:OR REPLACE )?FUNCTION pg_temp\.(\w+)\(', t)))


def static_problems(outs):
    bad = list(jsonb_assign_problems(UNITS))
    for p, t in outs.items():
        if p.endswith('.sql') and undefined_helpers(t):
            bad.append(f'{p[len(REL) + 1:] if p.startswith(REL) else p}: pg_temp functions called but not created: {undefined_helpers(t)}')
    for p, t in outs.items():
        if p.endswith('.sql') and stray_braces(t):
            bad.append(f'{p[len(REL) + 1:] if p.startswith(REL) else p}: a brace outside a string literal (unsubstituted template?) at {stray_braces(t)[:2]}')
    mig = outs[MIG]
    for w in ('CONCURRENTLY', 'VACUUM', 'ADD VALUE', 'COMMIT;', 'statement_timeout'):
        if w in mig:
            bad.append(f'migration contains {w}')
    # nothing names a column of this migration before the pre-check's refusal (catalogue only up to it)
    pre = mig[:mig.index('$pre4271s3b$;')]
    for c in ('scope_content_hash', 'scope_version', 'scope_written_at'):
        if re.search(r'\bm\.' + c + r'\b|public\.cloud_messages\s.*' + c, pre):
            bad.append(f'pre-check names {c} as a column')
    rb = outs[f'{REL}/rollback-{V}.sql']
    first_refusal = rb.index("RAISE EXCEPTION 'ROLLBACK")
    if 'scope_reason' in rb[:first_refusal] or 'cloud_messages m' in rb[:first_refusal]:
        bad.append('rollback names a table before it refuses on bodies')
    for p, t in outs.items():
        if not p.endswith('.sql') or p == MIG or p.endswith(f'apply-{V}.sql') or p.endswith(f'rollback-{V}.sql'):
            continue
        rel = p[len(REL) + 1:]
        if 'TEST DATABASE ONLY' not in t or 'DRY-RUN DATABASE ONLY' not in t:
            bad.append(f'{rel}: guard missing')
        commits = rel in COMMITTING
        if commits != ('ONE call that COMMITS' in t):
            bad.append(f'{rel}: commit declaration wrong')
        if not commits and not re.search(r"RAISE EXCEPTION '(S3B_|ROLLBACK|POST-CHECK|BACKLOG-4271)", t) and 'c6-' not in rel and 'rollback' not in rel:
            bad.append(f'{rel}: does not end in RAISE')
        if re.search(r'@(?!example\.test)[a-z0-9-]+\.[a-z]', t):
            bad.append(f'{rel}: an address that is not @example.test')
    for p, t in outs.items():
        if p.endswith('.sql') and re.search(r'\bm\.owner_user_id\b', t) is None and 'cloud_scope_erase(' in t and 'controls' in p:
            pass
    return bad


def selftest(green_ok=False):
    bad = []
    tmpl = A.REAL_S3A['f01-controls-fix'].splitlines()[0]
    msg = json.loads(tmpl)['message']
    pre, rest = msg.split('P0001: ', 1)
    ctx = rest[rest.index('\nCONTEXT:'):] if '\nCONTEXT:' in rest else ''
    env = lambda text, st='P0001': json.dumps({'message': pre + st + ': ' + text + ctx}) + '\n'
    ctl = lambda mode, units: env('S3B_CONTROLS ' + json.dumps({'mode': mode, 'build': BUILD, 'units': units}))
    allpass = {u: 'PASS' for u in UNIT_NAMES}
    cases = []
    fix = ctl('fix', allpass)
    cases.append(('fix all PASS', report(fix, 'controls-fix')[0], True))
    cases.append(('fix one red', report(ctl('fix', {**allpass, 'W1_level_gate': 'FAIL: x'}), 'controls-fix')[0], False))
    cases.append(('fix of another generation', report(env('S3B_CONTROLS ' + json.dumps({'mode': 'fix', 'build': 'x', 'units': allpass})), 'controls-fix')[0], False))
    cases.append(('fix with a unit missing', report(ctl('fix', {u: 'PASS' for u in UNIT_NAMES[1:]}), 'controls-fix')[0], False))
    cases.append(('a success answer (committed)', report('[{"line": "ok|"}]\nkt-sql: HTTP 200\n', 'controls-fix')[0], False))
    for k, (_f, _e, _w, units) in MUTANTS.items():
        caught = {**allpass, **{u: 'FAIL: x' for u in units}}
        cases.append((f'{k} caught', report(ctl(k, caught), f'controls-{k}', fix)[0], True))
        cases.append((f'{k} not caught', report(ctl(k, allpass), f'controls-{k}', fix)[0], False))
        cases.append((f'{k} without a fix answer', report(ctl(k, caught), f'controls-{k}')[0], False))
        cases.append((f'{k} against a red fix', report(ctl(k, caught), f'controls-{k}', ctl('fix', {**allpass, UNIT_NAMES[-1]: 'FAIL'}))[0], False))
        other = [u for u in UNIT_NAMES if u not in units][0]
        cases.append((f'{k} caught by another unit only', report(ctl(k, {**allpass, other: 'FAIL: x'}), f'controls-{k}', fix)[0], False))
    b05 = REAL_B05 + '\nkt-sql: HTTP 400\n'
    cases.append(('pc: the REAL b05 refusal read as pc-clean', report(b05, 'pc-clean')[0], False))
    cases.append(('pc: the REAL b05 refusal read as pc-index-owner-only (the same refusal)', report(b05, 'pc-index-owner-only')[0], True))
    b05l = REAL_B05.replace('partial=true || REPORT ONLY', 'partial=true | ledger row 20261209110000: want true, got false || REPORT ONLY') + '\nkt-sql: HTTP 400\n'
    assert b05l != b05
    cases.append(('pc: the REAL b05 shape plus a ledger entry read as pc-index-owner-only', report(b05l, 'pc-index-owner-only')[0], False))
    cases.append(('pc: the REAL b05 shape plus a ledger entry read as pc-clean', report(b05l, 'pc-clean')[0], False))
    def dry(**over):
        h = {}
        for p_, v in TSB_PAIRS.items():
            for w in (1, 2):
                j = {'pair': p_, 'answer_ok': True, 'ids_null': False}
                h[f'{p_}-s{w}'] = ('returned ' if v[4] and w == 1 else f'P0001 S3B_TS_S{w} ') + json.dumps(j)
        h.update(over)
        return env('S3B_DRY ' + json.dumps({'halves': h, 'teardown': 'S3B_TS_TEARDOWN ' + json.dumps(
            {'users': 0, 'messages': 0, 'runs': 0, 'prior_upload': False, 'prior_all': False, 'messages_upload': False, 'messages_all': False})}))
    cases.append(('dry-partb all halves', report(dry(), 'dry-partb')[0], True))
    cases.append(('dry-partb a half with a missing helper', report(dry(**{'scope-vs-deal-s1': 'P0001 x', 'scope-vs-deal-s2': '42883 function pg_temp.ws(jsonb) does not exist'}), 'dry-partb')[0], False))
    cases.append(('dry-partb a committing half that raised', report(dry(**{'arm-then-deal-s1': 'XX000 boom'}), 'dry-partb')[0], False))
    cases.append(('dry-partb a refused call', report(dry(**{'off-vs-scope-s2': 'P0001 S3B_TS_S2 ' + json.dumps({'pair': 'off-vs-scope', 'answer_ok': False})}), 'dry-partb')[0], False))
    cases.append(('dry-partb an answer without a stored row', report(dry(**{'erase-then-resend-s2': 'P0001 S3B_TS_S2 ' + json.dumps({'pair': 'erase-then-resend', 'answer_ok': True, 'ids_null': True})}), 'dry-partb')[0], False))
    cases.append(('dry-partb committed', report('[{"line": "SET"}]\nkt-sql: HTTP 200\n', 'dry-partb')[0], False))
    for k, v in REAL_PARTB.items():
        st_line = '\nkt-sql: HTTP 200\n' if v.startswith('[') else '\nkt-sql: HTTP 400\n'
        if k in ('dry-partb', 'tsb-setup', 'tsb-teardown'):
            cases.append((f'REAL part B {k}', report(v + st_line, k)[0], True))
    for pn in TSB_PAIRS:
        s1_, s2_ = REAL_PARTB[f'{pn}-s1'], REAL_PARTB[f'{pn}-s2']
        h1 = '\nkt-sql: HTTP 200\n' if s1_.startswith('[') else '\nkt-sql: HTTP 400\n'
        cases.append((f'REAL part B pair {pn}', pair3b(pn, s1_ + h1, s2_ + '\nkt-sql: HTTP 400\n')[0], True))
        other = [q for q in TSB_PAIRS if q != pn][0]
        cases.append((f'REAL part B pair {pn} read as {other}', pair3b(other, s1_ + h1, s2_ + '\nkt-sql: HTTP 400\n')[0], False))
    for k, v in REAL_CAP.items():
        st_line = '\nkt-sql: HTTP 200\n' if v.startswith('[') else '\nkt-sql: HTTP 400\n'
        cases.append((f'REAL cap {k}', report(v + st_line, k)[0], True))
    cases.append(('REAL cap-setup read as cap-teardown', report(REAL_CAP['cap-setup'] + '\nkt-sql: HTTP 200\n', 'cap-teardown')[0], False))
    cases.append(('REAL cap-teardown read as cap-setup', report(REAL_CAP['cap-teardown'] + '\nkt-sql: HTTP 200\n', 'cap-setup')[0], False))
    cases.append(('pc-clean passed', report(env('S3B_PC pc-clean passed'), 'pc-clean')[0], True))
    cases.append(('pc-index-owner-only not refused', report(env('S3B_PC pc-index-owner-only passed'), 'pc-index-owner-only')[0], False))
    real24 = REAL_P24_R0 + '\n'
    cases.append(('r0: the REAL saved answer of the other folder (p24) is not this stage', report(real24, 'r0')[0], False))
    m24 = json.loads(REAL_P24_R0)['message']
    sw24 = json.loads(m24[m24.index('S3A_R0 ') + 7:m24.index('\nCONTEXT:')])['switches']
    der = json.dumps({'message': m24.replace(m24[m24.index('S3A_R0 '):m24.index('\nCONTEXT:')],
                                             'S3B_R0 ' + json.dumps({'bodies': {}, 'ledger': None, 'columns': [], 'fixture_users': 0, 'switches': sw24}))}) + '\n'
    cases.append(('r0: derived from the real p24 envelope with its real switch row (no messages_all column)', report(der, 'r0')[0], True))
    cases.append(('r0: without the switch row', report(der.replace('\\"switches\\"', '\\"switch\\"'), 'r0')[0], False))
    cases.append(('c6 clean', report(env('S3B_C6 clean applied'), 'c6-clean')[0], True))
    for v, w in C6_EXPECT.items():
        cases.append((f'c6 {v} refused', report(env(f'POST-CHECK {V} FAILED: {{"{w}"}}'), f'c6-{v}')[0], True))
        cases.append((f'c6 {v} applied', report(env('S3B_C6 clean applied'), f'c6-{v}')[0], False))
    for k, w in RB_EXPECT.items():
        cases.append((f'{k} refused', report(env(f'ROLLBACK {V} REFUSED, nothing changed: {{"{w}"}}'), k)[0], True))
        cases.append((f'{k} 42P01', report(env('relation "x" does not exist', '42P01'), k)[0], False))
    rb = lambda v3a, ledger: env('S3B_ROLLBACK ' + json.dumps({'tomb': OLD_MD5[TOMB_SIG], 'list': OLD_MD5[LIST_SIG], 'writer': False, 'v3a': v3a, 'ledger': ledger}))
    cases.append(('rollback', report(rb(True, ['20261209100000']), 'rollback')[0], True))
    cases.append(('rollback-order', report(rb(False, None), 'rollback-order')[0], True))
    cases.append(('rollback with the writer left', report(rb(True, ['20261209100000']).replace('false', 'true'), 'rollback')[0], False))
    # committed answers: the dry-run sender's success shape (a JSON array of {"line": ...}, then the HTTP line), shape
    # transcribed from PR-1's real committed answers (window-nas-partb p05, p22); the rows here are derived, not real answers
    okenv = lambda *lines: json.dumps([{'line': 'SET'}, {'line': 'DO'}] + [{'line': x} for x in lines]) + '\nkt-sql: HTTP 200\n'
    td = lambda **k: okenv('DELETE 1', 'S3B_TS_TEARDOWN ' + json.dumps({'users': 0, 'messages': 0, 'runs': 0, 'prior_upload': False, 'prior_all': False,
                                                                        'messages_upload': False, 'messages_all': False, **k}))
    cases += [('tsb-setup done', report(okenv('S3B_TS_SETUP done'), 'tsb-setup')[0], True),
              ('tsb-setup refused', report(env('S3B_TS_REFUSED x'), 'tsb-setup')[0], False),
              ('tsb-setup other last row', report(okenv('S3B_TS_SETUP done', 'SELECT 1'), 'tsb-setup')[0], False),
              ('tsb-teardown clean', report(td(), 'tsb-teardown')[0], True),
              ('tsb-teardown upload left on', report(td(messages_upload=True), 'tsb-teardown')[0], False),
              ('tsb-teardown upload restored to prior true', report(td(prior_upload=True, messages_upload=True), 'tsb-teardown')[0], True),
              ('tsb-teardown a message left', report(td(messages=1), 'tsb-teardown')[0], False),
              ('tsb-teardown prior unknown', report(td(prior_upload=None), 'tsb-teardown')[0], False),
              ('cap-setup', report(okenv('S3B_CAP_STATE ' + json.dumps({'owner': True, 'rows': CAP_ROWS + CAP_KEPT_EMPTY, 'stored_bytes': 1})), 'cap-setup')[0], True),
              ('cap-setup short', report(okenv('S3B_CAP_STATE ' + json.dumps({'owner': True, 'rows': CAP_ROWS, 'stored_bytes': 1})), 'cap-setup')[0], False),
              ('cap-setup refused', report(env('S3B_CAP_REFUSED x'), 'cap-setup')[0], False),
              ('cap-teardown', report(okenv('S3B_CAP_STATE ' + json.dumps({'owner': False, 'rows': 0, 'stored_bytes': 0})), 'cap-teardown')[0], True),
              ('cap-teardown rows left', report(okenv('S3B_CAP_STATE ' + json.dumps({'owner': False, 'rows': 3, 'stored_bytes': 0})), 'cap-teardown')[0], False),
              ('cap-dry-setup', report(env('S3B_CAP_DRY rolled back'), 'cap-dry-setup')[0], True),
              ('cap-dry-setup committed', report(okenv('S3B_CAP_STATE {}'), 'cap-dry-setup')[0], False),
              ('cap-dry-teardown', report(env('S3B_CAP_DRY rolled back'), 'cap-dry-teardown')[0], True)]
    mc = {'owners': {'ms': 40, 'ok': 'true', 'listed': True, 'err': None},
          **{f'erase{i}': {'ms': 300, 'wal': 1, 'state': 'erased', 'aged': a, 'more': m, 'err': None}
             for i, a, m in ((1, '5000', 'true'), (2, '5000', 'true'), (3, '1000', 'false'), (4, '0', 'false'))},
          'tomb1000': {'ms': 200, 'wal': 1, 'ok': 'true', 'n': 1000, 'err': None}}
    cases += [('cap-measure', report(env('S3B_CAP_MEASURE ' + json.dumps(mc)), 'cap-measure')[0], True),
              ('cap-measure over budget is a result', report(env('S3B_CAP_MEASURE ' + json.dumps({**mc, 'erase1': {**mc['erase1'], 'ms': 4000}})), 'cap-measure')[0], True),
              ('cap-measure a call failed', report(env('S3B_CAP_MEASURE ' + json.dumps({**mc, 'erase2': {**mc['erase2'], 'err': 'ERR 57014'}})), 'cap-measure')[0], False),
              ('cap-measure more never false', report(env('S3B_CAP_MEASURE ' + json.dumps({**mc, 'erase3': {**mc['erase3'], 'more': 'true'}})), 'cap-measure')[0], False),
              ('cap-measure owners missing', report(env('S3B_CAP_MEASURE ' + json.dumps({k: v for k, v in mc.items() if k != 'owners'})), 'cap-measure')[0], False),
              ('cap-measure committed', report(okenv('x'), 'cap-measure')[0], False)]
    s1 = lambda n, ok=True, seen=True: env('S3B_TS_S1 ' + json.dumps({'pair': n, 'answer_ok': ok, 'seen_blocked': seen, 'held_ms': 1050}))
    s2 = lambda n, w, aged=None, state=None, st=None, ids_null=False, scope=None, links=0: env('S3B_TS_S2 ' + json.dumps(
        {'pair': n, 'saw_session1': True, 'waited_ms': w, 'answer_ok': True, 'error': None, 'aged': aged, 'state': state,
         'statuses': st if st is not None else [], 'ids_null': ids_null, 'm_scope': scope, 'm_live_links': links}))
    c1 = lambda n, aged='1', seen=True: okenv('S3B_TS_C1 ' + json.dumps({'pair': n, 'answer_ok': True, 'seen_blocked': seen, 'held_ms': 1050, 'aged': aged}))
    good2 = {'erase-then-resend': dict(st=['applied'], scope='all'), 'arm-then-deal': dict(st=['applied'], links=1)}
    for n, (_a, _b, expect, _c, commits, _p, _l) in TSB_PAIRS.items():
        one = c1 if commits else s1
        if expect == 'wait':
            g = good2.get(n, {})
            cases.append((f'pair {n} waited', pair3b(n, one(n), s2(n, 1040, **g))[0], True))
            cases.append((f'pair {n} did not wait', pair3b(n, one(n), s2(n, 20, **g))[0], False))
            cases.append((f'pair {n} answered without a stored row', pair3b(n, one(n), s2(n, 1040, ids_null=True, **{k: v for k, v in g.items()}))[0], False))
        elif expect == 'skip_aged0':
            cases.append((f'pair {n} skipped', pair3b(n, s1(n, seen=False), s2(n, 5, '0'))[0], True))
            cases.append((f'pair {n} waited (no SKIP LOCKED)', pair3b(n, s1(n), s2(n, 3000, '1'))[0], False))
        else:
            cases.append((f'pair {n} skipped the held settings row', pair3b(n, s1(n, seen=False), s2(n, 5, '0', 'skipped'))[0], True))
            cases.append((f'pair {n} erased under the setter', pair3b(n, s1(n, seen=False), s2(n, 5, '1', 'erased'))[0], False))
            cases.append((f'pair {n} waited on the settings row', pair3b(n, s1(n), s2(n, 1500, '0', 'skipped'))[0], False))
        cases.append((f'pair {n} answers of another pair', pair3b(n, one('x'), s2('x', 1040))[0], False))
    cases += [('erase-then-resend not re-created', pair3b('erase-then-resend', c1('erase-then-resend'), s2('erase-then-resend', 1040, st=['applied'], scope=None))[0], False),
              ('arm-then-deal without a live link', pair3b('arm-then-deal', c1('arm-then-deal'), s2('arm-then-deal', 1040, st=['applied'], links=0))[0], False),
              ('a committing session 1 that did not commit', pair3b('arm-then-deal', env('S3B_TS_S1 {}'), s2('arm-then-deal', 1040, st=['applied'], links=1))[0], False)]
    for name, got, want in cases:
        if bool(got) != want and not green_ok:
            bad.append(f'case {name}: got {got}')
    if green_ok:
        bad.append('control: --control-green-ok')
    # static rules must turn red on a mutated text
    muts = [('a statement that cannot run in a transaction', MIG, f'CREATE INDEX IF NOT EXISTS {NEW_IDX}', f'CREATE INDEX CONCURRENTLY IF NOT EXISTS {NEW_IDX}'),
            ('the rollback reads a table before it refuses', f'{REL}/rollback-{V}.sql',
             "  -- bodies first: a database without", "  IF EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.scope_reason = 'all') THEN NULL; END IF;\n  -- bodies first: a database without"),
            ('a stage without its guard', f'{REL}/harness-s3b-controls-fix.sql', 'TEST DATABASE ONLY', 'TEST DB'),
            ('a committing file not declared', f'{REL}/cap-erase/cap-setup.sql', 'ONE call that COMMITS', 'ONE call'),
            ('a helper called but not created (part B attempt 2, c09)', f'{REL}/two-session/tsb-setup.sql',
             'CREATE FUNCTION pg_temp.ws(', 'CREATE FUNCTION pg_temp.ws_gone('),
            ('an unsubstituted template token (the first real run, a11)', f'{REL}/harness-s3b-controls-fix.sql',
             "AND b ->> 'ok' = 'true' AND b ->> 'changed' = 'true'", "AND b {OK} AND b ->> 'changed' = 'true'"),
            ('an unsubstituted token in a migration', MIG, '/*SCOPEW:no_date*/', '/*SCOPEW:no_date*/ {E}')]
    # the mutant shape rule on the a26 edit (the real failure: the line removed with its comma, 'IS NULL' then 'false)')
    _saved = MUTANTS['list_no_stale']
    MUTANTS['list_no_stale'] = ('cloud_list_install_rows', [("            OR m.scope_written_at < (SELECT s.scope_raised_at FROM public.cloud_autosave_settings s WHERE s.user_id = v_uid),\n", '')], '', [])
    if not mutant_shape_problems('list_no_stale'):
        bad.append('static mutation mutant shape (a26 list_no_stale): no rule red')
    MUTANTS['list_no_stale'] = ('cloud_list_install_rows', [('(SELECT s.scope_raised_at FROM', '((SELECT s.scope_raised_at FROM')], '', [])
    if not mutant_shape_problems('list_no_stale'):
        bad.append('static mutation mutant shape (unbalanced parenthesis): no rule red')
    MUTANTS['list_no_stale'] = _saved
    # the jsonb-assignment rule on the a12 unit text (real failure shape: RETURNING pg_temp.put(...) INTO STRICT a, a jsonb)
    a12 = [u.replace("RETURNING id INTO STRICT ru;", "RETURNING pg_temp.put('RU', id) INTO STRICT a;") for u in UNITS]
    if a12 == UNITS or not jsonb_assign_problems(a12):
        bad.append('static mutation jsonb assignment (a12 GATE2_real): no rule red')
    if jsonb_assign_problems(UNITS):
        bad.append(f'jsonb assignment rule red on the units: {jsonb_assign_problems(UNITS)}')
    for name, p, a, b in muts:
        t = dict(OUTS)
        if a not in t[p]:
            bad.append(f'static mutation {name}: anchor absent')
            continue
        t[p] = t[p].replace(a, b, 1)
        if not static_problems(t):
            bad.append(f'static mutation {name}: no rule red')
    if static_problems(OUTS):
        bad.append(f'static rules red on the generated texts: {static_problems(OUTS)}')
    print(f'selftest: OK ({len(cases)} reader cases, {len(muts)} static mutations)' if not bad else f'selftest: {len(bad)} FAILED: {bad[:8]}')
    return 1 if bad else 0


if __name__ == '__main__':
    cmd = sys.argv[1:]
    if cmd[:1] == ['bodies']:
        for n in FN:
            print(n, BODY_MD5[n], ('replaces ' + OLD_MD5[FN[n][0]]) if FN[n][0] in OLD else 'new')
        for k in MUTANTS:
            print('mutant', k, MUT_MD5[k])
        sys.exit(0)
    if cmd[:1] == ['predictions']:
        for k in MUTANTS:
            print(f'controls-{k}: expected red {MUTANTS[k][3]} (and every unit green on controls-fix)')
        sys.exit(0)
    if cmd[:1] == ['check']:
        diff = [p for p, t in OUTS.items() if not os.path.exists(os.path.join(REPO, p)) or rd(p) != t]
        on_disk = set()
        for d in ('', 'two-session', 'cap-erase'):
            dd = os.path.join(HERE, d)
            if os.path.isdir(dd):
                on_disk |= {os.path.join(REL, d, f) if d else os.path.join(REL, f) for f in os.listdir(dd) if f.endswith('.sql')}
        extra = sorted(p for p in on_disk - set(OUTS) if A.V3B_FILE.search(p))
        sp = static_problems(OUTS)
        ok = not diff and not extra and not sp
        print('check: OK' if ok else f'check: differ {diff} extra {extra} static {sp}')
        sys.exit(0 if ok else 1)
    if cmd[:1] == ['report'] and len(cmd) in (3, 4):
        ok, line = report(open(cmd[1], encoding='utf-8').read(), cmd[2], open(cmd[3], encoding='utf-8').read() if len(cmd) == 4 else None)
        print(line)
        sys.exit(0 if ok else 1)
    if cmd[:1] == ['cpair'] and len(cmd) == 4:
        ok, line = pair3b(cmd[1], open(cmd[2], encoding='utf-8').read(), open(cmd[3], encoding='utf-8').read())
        print(line)
        sys.exit(0 if ok else 1)
    if cmd[:1] == ['selftest']:
        sys.exit(selftest(green_ok='--control-green-ok' in cmd[1:]))
    if cmd:
        print(__doc__)
        sys.exit(2)
    for d in ('two-session', 'cap-erase'):
        os.makedirs(os.path.join(HERE, d), exist_ok=True)
    for p, t in OUTS.items():
        with open(os.path.join(REPO, p), 'w', encoding='utf-8') as fh:
            fh.write(t)
    print(f'wrote {len(OUTS)} files')
