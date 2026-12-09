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
RB_PRE = f"""DO $pre4271s3brb$
DECLARE bad text[] := '{{}}'; v text;
BEGIN
{chr(10).join(f"  v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{FN[n][0]}'));{chr(10)}  IF v IS DISTINCT FROM '{BODY_MD5[n]}' THEN bad := bad || ('{n} ' || coalesce(v, 'missing')); END IF;" for n in FN)}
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


OUTS = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK}

if __name__ == '__main__' and sys.argv[1:2] == ['_write_core']:
    for p, t in OUTS.items():
        open(os.path.join(REPO, p), 'w', encoding='utf-8').write(t)
    print('wrote', len(OUTS))
