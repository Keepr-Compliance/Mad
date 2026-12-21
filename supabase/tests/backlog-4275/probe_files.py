#!/usr/bin/env python3
"""BACKLOG-4275 PR-0: rolled-back measurements of the EXISTING message-file code. WRITTEN, NOT SENT.

For the hosted test database with migrations through 20261220190000 applied and kept. Nothing here applies a migration,
changes a function, flips a switch or writes outside its own fixture rows. Each call file is many top-level statements sent
as one call (one implicit transaction): a test-database guard, the fixture (one invented '@example.test' user with Keepr
Cloud, one organization, two deals, messages with 0, 1, 20 and 25 file rows; ids from gen_random_uuid()), and exactly one
main block that ends in an unconditional RAISE EXCEPTION 'FILES-ANSWER <json>', so nothing persists. A runtime error in the
probe's own code is caught and recorded (main_err, or 'err' of one step); a timeout is not caught (no answer).

Send order: f0, then f1, f2, f3. Stop unless `judge <answers> f0` prints "f0: structure OK".
  f0  structure: the database facts (server version, ledger, approval page, switches, erase job, policies, live md5 of
      every function measured), one read of each reader, one plan, a few file rows added, the stage guard, a read as
      postgres, one tombstone call, one dry erase claim, the write counter control. Expected 3 to 8 s.
  f1  readers at scale: the trap at the fixture's own messages; then N, 2N, 4N (messages with 5 files in one deal; files
      on one wide message): the list and get readers (time, buffer hits), the extracted reader query as mcp_reader (plan
      tree), its core as mcp_reader and as postgres. Expected 4 to 14 s.
  f2  removal and erase paths that exist today, on fixture rows, each in a block that is undone: tombstone of a file, of a
      message's only link, of one of two links, a blob shared by two messages, deal delete, Keepr Cloud off; the dry erase
      claim and the extracted live selection at N, 2N, 4N fenced blobs; the dry scrub. Expected 4 to 14 s.
  f3  size: 1,000 file rows with realistic name lengths (column sizes, relation and index growth) and three 200,000-
      character text values in a temporary table (TOAST). Expected 2 to 6 s.

  python3 -I probe_files.py                 write the call files
  python3 -I probe_files.py check           the files equal what this writes; the static rules
  python3 -I probe_files.py judge <answers> [f0|f1|f2|f3 ...]   breakdown, findings, problems; exit 1 on a problem
  python3 -I probe_files.py summary <answers>                   breakdown and findings only
  python3 -I probe_files.py selftest [--control-green-ok]       planted answers and planted texts (the flag inverts one
                                                                 case: the run must then exit 1)
"""
import hashlib
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4275'
MIG = os.path.join(REPO, 'supabase', 'migrations')
LAST = '20261220190000'
sys.path.insert(0, os.path.join(REPO, 'supabase', 'tests', 'backlog-4276'))
import harness_t1 as H1  # noqa: E402  (pg_temp helpers of the 4276 harness)
import probe_vis as V  # noqa: E402  (plan trimming, the stage guard, the exponent fit)
import probe_t2 as P  # noqa: E402  (dollar quoting, answer unwrapping, planted-answer mutation)

md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
CALLS = ['f0', 'f1', 'f2', 'f3']
PATHS = {'f0': f'{REL}/probe-4275-f0-structure.sql', 'f1': f'{REL}/probe-4275-f1-readers.sql',
         'f2': f'{REL}/probe-4275-f2-removal.sql', 'f3': f'{REL}/probe-4275-f3-size.sql'}
EXPECTED_S = {'f0': '3 to 8', 'f1': '4 to 14', 'f2': '4 to 14', 'f3': '2 to 6'}
MARK = 'FILES-ANSWER'
TIMEOUT = '45s'
LIMIT_S = 38          # a stage runs only if the call is predicted to stay under this
PAGE = 50             # the list wrapper's cap (ARG:limit, 20261123140000:445)
MSG_N = 60            # f1: messages with files in D1 at N (more than one page)
MSG_FILES = 5         # files on each of them
WIDE_N = 200          # f1: files on the wide message at N
FENCED_N = 250        # f2: fenced fixture blobs at N (the claim's p_limit is at most 1000)
CLAIM_LIMIT = 1000
SIZE_ROWS = 1000      # f3
TOAST_CHARS = 200000  # f3: three values of this length, in a temporary table only
F0_ADD = (2, 3)       # f0: messages added in the main block, files on each

# ------------------------------------------------------------------------------------------------ the bodies measured
SIGS = {
    '_mcp_r_list_deal_messages': 'uuid,text,boolean,integer,timestamptz,uuid',
    '_mcp_r_get_message': 'uuid,integer',
    'mcp_list_deal_messages': 'text,bytea,text,text,text,text,integer,text',
    'mcp_get_message': 'text,bytea,text,text,integer',
    '_mcp_conn_reads_messages': 'uuid',
    'cloud_upsert_files': 'uuid,uuid,uuid,jsonb',
    'cloud_register_blob': 'uuid,uuid,text,bigint,text',
    'cloud_confirm_blob': 'uuid,uuid,uuid',
    'cloud_tombstone': 'uuid,uuid,text,uuid[]',
    '_cloud_message_orphans': 'uuid,uuid[]',
    '_cloud_fence_unreferenced': 'uuid,uuid[]',
    'cloud_blob_erase_claim': 'boolean,integer,integer',
    'cloud_blob_erase_scrub': 'uuid,uuid,boolean,integer',
    'set_my_cloud_autosave': 'uuid,boolean,integer,uuid',
    'cloud_off_purge': 'uuid,boolean,integer',
    'cloud_delete_deal': 'uuid,uuid',
    'get_my_cloud_autosave_state': '',
}


def last_def(name, last=LAST):
    """(file, line, body) of the last CREATE OR REPLACE FUNCTION public.<name>( in the migrations up to `last`; body is
    the text between the dollar quotes (pg_proc.prosrc)"""
    hit = None
    for f in sorted(os.listdir(MIG)):
        if not f.endswith('.sql') or f[:14] > last:
            continue
        t = open(os.path.join(MIG, f), encoding='utf-8').read()
        for m in re.finditer(r'^CREATE OR REPLACE FUNCTION public\.' + re.escape(name) + r'\(', t, re.M):
            hit = (f, t, m.start())
    assert hit, name
    f, t, s = hit
    m = re.compile(r'\bAS (\$\w*\$)').search(t, s)
    b0 = m.end()
    return f, t.count('\n', 0, s) + 1, t[b0:t.index(m.group(1), b0)]


DEFS = {n: last_def(n) for n in SIGS}
PINS = {n: md5(d[2]) for n, d in DEFS.items()}
assert PINS['_mcp_r_list_deal_messages'] == '2256a4f31b7a4dc604c298158bea93a4'   # the 4271 X3 README's reader md5
assert PINS['cloud_register_blob'] == 'e93b0145e909eb893e4a8be7ab05e160'         # the 4271 M1 fixture pin


def _once(text, old, new=None):
    assert text.count(old) == 1, (old[:60], text.count(old))
    return text if new is None else text.replace(old, new)


def _between(text, start, end, keep_end=True):
    i = _once(text, start) and text.index(start)
    j = text.index(end, i)
    return text[i:j + (len(end) if keep_end else 0)]


def subst(q, pairs):
    for a, b in pairs:
        q = re.sub(a, b, q)
    left = re.findall(r'\b(?:p|v)_[a-z_]+\b', re.sub(r"'(?:[^']|'')*'", "''", q))
    assert not left, left
    return q


# the list reader's statement (RETURN ( ... )), its row CTE and its file subquery; the get reader's file block
LIST_BODY = DEFS['_mcp_r_list_deal_messages'][2]
GET_BODY = DEFS['_mcp_r_get_message'][2]
CLAIM_BODY = DEFS['cloud_blob_erase_claim'][2]
LIST_SUBST = [(r'\bp_deal_id\b', '{{DEAL}}'), (r'\bv_uid\b', '{{UID}}'), (r'\bv_hidden\b', 'false'), (r'\bv_hide\b', '{{HIDE}}'),
              (r'\bv_active\b', '{{ACTIVE}}'), (r'\bp_channel\b', 'NULL::text'), (r'\bp_linked_only\b', 'false'),
              (r'\bp_after_id\b', 'NULL::uuid'), (r'\bp_after_key\b', 'NULL::timestamptz'), (r'\bp_limit\b', '{{LIMIT}}')]
LIST_STMT = LIST_BODY[LIST_BODY.index('  RETURN (\n') + len('  RETURN (\n'):LIST_BODY.rindex(');\nEND')]
LIST_M = _between(LIST_BODY, '    WITH m AS (\n', '       LIMIT p_limit + 1)')
LIST_FILES = _between(LIST_BODY, '(SELECT y.id, y.filename', '/*LIVE:lm_files*/)')
GET_BLOCK = _between(GET_BODY, "  SELECT jsonb_build_object(\n           'files', coalesce", '/*LIVE:gm_files*/) f')
GET_FILES = _between(GET_BODY, '(SELECT y.id, y.filename', '/*LIVE:gm_files*/)')
assert GET_BLOCK.count('    INTO v_fl\n') == 1 and len(re.findall(r'\bm\.id\b', GET_BLOCK)) == 1
GET_SUBST = [(r'\bm\.id\b', '{{MSG}}'), (r'\bv_uid\b', '{{UID}}')]
CLAIM_E = _between(CLAIM_BODY, 'SELECT b.id, b.storage_path FROM public.cloud_blobs b', 'ORDER BY b.purge_requested_at, b.id LIMIT p_limit')
CLAIM_D = _between(CLAIM_BODY, 'SELECT x.id, x.owner_user_id FROM public.cloud_blobs x', 'ORDER BY x.created_at, x.id LIMIT p_limit')
CLAIM_SUBST = [(r'\bp_limit\b', '{{LIMIT}}'), (r'\bv_cut\b', "(now() - interval '24 hours')")]

QUERIES = {
    'list_full': subst(LIST_STMT, LIST_SUBST),
    'list_core': subst(LIST_M + '\n    SELECT jsonb_build_object(\'messages\', count(DISTINCT m.id), \'files\', count(f.id))\n'
                       '      FROM m LEFT JOIN LATERAL ' + LIST_FILES + ' f ON true', LIST_SUBST),
    'get_full': subst(GET_BLOCK.replace('    INTO v_fl\n', ''), GET_SUBST),
    'get_core': subst('SELECT jsonb_build_object(\'files\', count(*)) FROM ' + GET_FILES.replace('m.id', '{{MSG}}') + ' f', GET_SUBST),
    'claim_e': subst(CLAIM_E, CLAIM_SUBST),
    'claim_d': subst(CLAIM_D, CLAIM_SUBST),
}
STORED_OK = re.compile(r'^\s*(?:WITH|SELECT)\b', re.S)


# ------------------------------------------------------------------------------------------------ the call text
def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_SW = os.path.join(REPO, 'supabase', 'tests', 'backlog-4271-sw')
_SWH = _load(os.path.join(_SW, 'harness.py'), 'sw4271_harness')
TEST_MARKER = re.search(r"^TEST_MARKER = '([0-9a-f]{32})'$", open(os.path.join(_SW, 'gen.py'), encoding='utf-8').read(), re.M).group(1)


class _G:
    pass


_G.TEST_MARKER = TEST_MARKER
_X3 = _load(os.path.join(_SW, 'harness_x3.py'), 'sw4271_harness_x3')   # role_static: no harness temp object under a switched role


def role_problems(text, call):
    try:
        _X3.role_static(text, call)
        return []
    except AssertionError as e:
        return [f'{call}: {e}']
_GUARD_ALL = _SWH.guard(_G, 'the 4275 probe')
GUARD = _GUARD_ALL[_GUARD_ALL.index('DO $guard4271sw$'):_GUARD_ALL.index('$guard4271sw$;\n') + len('$guard4271sw$;\n')]


def pick(text, name):
    found = re.findall(r'CREATE FUNCTION pg_temp\.' + name + r'\(.*?\$h\$;\n', text, re.S)
    assert len(found) == 1, (name, len(found))
    return found[0]


T_FX = 'CREATE TEMP TABLE t_fx (k text PRIMARY KEY, v uuid) ON COMMIT DROP;\n'
_once(H1.HELPERS, T_FX)
IMPORTED = (T_FX + ''.join(pick(H1.HELPERS, n) for n in ['f', 's', 'put', 'j', 'claims', 'api_claims', 'call_as', 'as_user', 'fx_check'])
            + ''.join(pick(V.VIS_HELPERS, n) for n in ['v_trim', 'v_fits']))
assert 'session_replication_role' not in IMPORTED and 'transaction_submissions' not in IMPORTED

FL_HELPERS = r"""-- 4275 helpers (plpgsql; none sets session_replication_role: the DO blocks do, with SET LOCAL statements)
CREATE FUNCTION pg_temp.fl_ms(a timestamptz, b timestamptz) RETURNS numeric LANGUAGE sql IMMUTABLE AS $h$
  SELECT round((extract(epoch FROM (b - a)) * 1000)::numeric, 2)
$h$;
CREATE FUNCTION pg_temp.fl_h(t text) RETURNS text LANGUAGE sql IMMUTABLE AS $h$ SELECT encode(sha256(convert_to(t, 'UTF8')), 'hex') $h$;
-- a file name of 13 to 76 characters, as attachments are named
CREATE FUNCTION pg_temp.fl_name(j integer) RETURNS text LANGUAGE sql IMMUTABLE AS $h$
  SELECT 'Fx4275 ' || left('Purchase Agreement Addendum Seller Disclosure Inspection Report Final Signed Version', 1 + (j * 37) % 60) || ' ' || j || '.pdf'
$h$;
-- k more file rows (numbered j0+1 .. j0+k) on each message in ids, each with its own uploaded blob; the count written.
-- Caller: the main block or the fixture, with triggers off around the call.
CREATE FUNCTION pg_temp.fl_files(uid uuid, ids uuid[], k integer, j0 integer) RETURNS integer LANGUAGE plpgsql AS $h$
DECLARE c integer;
BEGIN
  IF k <= 0 OR ids IS NULL OR cardinality(ids) = 0 THEN RETURN 0; END IF;
  INSERT INTO public.cloud_message_files (owner_user_id, cloud_message_id, local_attachment_id, blob_id, filename, mime_type, size_bytes, content_hash)
  SELECT uid, mm.id, 'fx4275-att-' || jj, gen_random_uuid(), pg_temp.fl_name(jj), 'application/pdf', 20000 + jj * 7,
         pg_temp.fl_h('f:' || mm.id::text || ':' || jj)
    FROM unnest(ids) AS mm(id) CROSS JOIN generate_series(j0 + 1, j0 + k) AS gj(jj);
  GET DIAGNOSTICS c = ROW_COUNT;
  INSERT INTO public.cloud_blobs (id, owner_user_id, sha256, size_bytes, mime_type, storage_path, uploaded_at)
  SELECT ff.blob_id, uid, pg_temp.fl_h('b:' || ff.blob_id::text), ff.size_bytes, ff.mime_type, uid::text || '/' || ff.blob_id::text, now()
    FROM public.cloud_message_files ff
   WHERE ff.owner_user_id = uid AND ff.cloud_message_id = ANY (ids) AND ff.blob_id IS NOT NULL
     AND NOT EXISTS (SELECT 1 FROM public.cloud_blobs bb WHERE bb.id = ff.blob_id);
  RETURN c;
END $h$;
-- n email messages of install inst, each linked to deal (when not NULL) and carrying k files; their ids, newest first
CREATE FUNCTION pg_temp.fl_msgs(uid uuid, inst uuid, deal uuid, n integer, k integer, tag text) RETURNS uuid[] LANGUAGE plpgsql AS $h$
DECLARE ids uuid[];
BEGIN
  WITH ins AS (
    INSERT INTO public.cloud_messages (id, owner_user_id, source_install_id, channel_kind, local_message_id, channel, direction, subject,
                                       body_text, participants, sent_at, scope_reason)
    SELECT gen_random_uuid(), uid, inst, 'email', 'fx4275-' || tag || '-' || gx || '-' || left(gen_random_uuid()::text, 8), 'email', 'inbound',
           'Fx 4275 subject ' || gx, 'Fx 4275 body ' || gx, jsonb_build_object('from', 'fx-from@example.test', 'to', jsonb_build_array('fx-to@example.test')),
           now() - make_interval(mins => gx), 'none'
      FROM generate_series(1, n) AS g(gx)
    RETURNING id, sent_at)
  SELECT array_agg(ins.id ORDER BY ins.sent_at DESC, ins.id) INTO ids FROM ins;
  IF deal IS NOT NULL THEN
    PERFORM pg_temp.fl_link(uid, ids, deal);
  END IF;
  PERFORM pg_temp.fl_files(uid, ids, k, 0);
  RETURN ids;
END $h$;
-- a live link of each message in ids to deal (its sort key the message's own, as the writer keeps it)
CREATE FUNCTION pg_temp.fl_link(uid uuid, ids uuid[], deal uuid) RETURNS integer LANGUAGE plpgsql AS $h$
DECLARE c integer;
BEGIN
  INSERT INTO public.cloud_message_links (owner_user_id, cloud_message_id, cloud_deal_id, link_state, content_hash, sort_at)
  SELECT uid, mm.id, deal, 'linked', pg_temp.fl_h('l:' || mm.id::text || ':' || deal::text), coalesce(mm.sent_at, mm.received_at, mm.created_at)
    FROM public.cloud_messages mm WHERE mm.owner_user_id = uid AND mm.id = ANY (ids);
  GET DIAGNOSTICS c = ROW_COUNT;
  RETURN c;
END $h$;
-- n fenced blobs of uid that no file row holds (fenced 25 h ago, made 26 h ago); the count written
CREATE FUNCTION pg_temp.fl_fenced(uid uuid, n integer) RETURNS integer LANGUAGE plpgsql AS $h$
DECLARE c integer;
BEGIN
  INSERT INTO public.cloud_blobs (id, owner_user_id, sha256, size_bytes, mime_type, storage_path, created_at, uploaded_at, purge_requested_at)
  SELECT bx.id, uid, pg_temp.fl_h('fenced:' || bx.id::text), 30000, 'application/pdf', uid::text || '/' || bx.id::text,
         now() - interval '26 hours', now() - interval '26 hours', now() - interval '25 hours'
    FROM (SELECT gen_random_uuid() AS id FROM generate_series(1, n)) bx;
  GET DIAGNOSTICS c = ROW_COUNT;
  RETURN c;
END $h$;
-- the state of the file rows of the messages in ids, and of their messages
CREATE FUNCTION pg_temp.fl_counts(uid uuid, ids uuid[]) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE a jsonb; b jsonb;
BEGIN
  SELECT jsonb_build_object('rows', count(*), 'live', count(*) FILTER (WHERE ff.removed_at IS NULL),
           'removed', count(*) FILTER (WHERE ff.removed_at IS NOT NULL), 'filename_set', count(ff.filename),
           'blob_set', count(ff.blob_id), 'mime_set', count(ff.mime_type), 'size_set', count(ff.size_bytes),
           'local_id_set', count(ff.local_attachment_id), 'removed_with_mime', count(ff.mime_type) FILTER (WHERE ff.removed_at IS NOT NULL),
           'removed_with_size', count(ff.size_bytes) FILTER (WHERE ff.removed_at IS NOT NULL),
           'removed_with_name', count(ff.filename) FILTER (WHERE ff.removed_at IS NOT NULL))
    INTO a FROM public.cloud_message_files ff WHERE ff.owner_user_id = uid AND ff.cloud_message_id = ANY (ids);
  SELECT jsonb_build_object('rows', count(*), 'removed', count(*) FILTER (WHERE mm.removed_at IS NOT NULL),
           'subject_set', count(mm.subject), 'body_set', count(mm.body_text))
    INTO b FROM public.cloud_messages mm WHERE mm.owner_user_id = uid AND mm.id = ANY (ids);
  RETURN jsonb_build_object('files', a, 'messages', b);
END $h$;
-- the blob ids the file rows of the messages in ids hold now
CREATE FUNCTION pg_temp.fl_blob_ids(uid uuid, ids uuid[]) RETURNS uuid[] LANGUAGE plpgsql AS $h$
DECLARE r uuid[];
BEGIN
  SELECT coalesce(array_agg(DISTINCT ff.blob_id), '{}') INTO r FROM public.cloud_message_files ff
   WHERE ff.owner_user_id = uid AND ff.cloud_message_id = ANY (ids) AND ff.blob_id IS NOT NULL;
  RETURN r;
END $h$;
-- the state of the blobs in bids: rows left, fenced, live
CREATE FUNCTION pg_temp.fl_blobs(bids uuid[]) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE r jsonb;
BEGIN
  SELECT jsonb_build_object('asked', cardinality(bids), 'rows', count(*), 'fenced', count(*) FILTER (WHERE bb.purge_requested_at IS NOT NULL),
           'live', count(*) FILTER (WHERE bb.purge_requested_at IS NULL))
    INTO r FROM public.cloud_blobs bb WHERE bb.id = ANY (bids);
  RETURN r;
END $h$;
-- the tables this transaction has written so far (inserted / updated / deleted tuples), temporary tables left out
CREATE FUNCTION pg_temp.fl_writes() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE r jsonb;
BEGIN
  SELECT coalesce(jsonb_object_agg(xs.schemaname::text || '.' || xs.relname::text,
           jsonb_build_object('ins', xs.n_tup_ins, 'upd', xs.n_tup_upd, 'del', xs.n_tup_del)), '{}'::jsonb)
    INTO r FROM pg_catalog.pg_stat_xact_user_tables xs
   WHERE xs.schemaname NOT LIKE 'pg\_temp%' AND xs.n_tup_ins + xs.n_tup_upd + xs.n_tup_del > 0;
  RETURN r;
END $h$;
-- a stored query with its placeholders as literals (resolved as postgres, before any role switch)
CREATE FUNCTION pg_temp.fl_q(k text, uid uuid, deal uuid, msg uuid, lim integer, hide boolean, act uuid) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE q text;
BEGIN
  SELECT x.q INTO q FROM pg_temp.t_fl_q x WHERE x.k = fl_q.k;
  IF q IS NULL THEN RAISE EXCEPTION 'no stored query %', k; END IF;
  q := replace(q, '{{UID}}', coalesce(quote_literal(uid::text) || '::uuid', 'NULL::uuid'));
  q := replace(q, '{{DEAL}}', coalesce(quote_literal(deal::text) || '::uuid', 'NULL::uuid'));
  q := replace(q, '{{MSG}}', coalesce(quote_literal(msg::text) || '::uuid', 'NULL::uuid'));
  q := replace(q, '{{ACTIVE}}', coalesce(quote_literal(act::text) || '::uuid', 'NULL::uuid'));
  q := replace(q, '{{HIDE}}', CASE WHEN hide THEN 'true' ELSE 'false' END);
  RETURN replace(q, '{{LIMIT}}', coalesce(lim, 1)::text);
END $h$;
-- a reader call as the wrapper makes it (as postgres; the reader runs as its owner mcp_reader)
CREATE FUNCTION pg_temp.fl_call(kind text, deal uuid, msg uuid, lim integer) RETURNS text LANGUAGE plpgsql AS $h$
BEGIN
  IF kind = 'list' THEN
    RETURN format('SELECT public._mcp_r_list_deal_messages(%L::uuid, NULL::text, false, %s, NULL::timestamptz, NULL::uuid)', deal, lim);
  END IF;
  RETURN format('SELECT public._mcp_r_get_message(%L::uuid, 1)', msg);
END $h$;
-- one read of q in a block that is always undone: the user's claims, read-only, the role rl if given. mode explain:
-- EXPLAIN (ANALYZE, BUFFERS) with the plan kept to depth cap; value: q's single jsonb value; time: the wall time of a
-- count over q. A captured error sets ok false.
CREATE FUNCTION pg_temp.fl_ro(q text, uid uuid, rl text, mode text, cap integer) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE j text; v jsonb; n bigint; p jsonb; err text; t0 timestamptz; ms numeric; res jsonb := '{}';
BEGIN
  BEGIN
    PERFORM pg_temp.claims(uid);
    PERFORM set_config('transaction_read_only', 'on', true);
    IF rl IS NOT NULL THEN
      EXECUTE format('SET LOCAL ROLE %I', rl);
    END IF;
    t0 := clock_timestamp();
    IF mode = 'explain' THEN
      EXECUTE 'EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' || q INTO j;
    ELSIF mode = 'value' THEN
      EXECUTE q INTO v;
    ELSE
      EXECUTE 'SELECT count(*) FROM (' || q || ') x' INTO n;
    END IF;
    ms := round((extract(epoch FROM (clock_timestamp() - t0)) * 1000)::numeric, 2);
    EXECUTE 'RESET ROLE';  -- nothing of the harness (pg_temp) is named while the role is switched
    RAISE EXCEPTION USING ERRCODE = 'MC000', MESSAGE = 'files read block done';
  EXCEPTION
    WHEN SQLSTATE 'MC000' THEN NULL;
    WHEN OTHERS THEN err := 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 300);
  END;
  IF err IS NOT NULL THEN
    RETURN jsonb_build_object('ok', false, 'err', err, 'mode', mode);
  END IF;
  IF mode = 'explain' THEN
    p := j::jsonb -> 0;
    res := jsonb_build_object('exec_ms', p -> 'Execution Time', 'plan_ms', p -> 'Planning Time', 'hits', p #> '{Plan,Shared Hit Blocks}',
                              'reads', p #> '{Plan,Shared Read Blocks}', 'rows', p #> '{Plan,Actual Rows}');
    IF cap > 0 THEN
      res := res || jsonb_build_object('plan', pg_temp.v_trim(p -> 'Plan', 0, cap));
      IF octet_length(res::text) > 20000 THEN
        res := res || jsonb_build_object('plan', pg_temp.v_trim(p -> 'Plan', 0, 4));
      END IF;
    END IF;
  ELSIF mode = 'value' THEN
    res := jsonb_build_object('value', v, 'bytes', octet_length(v::text));
  ELSE
    res := jsonb_build_object('n', n);
  END IF;
  RETURN jsonb_build_object('ok', true, 'mode', mode, 'wall_ms', ms) || res;
END $h$;
-- what a reader answer shows of one message's files: counts, keys, name lengths, sizes (never the names themselves)
CREATE FUNCTION pg_temp.fl_shows(fl jsonb, more jsonb) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE r jsonb;
BEGIN
  IF fl IS NULL OR jsonb_typeof(fl) <> 'array' THEN
    RETURN jsonb_build_object('n', NULL, 'more', more, 'files_type', jsonb_typeof(fl));
  END IF;
  SELECT jsonb_build_object('n', jsonb_array_length(fl), 'more', more,
           'keys', (SELECT coalesce(jsonb_agg(DISTINCT kk ORDER BY kk), '[]'::jsonb) FROM jsonb_array_elements(fl) ee, jsonb_object_keys(ee) kk),
           'filename_chars', (SELECT coalesce(jsonb_agg(char_length(ee ->> 'filename')), '[]'::jsonb) FROM jsonb_array_elements(fl) ee),
           'mime_set', (SELECT count(*) FROM jsonb_array_elements(fl) ee WHERE ee ->> 'mime_type' IS NOT NULL),
           'size_sum', (SELECT sum((ee ->> 'size_bytes')::bigint) FROM jsonb_array_elements(fl) ee))
    INTO r;
  RETURN r;
END $h$;
-- the trap: what the list answer (for message msg) and the get answer show of msg's files
CREATE FUNCTION pg_temp.fl_trap(la jsonb, ga jsonb, msg uuid) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE e jsonb;
BEGIN
  SELECT ee INTO e FROM jsonb_array_elements(coalesce(la -> 'value' -> 'messages', '[]'::jsonb)) ee WHERE ee ->> 'message_id' = msg::text;
  RETURN jsonb_build_object(
    'list_ok', la -> 'ok', 'list_err', la -> 'err', 'list_answer_keys', (SELECT jsonb_agg(kk ORDER BY kk) FROM jsonb_object_keys(coalesce(la -> 'value', '{}'::jsonb)) kk),
    'list_messages', jsonb_array_length(coalesce(la -> 'value' -> 'messages', '[]'::jsonb)), 'list_bytes', la -> 'bytes',
    'list', pg_temp.fl_shows(e -> 'files', e -> 'files_more'),
    'get_ok', ga -> 'ok', 'get_err', ga -> 'err', 'get_answer_keys', (SELECT jsonb_agg(kk ORDER BY kk) FROM jsonb_object_keys(coalesce(ga -> 'value', '{}'::jsonb)) kk),
    'get_bytes', ga -> 'bytes', 'get', pg_temp.fl_shows(ga -> 'value' -> 'files', ga -> 'value' -> 'files_more'));
END $h$;
-- messages of uid linked to deal that carry live files; live files on message msg
CREATE FUNCTION pg_temp.fl_nm(uid uuid, deal uuid) RETURNS integer LANGUAGE plpgsql AS $h$
DECLARE c integer;
BEGIN
  SELECT count(DISTINCT ll.cloud_message_id) INTO c FROM public.cloud_message_links ll
   WHERE ll.owner_user_id = uid AND ll.cloud_deal_id = deal AND ll.removed_at IS NULL
     AND EXISTS (SELECT 1 FROM public.cloud_message_files ff WHERE ff.cloud_message_id = ll.cloud_message_id AND ff.removed_at IS NULL);
  RETURN c;
END $h$;
CREATE FUNCTION pg_temp.fl_nf(msg uuid) RETURNS integer LANGUAGE plpgsql AS $h$
DECLARE c integer;
BEGIN
  SELECT count(*) INTO c FROM public.cloud_message_files ff WHERE ff.cloud_message_id = msg AND ff.removed_at IS NULL;
  RETURN c;
END $h$;
"""

# rows the fixture (all calls) writes directly, as postgres with triggers off; then the real producers for Keepr Cloud
FIXTURE = r"""DO $fx$
DECLARE r jsonb;
BEGIN
  PERFORM pg_temp.put('RUN', gen_random_uuid());
  PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY['U', 'O', 'IA', 'D1', 'D2']) x;
  PERFORM pg_temp.fx_check('20261220190000 applied', EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261220190000'), NULL);
  -- DIRECT (GoTrue, the portal and billing write these): the user, the organization, the membership, the plan
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  VALUES (pg_temp.f('U'), 'fx4275-' || left(pg_temp.s('RUN'), 8) || '@example.test', 'authenticated', 'authenticated',
          '00000000-0000-0000-0000-000000000000', '{"provider":"email"}', '{}', now(), now());
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  VALUES (pg_temp.f('U'), 'fx4275-' || left(pg_temp.s('RUN'), 8) || '@example.test', 'email', pg_temp.s('U'), 'Fixture 4275') ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug) VALUES (pg_temp.f('O'), 'Fixture 4275', 'fx4275-' || left(pg_temp.s('RUN'), 12));
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status)
  VALUES (gen_random_uuid(), pg_temp.f('O'), pg_temp.f('U'), 'agent', 'active');
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (pg_temp.f('O'), (SELECT p.id FROM public.plans p WHERE p.tier = 'team' ORDER BY p.sort_order, p.name LIMIT 1),
          '{"cloud_autosave_assignable":{"enabled":true}}');
  SET LOCAL session_replication_role = origin;
  -- Keepr Cloud through the product functions: assigned (service_role), turned on (the user), computer IA claimed
  r := pg_temp.j(pg_temp.call_as(NULL, format('SELECT to_jsonb(public.assign_member_addon(%L::uuid, %L::uuid, %L, true, NULL::timestamptz))',
         pg_temp.s('O'), pg_temp.s('U'), 'cloud_autosave'), 'service_role'));
  PERFORM pg_temp.fx_check('assign Keepr Cloud', r ->> 'state' = 'assigned', r::text);
  r := pg_temp.as_user('U', format('SELECT public.set_my_cloud_autosave(%L::uuid, true, %s, NULL::uuid)', pg_temp.s('U'),
                       (SELECT public._cloud_autosave_current_notice_version())));
  PERFORM pg_temp.fx_check('turn Keepr Cloud on', r ->> 'success' = 'true', r::text);
  r := pg_temp.as_user('U', format('SELECT public.cloud_claim_install(%L::uuid, %L::uuid, false)', pg_temp.s('U'), pg_temp.s('IA')));
  PERFORM pg_temp.fx_check('claim computer IA', r ->> 'ok' = 'true', r::text);
  -- DIRECT, triggers off (no writer stores a file row today: cloud_upsert_files answers feature_off): two deals of IA;
  -- on D1 messages M0, M1, M20, M25 with that many files, each file with its own uploaded blob
  SET LOCAL session_replication_role = replica;
  INSERT INTO public.cloud_deals (id, owner_user_id, source_install_id, local_transaction_id, property_address, content_hash, is_confirmed)
  VALUES (pg_temp.f('D1'), pg_temp.f('U'), pg_temp.f('IA'), 'fx4275-d1', 'Fx 4275 One Lane', pg_temp.fl_h('d1:' || pg_temp.s('RUN')), true),
         (pg_temp.f('D2'), pg_temp.f('U'), pg_temp.f('IA'), 'fx4275-d2', 'Fx 4275 Two Lane', pg_temp.fl_h('d2:' || pg_temp.s('RUN')), true);
  PERFORM pg_temp.put('M' || k, (pg_temp.fl_msgs(pg_temp.f('U'), pg_temp.f('IA'), pg_temp.f('D1'), 1, k, 'm' || k))[1])
     FROM unnest(ARRAY[0, 1, 20, 25]) k;
  SET LOCAL session_replication_role = origin;
  PERFORM pg_temp.fx_check('fixture file rows', (SELECT count(*) FROM public.cloud_message_files ff WHERE ff.owner_user_id = pg_temp.f('U')) = 46, NULL);
END
$fx$;
"""


def head(call):
    return (f"-- (generated by {REL}/probe_files.py; do not hand-edit). Many statements sent as one call (one transaction). Ends in RAISE: nothing persists.\n"
            "-- A call that answers HTTP 200 COMMITTED: stop and report.\n"
            f"-- attachments PR-0 measurement, call {call} (send order f0, f1, f2, f3; stop unless f0 is OK). Expected {EXPECTED_S[call]} s.\n"
            f"-- Needs: {LAST} applied. Applies no migration, no DDL outside pg_temp, flips no switch, writes only its own fixture rows.\n"
            "-- Answer: ERROR P0001 FILES-ANSWER <json>; read it with: python3 -I probe_files.py judge <saved answers>\n"
            f"SET LOCAL statement_timeout = '{TIMEOUT}';\n"
            "SET LOCAL lock_timeout = '3s';\n"
            "SET LOCAL idle_in_transaction_session_timeout = '60s';\n")


def tables_sql():
    q = ',\n'.join(f"  ('{k}', {P.dq(v)})" for k, v in QUERIES.items())
    return ("CREATE TEMP TABLE t_probe (k text PRIMARY KEY, v numeric) ON COMMIT DROP;\n"
            "INSERT INTO pg_temp.t_probe (k, v) VALUES ('t_start', extract(epoch FROM clock_timestamp()));\n"
            "CREATE TEMP TABLE t_fl_q (k text PRIMARY KEY, q text) ON COMMIT DROP;\n"
            "INSERT INTO pg_temp.t_fl_q (k, q) VALUES\n" + q + ";\n"
            "CREATE TEMP TABLE t_toast (id integer PRIMARY KEY, t text) ON COMMIT DROP;\n")


def pin_sql():
    parts = ',\n      '.join(f"'{n}', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.{n}({s})'))"
                             for n, s in SIGS.items())
    return f"jsonb_build_object(\n      {parts})"


DECLARE_MAIN = """DECLARE
  x_ans jsonb := '{}'; x_meta jsonb := jsonb_build_object('call', '%(call)s'); x_err text; x_fin text; x_started numeric; x_fx0 numeric; x_fx1 numeric;
  x_uid uuid; x_ia uuid; x_d1 uuid; x_d2 uuid; x_hide boolean; x_act uuid; x_ts timestamptz; x_t0 timestamptz; x_lv jsonb; x_st jsonb := '[]';
  x_r jsonb; x_a jsonb; x_b jsonb; x_c jsonb; x_n integer; x_k integer; x_pred numeric := 0; x_ids uuid[]; x_bids uuid[]; x_w uuid; x_run uuid;
  x_txt text; x_num numeric; x_num2 numeric;
"""

PRELUDE = """SELECT v INTO x_started FROM pg_temp.t_probe WHERE k = 't_start';
SELECT v INTO x_fx0 FROM pg_temp.t_probe WHERE k = 't_fx0';
SELECT v INTO x_fx1 FROM pg_temp.t_probe WHERE k = 't_fx1';
x_uid := pg_temp.f('U'); x_ia := pg_temp.f('IA'); x_d1 := pg_temp.f('D1'); x_d2 := pg_temp.f('D2');
x_meta := x_meta || jsonb_build_object('probe', '4275-files', 'md5', %(pins)s,
  'switches', (SELECT to_jsonb(rs) - 'id' FROM public.cloud_release_switches rs WHERE rs.id),
  'setup_ms', round((x_fx0 - x_started) * 1000, 2), 'fixture_ms', round((x_fx1 - x_fx0) * 1000, 2));
x_hide := coalesce((x_meta -> 'switches' ->> 'one_computer')::boolean, false);
x_act := (SELECT cs.active_install_id FROM public.cloud_autosave_settings cs WHERE cs.user_id = x_uid);
x_meta := x_meta || jsonb_build_object('one_computer', x_hide, 'active_is_ia', x_act IS NOT DISTINCT FROM x_ia,
  'state', (pg_temp.fl_ro('SELECT public.get_my_cloud_autosave_state()', x_uid, 'authenticated', 'value', 0) -> 'value') - 'user_id' - 'organization_id' - 'active_install_id');
"""

REPLICA = "SET LOCAL session_replication_role = replica;"
ORIGIN = "SET LOCAL session_replication_role = origin;"


def triggers_off(*stmts):
    return [REPLICA, *stmts, ORIGIN]


LAST_MS = "CASE WHEN (x_st -> -1) ? 'skipped' THEN 1e9 ELSE coalesce((x_st -> -1 ->> 'stage_ms')::numeric, 0) END"
DOUBLING = f"4 * ({LAST_MS})"


def stage(label, grow, keys, pred):
    """grow (statements), then the measurement keys, when the stage is predicted to fit; else a skipped record"""
    lines = [f"-- stage {label}", f"x_pred := {pred};", f"IF pg_temp.v_fits(x_started, x_pred, {LIMIT_S}) THEN",
             "  x_t0 := clock_timestamp();"]
    lines += ['  ' + s for s in grow]
    parts = ',\n      '.join(f"'{k}', {e}" for k, e in keys)
    lines += [f"  x_lv := jsonb_build_object('label', '{label}',\n      {parts});",
              "  x_st := x_st || jsonb_build_array(x_lv || jsonb_build_object('stage_ms', pg_temp.fl_ms(x_t0, clock_timestamp())));",
              "ELSE",
              f"  x_st := x_st || jsonb_build_array(jsonb_build_object('label', '{label}', 'skipped', true, 'predicted_ms', x_pred));",
              "END IF;"]
    return lines


def undone(name, stmts):
    """a scenario in a block that is always undone; its record (x_r) kept, an error recorded in it"""
    return ([f"-- scenario {name} (undone)", "x_r := '{}';", "BEGIN"] + ['  ' + s for s in stmts]
            + ["  x_r := x_r || jsonb_build_object('ok', true);",
               "  RAISE EXCEPTION USING ERRCODE = 'MC002', MESSAGE = 'scenario undone';",
               "EXCEPTION",
               "  WHEN SQLSTATE 'MC002' THEN NULL;",
               "  WHEN OTHERS THEN x_r := x_r || jsonb_build_object('ok', false, 'err', 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 300));",
               "END;",
               f"x_ans := x_ans || jsonb_build_object('{name}', x_r);"])


X = lambda q, rl, cap: f"pg_temp.fl_ro({q}, x_uid, {rl}, 'explain', {cap})"
Q = lambda k, deal='x_d1', msg='NULL', lim=PAGE: f"pg_temp.fl_q('{k}', x_uid, {deal}, {msg}, {lim}, x_hide, x_act)"
CALL = lambda kind, deal='x_d1', msg='NULL': f"pg_temp.fl_call('{kind}', {deal}, {msg}, {PAGE})"
READ_KEYS = lambda msg, cap: [
    ('list_fn_x', X(CALL('list'), 'NULL', 0)), ('get_fn_x', X(CALL('get', msg=msg), 'NULL', 0)),
    ('list_q_x', X(Q('list_full'), "'mcp_reader'", cap)), ('list_core_x', X(Q('list_core'), "'mcp_reader'", cap)),
    ('list_core_x_pg', X(Q('list_core'), 'NULL', cap)), ('get_q_x', X(Q('get_full', msg=msg), "'mcp_reader'", cap)),
    ('get_core_x', X(Q('get_core', msg=msg), "'mcp_reader'", cap)), ('get_core_x_pg', X(Q('get_core', msg=msg), 'NULL', cap)),
    ('n_msgs', 'pg_temp.fl_nm(x_uid, x_d1)'), ('n_wide', f'pg_temp.fl_nf({msg})')]
TRAP = ["x_a := pg_temp.fl_ro(pg_temp.fl_call('list', x_d1, NULL, 50), x_uid, NULL, 'value', 0);",
        "x_b := pg_temp.fl_ro(pg_temp.fl_call('get', NULL, pg_temp.f('M25'), 50), x_uid, NULL, 'value', 0);",
        "x_ans := x_ans || jsonb_build_object('trap', pg_temp.fl_trap(x_a, x_b, pg_temp.f('M25')),",
        "  'trap_m1', pg_temp.fl_shows((SELECT ee -> 'files' FROM jsonb_array_elements(coalesce(x_a -> 'value' -> 'messages', '[]'::jsonb)) ee WHERE ee ->> 'message_id' = pg_temp.s('M1')),",
        "                              (SELECT ee -> 'files_more' FROM jsonb_array_elements(coalesce(x_a -> 'value' -> 'messages', '[]'::jsonb)) ee WHERE ee ->> 'message_id' = pg_temp.s('M1'))));"]
TOMB = lambda kind, ids_sql: (f"pg_temp.as_user('U', format('SELECT public.cloud_tombstone(%L::uuid, %L::uuid, %L, ARRAY[%s]::uuid[])', x_uid, x_ia, '{kind}', "
                              f"(SELECT coalesce(string_agg(quote_literal(zz::text), ', '), '') FROM unnest({ids_sql}) zz)))")
LINKS_OF = lambda msg, deal: (f"ARRAY(SELECT ll.id FROM public.cloud_message_links ll WHERE ll.cloud_message_id = {msg} AND ll.cloud_deal_id = {deal} "
                              "AND ll.owner_user_id = x_uid)")
m = lambda k: f"pg_temp.f('{k}')"
FILES_OF = lambda k: f"ARRAY(SELECT ff.id FROM public.cloud_message_files ff WHERE ff.cloud_message_id = pg_temp.f('{k}'))"
CLAIM_DRY = f"pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.cloud_blob_erase_claim(true, {CLAIM_LIMIT}, 5000)', 'service_role'))"
CLAIM_KEEP = "CASE WHEN jsonb_typeof(x_c) = 'object' THEN x_c - 'blobs' - 'rowless' - 'scrub_owners' ELSE x_c END"

F0_FACTS = """x_meta := x_meta || jsonb_build_object(
  'server_version_num', current_setting('server_version_num')::integer, 'current_user', current_user,
  'roles', (SELECT jsonb_object_agg(ro.rolname, jsonb_build_object('super', ro.rolsuper, 'bypassrls', ro.rolbypassrls))
              FROM pg_catalog.pg_roles ro WHERE ro.rolname IN ('postgres', 'mcp_reader', 'authenticated', 'service_role')),
  'mcp_reader_in_authenticated', pg_catalog.pg_has_role('mcp_reader', 'authenticated', 'MEMBER'),
  'ledger', (SELECT coalesce(jsonb_agg(mv.version ORDER BY mv.version), '[]'::jsonb) FROM supabase_migrations.schema_migrations mv
              WHERE mv.version BETWEEN '20261220150000' AND '20261220190000'),
  'ledger_max', (SELECT max(mv.version) FROM supabase_migrations.schema_migrations mv),
  'approval_version', (SELECT ms.notice_version FROM public.mcp_settings ms WHERE ms.id),
  'erase_job_live', public._cloud_erase_job_live(),
  'erase_runs', (SELECT coalesce(jsonb_object_agg(er.mode, jsonb_build_object('n', er.n, 'last_start', er.st, 'last_end', er.en)), '{}'::jsonb)
                   FROM (SELECT r0.mode, count(*) AS n, max(r0.started_at) AS st, max(r0.ended_at) AS en FROM public.cloud_blob_erase_runs r0 GROUP BY r0.mode) er),
  'others', jsonb_build_object(
     'file_rows', (SELECT count(*) FROM public.cloud_message_files ff WHERE ff.owner_user_id <> x_uid),
     'file_rows_live', (SELECT count(*) FROM public.cloud_message_files ff WHERE ff.owner_user_id <> x_uid AND ff.removed_at IS NULL),
     'blobs', (SELECT count(*) FROM public.cloud_blobs bb WHERE bb.owner_user_id <> x_uid),
     'blobs_fenced', (SELECT count(*) FROM public.cloud_blobs bb WHERE bb.owner_user_id <> x_uid AND bb.purge_requested_at IS NOT NULL),
     'blobs_uploaded', (SELECT count(*) FROM public.cloud_blobs bb WHERE bb.owner_user_id <> x_uid AND bb.uploaded_at IS NOT NULL)),
  'policies', (SELECT jsonb_agg(jsonb_build_object('table', pp.tablename, 'name', pp.policyname, 'roles', pp.roles::text, 'cmd', pp.cmd, 'qual', left(pp.qual, 200))
                                ORDER BY pp.tablename, pp.policyname)
                 FROM pg_catalog.pg_policies pp WHERE pp.schemaname = 'public'
                  AND pp.tablename IN ('cloud_messages', 'cloud_message_links', 'cloud_message_files', 'cloud_deals', 'cloud_blobs')),
  'reader_exec', jsonb_build_object(
     'list_postgres', has_function_privilege('postgres', 'public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamptz,uuid)', 'EXECUTE'),
     'get_postgres', has_function_privilege('postgres', 'public._mcp_r_get_message(uuid,integer)', 'EXECUTE'),
     'list_owner', (SELECT pg_catalog.pg_get_userbyid(p.proowner) FROM pg_catalog.pg_proc p WHERE p.oid = 'public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamptz,uuid)'::regprocedure),
     'get_owner', (SELECT pg_catalog.pg_get_userbyid(p.proowner) FROM pg_catalog.pg_proc p WHERE p.oid = 'public._mcp_r_get_message(uuid,integer)'::regprocedure)));
-- read only where the role may: the pg_cron job and the bucket's objects (a refusal is recorded, not raised)
BEGIN
  EXECUTE 'SELECT coalesce(jsonb_agg(jsonb_build_object(''schedule'', cj.schedule, ''command'', left(cj.command, 200), ''active'', cj.active)), ''[]''::jsonb)
             FROM cron.job cj WHERE cj.jobname = ''cloud-blob-erase''' INTO x_r;
EXCEPTION WHEN OTHERS THEN x_r := to_jsonb('ERR ' || SQLSTATE || ' ' || left(SQLERRM, 120));
END;
x_meta := x_meta || jsonb_build_object('cron', x_r);
BEGIN
  EXECUTE 'SELECT jsonb_build_object(''objects'', count(*), ''bytes'', coalesce(sum((so.metadata ->> ''size'')::bigint), 0))
             FROM storage.objects so WHERE so.bucket_id = ''cloud-deal-files''' INTO x_r;
EXCEPTION WHEN OTHERS THEN x_r := to_jsonb('ERR ' || SQLSTATE || ' ' || left(SQLERRM, 120));
END;
x_meta := x_meta || jsonb_build_object('bucket', x_r);
"""


def body(call):
    L = []
    if call == 'f0':
        L += F0_FACTS.rstrip('\n').split('\n')
        L += ["-- every mechanism once: the trap reads, a plan, rows added with triggers off, the stage guard, a read as postgres"] + TRAP
        L += triggers_off(f"x_ids := pg_temp.fl_msgs(x_uid, x_ia, x_d1, {F0_ADD[0]}, {F0_ADD[1]}, 'f0');")
        L += ["x_ans := x_ans || jsonb_build_object('added', (SELECT count(*) FROM public.cloud_message_files ff WHERE ff.cloud_message_id = ANY (x_ids)));"]
        L += stage('f0', [], READ_KEYS("pg_temp.f('M25')", 20), '0')
        L += stage('f0-guard', [], [('list_core_x_pg', X(Q('list_core'), 'NULL', 3))], DOUBLING)
        L += ["x_ans := x_ans || jsonb_build_object('fits', pg_temp.v_fits(x_started, 0, 1000));",
              "-- the write counter sees a write that was undone (the control for the write list)",
              "x_n := coalesce((pg_temp.fl_writes() -> 'public.cloud_message_files' ->> 'ins')::integer, 0);",
              "BEGIN",
              "  INSERT INTO public.cloud_message_files (owner_user_id, cloud_message_id, local_attachment_id, filename, content_hash)",
              "  VALUES (x_uid, pg_temp.f('M0'), 'fx4275-control', 'control.pdf', pg_temp.fl_h('control'));",
              "  RAISE EXCEPTION USING ERRCODE = 'MC003', MESSAGE = 'control undone';",
              "EXCEPTION WHEN SQLSTATE 'MC003' THEN NULL;",
              "END;",
              "x_ans := x_ans || jsonb_build_object('writes_control', coalesce((pg_temp.fl_writes() -> 'public.cloud_message_files' ->> 'ins')::integer, 0) - x_n);"]
        L += undone('tomb_file', [f"x_r := x_r || jsonb_build_object('answer', {TOMB('file', FILES_OF('M1'))});"])
        L += undone('claim_dry', [f"x_c := {CLAIM_DRY};", f"x_r := x_r || jsonb_build_object('answer', {CLAIM_KEEP});"])
        L += ["x_ans := x_ans || jsonb_build_object('stages', x_st);"]
    elif call == 'f1':
        L += ["-- the trap at the fixture's own messages (M25: 25 files, M1: 1 file)"] + TRAP
        L += ["-- the wide message W on D1 (no files yet)"]
        L += triggers_off("x_w := (pg_temp.fl_msgs(x_uid, x_ia, x_d1, 1, 0, 'wide'))[1];")
        for i, (lbl, mult) in enumerate([('N', 1), ('2N', 2), ('4N', 4)]):
            grow = ([f"x_n := {WIDE_N * mult} - pg_temp.fl_nf(x_w);"]
                    + triggers_off("IF x_n > 0 THEN PERFORM pg_temp.fl_files(x_uid, ARRAY[x_w], x_n, pg_temp.fl_nf(x_w)); END IF;",
                                   f"x_k := {MSG_N * mult} - pg_temp.fl_nm(x_uid, x_d1) + 4;  -- M1, M20, M25 and W are not on this axis",
                                   f"IF x_k > 0 THEN PERFORM pg_temp.fl_msgs(x_uid, x_ia, x_d1, x_k, {MSG_FILES}, 'f1-{lbl}'); END IF;"))
            L += stage(lbl, grow, READ_KEYS('x_w', 8), '0' if i == 0 else DOUBLING)
        L += ["x_ans := x_ans || jsonb_build_object('stages', x_st);"]
    elif call == 'f2':
        L += ["-- extra messages, triggers off: MX (3 files) on D1 and D2; MA and MB (1 file each) on D2 holding ONE blob"]
        L += triggers_off("PERFORM pg_temp.put('MX', (pg_temp.fl_msgs(x_uid, x_ia, x_d1, 1, 3, 'mx'))[1]);",
                          "PERFORM pg_temp.fl_link(x_uid, ARRAY[pg_temp.f('MX')], x_d2);",
                          "PERFORM pg_temp.put('MA', (pg_temp.fl_msgs(x_uid, x_ia, x_d2, 1, 1, 'ma'))[1]);",
                          "PERFORM pg_temp.put('MB', (pg_temp.fl_msgs(x_uid, x_ia, x_d2, 1, 1, 'mb'))[1]);",
                          "UPDATE public.cloud_message_files ff SET blob_id = (SELECT fa.blob_id FROM public.cloud_message_files fa WHERE fa.cloud_message_id = pg_temp.f('MA'))"
                          " WHERE ff.cloud_message_id = (SELECT v FROM pg_temp.t_fx WHERE k = 'MB');")
        L += undone('tomb_file', [
            f"x_r := x_r || jsonb_build_object('before', pg_temp.fl_counts(x_uid, ARRAY[{m('M1')}]));",
            f"x_r := x_r || jsonb_build_object('answer', {TOMB('file', FILES_OF('M1'))});",
            f"x_r := x_r || jsonb_build_object('after', pg_temp.fl_counts(x_uid, ARRAY[{m('M1')}]));"])
        L += undone('tomb_link', [
            f"x_bids := pg_temp.fl_blob_ids(x_uid, ARRAY[{m('M25')}]);",
            f"x_r := x_r || jsonb_build_object('before', pg_temp.fl_counts(x_uid, ARRAY[{m('M25')}]), 'blobs_before', pg_temp.fl_blobs(x_bids));",
            f"x_r := x_r || jsonb_build_object('answer', {TOMB('message', LINKS_OF(m('M25'), 'x_d1'))});",
            f"x_r := x_r || jsonb_build_object('after', pg_temp.fl_counts(x_uid, ARRAY[{m('M25')}]), 'blobs_after', pg_temp.fl_blobs(x_bids),",
            f"  'get_after', pg_temp.fl_ro(pg_temp.fl_call('get', NULL, {m('M25')}, 50), x_uid, NULL, 'value', 0) -> 'value' -> 'not_found');"])
        L += undone('tomb_one_of_two', [
            f"x_bids := pg_temp.fl_blob_ids(x_uid, ARRAY[{m('MX')}]);",
            f"x_r := x_r || jsonb_build_object('before', pg_temp.fl_counts(x_uid, ARRAY[{m('MX')}]));",
            f"x_r := x_r || jsonb_build_object('answer', {TOMB('message', LINKS_OF(m('MX'), 'x_d2'))});",
            f"x_r := x_r || jsonb_build_object('after', pg_temp.fl_counts(x_uid, ARRAY[{m('MX')}]), 'blobs_after', pg_temp.fl_blobs(x_bids));"])
        L += undone('fence_shared', [
            f"x_bids := pg_temp.fl_blob_ids(x_uid, ARRAY[{m('MA')}]);",
            f"x_r := x_r || jsonb_build_object('shared', (SELECT count(*) FROM public.cloud_message_files ff WHERE ff.blob_id = ANY (x_bids)), 'blobs_before', pg_temp.fl_blobs(x_bids));",
            f"x_r := x_r || jsonb_build_object('answer_a', {TOMB('message', LINKS_OF(m('MA'), 'x_d2'))});",
            "x_r := x_r || jsonb_build_object('blobs_after_a', pg_temp.fl_blobs(x_bids));",
            f"x_r := x_r || jsonb_build_object('answer_b', {TOMB('message', LINKS_OF(m('MB'), 'x_d2'))});",
            "x_r := x_r || jsonb_build_object('blobs_after_b', pg_temp.fl_blobs(x_bids));"])
        D1_MSGS = "ARRAY[pg_temp.f('M0'), pg_temp.f('M1'), pg_temp.f('M20'), pg_temp.f('M25')]"
        L += undone('delete_deal', [
            f"x_bids := pg_temp.fl_blob_ids(x_uid, {D1_MSGS});",
            f"x_r := x_r || jsonb_build_object('before', pg_temp.fl_counts(x_uid, {D1_MSGS}));",
            "x_r := x_r || jsonb_build_object('answer', pg_temp.as_user('U', format('SELECT public.cloud_delete_deal(%L::uuid, %L::uuid)', x_uid, x_d1)));",
            f"x_r := x_r || jsonb_build_object('after', pg_temp.fl_counts(x_uid, {D1_MSGS}), 'blobs_after', pg_temp.fl_blobs(x_bids),",
            "  'deal_removed', (SELECT dd.removed_at IS NOT NULL FROM public.cloud_deals dd WHERE dd.id = x_d1),",
            f"  'get_after', pg_temp.fl_ro(pg_temp.fl_call('get', NULL, {m('M25')}, 50), x_uid, NULL, 'value', 0) -> 'value' ?| ARRAY['not_found', 'not_entitled'],",
            "  'list_after', pg_temp.fl_ro(pg_temp.fl_call('list', x_d1, NULL, 50), x_uid, NULL, 'value', 0) -> 'value' ?| ARRAY['not_found', 'not_entitled']);"])
        L += undone('cloud_off', [
            "x_bids := ARRAY(SELECT bb.id FROM public.cloud_blobs bb WHERE bb.owner_user_id = x_uid);",
            "x_r := x_r || jsonb_build_object('before_files', (SELECT count(*) FROM public.cloud_message_files ff WHERE ff.owner_user_id = x_uid),",
            "  'erase_job_live', public._cloud_erase_job_live(), 'inline_max_bytes', public._cloud_off_inline_max_bytes(), 'inline_max_rows', public._cloud_off_inline_max_rows());",
            "x_r := x_r || jsonb_build_object('answer', pg_temp.as_user('U', format('SELECT public.set_my_cloud_autosave(%L::uuid, false, NULL::integer, %L::uuid)', x_uid, x_ia)));",
            "x_r := x_r || jsonb_build_object('after_files', (SELECT count(*) FROM public.cloud_message_files ff WHERE ff.owner_user_id = x_uid),",
            "  'after_messages', (SELECT count(*) FROM public.cloud_messages mm WHERE mm.owner_user_id = x_uid),",
            "  'purge_owed', EXISTS (SELECT 1 FROM public.cloud_off_purges op WHERE op.owner_user_id = x_uid), 'blobs_after', pg_temp.fl_blobs(x_bids));"])
        L += ["-- the erase claim (dry run; the live run is not called: it deletes and locks rows of other users) and the",
              "-- selection its live run makes (step e, without FOR UPDATE and the lease) at N, 2N, 4N fenced blobs of the fixture",
              "x_ans := x_ans || jsonb_build_object('fenced_others', (SELECT count(*) FROM public.cloud_blobs bb WHERE bb.owner_user_id <> x_uid AND bb.purge_requested_at IS NOT NULL));"]
        for i, (lbl, mult) in enumerate([('N', 1), ('2N', 2), ('4N', 4)]):
            grow = (["x_n := " + str(FENCED_N * mult) + " - (SELECT count(*) FROM public.cloud_blobs bb WHERE bb.owner_user_id = x_uid AND bb.purge_requested_at IS NOT NULL);"]
                    + triggers_off("IF x_n > 0 THEN PERFORM pg_temp.fl_fenced(x_uid, x_n); END IF;")
                    + ["x_ts := clock_timestamp();", f"x_c := {CLAIM_DRY};", "x_num := pg_temp.fl_ms(x_ts, clock_timestamp());",
                       "x_run := CASE WHEN x_c ->> 'run_id' ~ '^[0-9a-f-]{36}$' THEN (x_c ->> 'run_id')::uuid END;"])
            keys = [('fenced_fixture', "(SELECT count(*) FROM public.cloud_blobs bb WHERE bb.owner_user_id = x_uid AND bb.purge_requested_at IS NOT NULL)"),
                    ('claim_ms', 'x_num'), ('claim', CLAIM_KEEP),
                    ('claim_ok', "jsonb_typeof(x_c) = 'object' AND x_c ? 'run_id'"),
                    ('claim_e_x', f"pg_temp.fl_ro(pg_temp.fl_q('claim_e', x_uid, NULL, NULL, {CLAIM_LIMIT}, false, NULL), x_uid, NULL, 'explain', 6)"),
                    ('claim_d_x', f"pg_temp.fl_ro(pg_temp.fl_q('claim_d', x_uid, NULL, NULL, {CLAIM_LIMIT}, false, NULL), x_uid, NULL, 'explain', 6)")]
            L += stage(lbl, grow, keys, '0' if i == 0 else DOUBLING)
        L += undone('scrub_dry', [
            "x_r := x_r || jsonb_build_object('run', x_run IS NOT NULL, 'answer', pg_temp.j(pg_temp.call_as(NULL, format('SELECT public.cloud_blob_erase_scrub(%L::uuid, %L::uuid, true, 100)', x_run, x_uid), 'service_role')));"])
        L += ["x_ans := x_ans || jsonb_build_object('stages', x_st);"]
    else:
        L += ["-- 1,000 file rows on one new message, realistic name lengths; sizes of the rows and growth of the relations"]
        L += triggers_off("x_ids := pg_temp.fl_msgs(x_uid, x_ia, x_d1, 1, 0, 'size');")
        L += ["x_a := jsonb_build_object('files_total', pg_total_relation_size('public.cloud_message_files'), 'files_heap', pg_relation_size('public.cloud_message_files'),",
              "  'files_indexes', pg_indexes_size('public.cloud_message_files'), 'blobs_total', pg_total_relation_size('public.cloud_blobs'));"]
        L += triggers_off(f"x_n := pg_temp.fl_files(x_uid, x_ids, {SIZE_ROWS}, 0);")
        L += ["x_b := jsonb_build_object('files_total', pg_total_relation_size('public.cloud_message_files'), 'files_heap', pg_relation_size('public.cloud_message_files'),",
              "  'files_indexes', pg_indexes_size('public.cloud_message_files'), 'blobs_total', pg_total_relation_size('public.cloud_blobs'));",
              "x_ans := x_ans || jsonb_build_object('file_rows', (SELECT jsonb_build_object('n', count(*), 'row_bytes_sum', sum(pg_column_size(ff.*)),",
              "    'row_bytes_avg', round(avg(pg_column_size(ff.*)), 1), 'name_chars_min', min(char_length(ff.filename)), 'name_chars_max', max(char_length(ff.filename)),",
              "    'name_chars_avg', round(avg(char_length(ff.filename)), 1)) FROM public.cloud_message_files ff WHERE ff.cloud_message_id = x_ids[1]),",
              "  'blob_rows', (SELECT jsonb_build_object('n', count(*), 'row_bytes_sum', sum(pg_column_size(bb.*))) FROM public.cloud_blobs bb",
              "    WHERE bb.id IN (SELECT ff.blob_id FROM public.cloud_message_files ff WHERE ff.cloud_message_id = x_ids[1])),",
              "  'relations_before', x_a, 'relations_after', x_b, 'written', x_n);",
              f"-- TOAST: three values of {TOAST_CHARS} characters in a temporary table (repetitive, hexadecimal, word salad)",
              "INSERT INTO pg_temp.t_toast (id, t) VALUES",
              f"  (1, left(repeat('Seller agrees to the inspection terms. ', {TOAST_CHARS // 30}), {TOAST_CHARS})),",
              f"  (2, (SELECT left(string_agg(md5(gi::text), '' ORDER BY gi), {TOAST_CHARS}) FROM generate_series(1, {TOAST_CHARS // 32 + 1}) gi)),",
              f"  (3, (SELECT left(string_agg((ARRAY['escrow', 'closing', 'buyer', 'seller', 'deposit', 'title', 'appraisal', 'lender', 'addendum', 'signed'])[1 + (gi * 7919) % 10]"
              f" || CASE WHEN gi % 13 = 0 THEN '. ' ELSE ' ' END, '' ORDER BY gi), {TOAST_CHARS}) FROM generate_series(1, {TOAST_CHARS // 4}) gi));",
              "x_ans := x_ans || jsonb_build_object('toast', (SELECT jsonb_agg(jsonb_build_object('id', tt.id, 'chars', char_length(tt.t), 'stored_bytes', pg_column_size(tt.t),",
              "    'raw_bytes', octet_length(tt.t)) ORDER BY tt.id) FROM pg_temp.t_toast tt), 'toast_table_total', pg_total_relation_size('pg_temp.t_toast'));"]
    L += ["x_ans := x_ans || jsonb_build_object('writes', pg_temp.fl_writes());"]
    return L


def main_block(call):
    ind = lambda lines, n: ''.join((' ' * n + l if l else l) + '\n' for l in lines)
    pre = (PRELUDE % {'pins': pin_sql()}).rstrip('\n').split('\n')
    return ("DO $probe$\n" + DECLARE_MAIN % {'call': call} + "BEGIN\n"
            "  -- the measurement code runs in a block whose error is recorded (x_err); a timeout is not caught\n"
            "  BEGIN\n" + ind(pre + body(call), 4)
            + "  EXCEPTION WHEN OTHERS THEN\n"
            "    x_err := 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300);\n"
            "    x_ans := x_ans || jsonb_build_object('stages', x_st);\n"
            "  END;\n"
            "  BEGIN\n"
            "    x_fin := (jsonb_build_object('meta', coalesce(x_meta, '{}'::jsonb) || jsonb_build_object('total_s', round(extract(epoch FROM clock_timestamp()) - x_started, 3)),\n"
            "                                 'main_err', x_err) || coalesce(x_ans, '{}'::jsonb))::text;\n"
            "  EXCEPTION WHEN OTHERS THEN\n"
            f"    x_fin := jsonb_build_object('meta', jsonb_build_object('call', '{call}'), 'main_err', 'answer assembly: ' || SQLERRM)::text;\n"
            "  END;\n"
            f"  RAISE EXCEPTION '{MARK} %', x_fin;\n"
            "END\n$probe$;\n")


def probe_text(call):
    fx = ("INSERT INTO pg_temp.t_probe (k, v) VALUES ('t_fx0', extract(epoch FROM clock_timestamp()));\n" + FIXTURE
          + "INSERT INTO pg_temp.t_probe (k, v) VALUES ('t_fx1', extract(epoch FROM clock_timestamp()));\n")
    return head(call) + GUARD + tables_sql() + IMPORTED + FL_HELPERS + fx + main_block(call)


def probe_texts():
    return {c: probe_text(c) for c in CALLS}


# ------------------------------------------------------------------------------------------------ static rules
# tables the call's own text may write (pg_temp tables aside); tables the product functions it calls may write as well
OWN_WRITES = {'auth.users', 'public.users', 'public.organizations', 'public.organization_members', 'public.organization_plans',
              'public.cloud_deals', 'public.cloud_messages', 'public.cloud_message_links', 'public.cloud_message_files', 'public.cloud_blobs'}
PRODUCT_WRITES = {'public.member_addons': 'assign_member_addon (fixture)',
                  'public.cloud_autosave_settings': 'set_my_cloud_autosave, cloud_claim_install (fixture); set_my_cloud_autosave off (f2)',
                  'public.cloud_blob_erase_runs': 'cloud_blob_erase_claim dry run (f0, f2), cloud_blob_erase_scrub dry run (f2)',
                  'public.cloud_todo_feed_head': 'cloud_delete_deal (_cloud_todo_take_seq), set_my_cloud_autosave off (f2)',
                  'public.cloud_todo_history': 'cloud_delete_deal (_cloud_todo_hist), set_my_cloud_autosave off (f2)',
                  'public.cloud_todo_ops': 'set_my_cloud_autosave off (f2)',
                  'public.cloud_removed_installs': 'set_my_cloud_autosave off (f2)',
                  'public.cloud_off_purges': 'set_my_cloud_autosave off (f2)',
                  'public.mcp_call_log': 'set_my_cloud_autosave off -> _mcp_disconnect_all_for (f2): one INSERT',
                  'public.mcp_connections': 'set_my_cloud_autosave off -> _mcp_disconnect_all_for (f2): DELETE keyed to the fixture user, 0 rows expected',
                  'public.mcp_authorization_requests': 'set_my_cloud_autosave off -> _mcp_disconnect_all_for (f2): DELETE keyed to the fixture user, 0 rows expected'}
DB_WRITES = OWN_WRITES | set(PRODUCT_WRITES)
TABLE = r'((?:auth|public|storage|cron|supabase_migrations)\.[a-z_0-9]+)'
FORBIDDEN = P.FORBIDDEN + [r'\bNOTIFY\b', r'\bLISTEN\b', r'\bSAVEPOINT\b', r'\bROLLBACK\s+TO\b']
ANSWER_END = f"  RAISE EXCEPTION '{MARK} %', x_fin;\nEND\n$probe$;"


def own(text):
    """the call's own text without the stored queries ($q$ strings)"""
    return re.sub(r'(\$q\$).*?\1', "''", text, flags=re.S)


def static_problems(text, call):
    bad = []
    o = own(text)
    for p in FORBIDDEN:
        if re.search(p, o, re.I):
            bad.append(f'{call}: forbidden: {p}')
    if re.search(r'\bCOMMIT\b', re.sub(r'ON COMMIT DROP|COMMITTED', '', o)):
        bad.append(f'{call}: COMMIT')
    if not o.rstrip().endswith(ANSWER_END):
        bad.append(f'{call}: the main block does not end in the unconditional answer RAISE')
    mb = o[o.rfind('DO $probe$'):]
    if re.search(r'^\s*RETURN\b', mb, re.M) or o.count('DO $probe$') != 1:
        bad.append(f'{call}: the main block has a RETURN, or there is not exactly one main block')
    first = '\n'.join(o.split('\n')[:9])
    if f"SET LOCAL statement_timeout = '{TIMEOUT}';" not in first or "SET LOCAL lock_timeout = '3s';" not in first \
            or "SET LOCAL idle_in_transaction_session_timeout = '60s';" not in first:
        bad.append(f'{call}: statement_timeout {TIMEOUT} / lock_timeout 3s / idle 60s not set first')
    if re.search(r"set_config\(\s*'session_replication_role'", o, re.I):
        bad.append(f'{call}: session_replication_role set by set_config() (only a SET LOCAL statement in a DO block may set it)')
    for fm in re.finditer(r'CREATE FUNCTION pg_temp\.(\w+)\(.*?\$h\$(.*?)\$h\$;', o, re.S):
        if 'session_replication_role' in fm.group(2):
            bad.append(f'{call}: pg_temp.{fm.group(1)} names session_replication_role inside a function (only the DO blocks may set it)')
    for m in re.finditer(r'(?<!DO )(?<!FOR )\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+(?:ONLY\s+)?([a-z_0-9]+(?:\.[a-z_0-9]+)?)', o, re.I):
        if not (m.group(1) in OWN_WRITES or m.group(1).startswith('pg_temp.')):
            bad.append(f'{call}: writes {m.group(1)}, outside the listed tables')
    for m in re.finditer(r'\b(UPDATE|DELETE\s+FROM)\s+' + TABLE + r'([^;]*);', o, re.I):
        w = re.search(r'\bWHERE\b(.*)$', m.group(3), re.S)
        if not w or 'pg_temp.' not in w.group(1):
            bad.append(f'{call}: an UPDATE/DELETE not keyed to rows of this call: {m.group(0)[:100]!r}')
    # DDL: only temporary tables and pg_temp functions; no GRANT, REVOKE, ALTER, DROP, no other CREATE
    for m in re.finditer(r'\b(CREATE|ALTER|DROP|GRANT|REVOKE|COMMENT\s+ON|SECURITY\s+LABEL)\b\s+(\w+(?:\s+\w+)?)', o, re.I):
        kw, what = m.group(1).upper(), m.group(2)
        if kw == 'CREATE' and (re.match(r'TEMP\s+TABLE\b', what) or o.startswith('CREATE FUNCTION pg_temp.', m.start())):
            continue
        bad.append(f'{call}: DDL: {m.group(0)[:60]!r}')
    if re.search(r'\bstorage\.\w+\s*\(', o):
        bad.append(f'{call}: a storage API call')
    if re.search(r'\bcloud_blob_erase_claim\(\s*false', o, re.I) or re.search(r'\bcloud_blob_erase_scrub\([^)]*,\s*false\s*,', o, re.I):
        bad.append(f'{call}: a live erase claim or scrub (it writes rows of other users)')
    if re.search(r'\bcloud_release_switches\b[^;]*\bSET\b|\bmcp_settings\b[^;]*\bSET\b', o, re.I):
        bad.append(f'{call}: a switch or setting changed')
    bad += role_problems(text, call)
    for k, q in QUERIES.items():
        if text.count(P.dq(q)) != 1 or not STORED_OK.match(q) or re.search(r'\b(INSERT|UPDATE|DELETE|FOR\s+UPDATE|FOR\s+SHARE)\b', q, re.I):
            bad.append(f'{call}: stored query {k} is not one read-only SELECT')
    return bad


def all_static(texts):
    bad = []
    for n, (f, line, b) in DEFS.items():
        if md5(b) != PINS[n]:
            bad.append(f'{n}: pin drifted')
    for c, t in texts.items():
        bad += static_problems(t, c)
    return bad


# ------------------------------------------------------------------------------------------------ judge
def extract_all(text):
    out, errs = {}, []
    parts = [text] + [P.unwrap(line) for line in text.split('\n') if line.strip().startswith('{')]
    seen = set()
    for t in parts:
        i = t.find(MARK + ' {')
        while i >= 0:
            try:
                a, _ = json.JSONDecoder().raw_decode(t[i + len(MARK) + 1:])
                key = json.dumps(a, sort_keys=True)
                if isinstance(a, dict) and key not in seen:
                    seen.add(key)
                    out[(a.get('meta') or {}).get('call', '?')] = a
            except ValueError as e:
                errs.append(f'unreadable answer: {e}')
            i = t.find(MARK + ' {', i + 1)
    if not out and not errs:
        errs.append(f'no {MARK} in the answers')
    return out, errs


fnum = V.fnum
stages = V.stages


def fit(pts):
    e = V.exponent(pts)
    return None if e is None else round(e, 2)


def walk_errors(c, label, d, bad):
    if isinstance(d, dict):
        if 'ok' in d and d.get('ok') is not True and ('err' in d or 'mode' in d):
            bad.append(f"{c} {label}: {d.get('err') or 'not ok'}")
        for k, v in d.items():
            if k not in ('plan', 'value'):
                walk_errors(c, f'{label}.{k}' if label else k, v, bad)


def trap_lines(a):
    t = a.get('trap') or {}
    g, li = t.get('get') or {}, t.get('list') or {}
    shown = (g.get('n') or 0) > 0 or (li.get('n') or 0) > 0
    lines = [f"trap (M25, 25 file rows; read as the wrapper reads, no connection): get shows {g.get('n')} files + files_more {g.get('more')}, "
             f"keys {g.get('keys')}, name lengths {g.get('filename_chars')}, sizes sum {g.get('size_sum')}; list shows {li.get('n')} + {li.get('more')}"]
    lines.append('TRAP CONFIRMED: the readers return file names, types and sizes of rows that exist (gate: version >= 2 only)' if shown
                 else 'TRAP NOT REPRODUCED: no file field in the answers')
    return lines


def removal_lines(a):
    out = []
    for k in ('tomb_file', 'tomb_link', 'tomb_one_of_two', 'fence_shared', 'delete_deal', 'cloud_off', 'scrub_dry'):
        r = a.get(k)
        if not isinstance(r, dict):
            continue
        if k in ('tomb_file', 'tomb_link', 'tomb_one_of_two', 'delete_deal'):
            b, af = ((r.get('before') or {}).get('files') or {}), ((r.get('after') or {}).get('files') or {})
            ans = r.get('answer')
            if isinstance(ans, dict):
                ans_s = ans.get('error') or ((ans.get('results') or [{}])[0] or {}).get('status') or ('ok' if ans.get('ok') else None)
            else:
                ans_s = None if ans is None else str(ans)[:60]
            out.append(f"{k}: answer {ans_s}; files live {b.get('live')} -> {af.get('live')}, removed {af.get('removed')}, "
                       f"removed with name {af.get('removed_with_name')}, with mime {af.get('removed_with_mime')}, with size {af.get('removed_with_size')}, "
                       f"blob set {af.get('blob_set')}; blobs after {r.get('blobs_after')}"
                       + (f"; deal removed {r.get('deal_removed')}, get hidden {r.get('get_after')}, list hidden {r.get('list_after')}" if k == 'delete_deal' else ''))
        elif k == 'fence_shared':
            out.append(f"fence_shared: one blob held by {r.get('shared')} rows; after removing MA {r.get('blobs_after_a')}; after MB too {r.get('blobs_after_b')}")
        elif k == 'cloud_off':
            out.append(f"cloud_off: files {r.get('before_files')} -> {r.get('after_files')}, messages left {r.get('after_messages')}, "
                       f"purge owed {r.get('purge_owed')}, blobs {r.get('blobs_after')}; erase job live {r.get('erase_job_live')}")
        else:
            out.append(f"scrub_dry: {json.dumps(r.get('answer'))[:160]}")
    return out


def breakdown(ans):
    out = []
    for c in CALLS:
        a = ans.get(c)
        if not a:
            continue
        m = a.get('meta') or {}
        out.append(f"== call {c}: total {m.get('total_s')} s; fixture {m.get('fixture_ms')} ms; switches {m.get('switches')}"
                   + (f"; MAIN ERROR {a['main_err']}" if a.get('main_err') else ''))
        if c == 'f0':
            out.append(f"  server {m.get('server_version_num')}; ledger {m.get('ledger')} (max {m.get('ledger_max')}); approval page {m.get('approval_version')}; "
                       f"erase job live {m.get('erase_job_live')}; runs {m.get('erase_runs')}; cron {m.get('cron')}; bucket {m.get('bucket')}")
            out.append(f"  others' rows: {m.get('others')}; roles {m.get('roles')}; mcp_reader in authenticated {m.get('mcp_reader_in_authenticated')}")
            for p_ in m.get('policies') or []:
                out.append(f"  policy {p_.get('table')}.{p_.get('name')} {p_.get('cmd')} {p_.get('roles')}: {p_.get('qual')}")
        for s in stages(a):
            if s.get('skipped'):
                out.append(f"  {s.get('label')}: skipped (predicted {s.get('predicted_ms')} ms)")
                continue
            line = f"  {s.get('label')}: stage {s.get('stage_ms')} ms"
            for k in ('list_fn_x', 'get_fn_x', 'list_q_x', 'list_core_x', 'list_core_x_pg', 'get_q_x', 'get_core_x', 'get_core_x_pg', 'claim_e_x', 'claim_d_x'):
                v = s.get(k)
                if isinstance(v, dict):
                    line += f"; {k} {v.get('exec_ms')} ms/{v.get('hits')} hits"
            for k in ('n_msgs', 'n_wide', 'fenced_fixture', 'claim_ms'):
                if k in s:
                    line += f"; {k} {s.get(k)}"
            out.append(line)
            if c in ('f0', 'f1') and s.get('label') in ('f0', 'N'):
                for k in ('list_q_x', 'list_core_x', 'list_core_x_pg', 'get_q_x', 'get_core_x_pg'):
                    out.append(f"  plan {k}:")
                    out += V.node_lines((s.get(k) or {}).get('plan'), [])
        if c in ('f0', 'f1'):
            out += ['  ' + x for x in trap_lines(a)]
        if c == 'f2':
            out += ['  ' + x for x in removal_lines(a)]
        if c == 'f3':
            fr, ra, rb = a.get('file_rows') or {}, a.get('relations_after') or {}, a.get('relations_before') or {}
            n = fr.get('n') or 0
            if n:
                per = lambda v: round(v * 1000 / n) if isinstance(v, (int, float)) else None
                d = lambda k: (ra.get(k) - rb.get(k)) if isinstance(ra.get(k), (int, float)) and isinstance(rb.get(k), (int, float)) else None
                out.append(f"  per 1,000 file rows: row bytes {per(fr.get('row_bytes_sum'))} (avg {fr.get('row_bytes_avg')}, names {fr.get('name_chars_min')}-"
                           f"{fr.get('name_chars_max')} chars, avg {fr.get('name_chars_avg')}); blob rows {per((a.get('blob_rows') or {}).get('row_bytes_sum'))}; "
                           f"relation growth (can read low: free space reused) files total {per(d('files_total'))}, indexes {per(d('files_indexes'))}, blobs {per(d('blobs_total'))}")
            for t in a.get('toast') or []:
                out.append(f"  TOAST value {t.get('id')}: {t.get('chars')} chars, {t.get('raw_bytes')} raw bytes, stored {t.get('stored_bytes')} bytes")
        if a.get('writes') is not None:
            out.append(f"  tables written (pg_stat_xact): {sorted((a.get('writes') or {}).keys())}")
    out += findings(ans)
    return out


def findings(ans):
    lines = []
    st1 = [s for s in stages(ans.get('f1') or {}) if not s.get('skipped')]
    h = lambda s, k: fnum((s.get(k) or {}).get('hits'))
    t = lambda s, k: fnum((s.get(k) or {}).get('exec_ms'))
    if st1:
        lines.append(f"f1 exponents: list reader hits over messages-with-files {fit([(s.get('n_msgs'), h(s, 'list_fn_x')) for s in st1])} "
                     f"(time {fit([(s.get('n_msgs'), t(s, 'list_fn_x')) for s in st1])}); get reader hits over files on one message "
                     f"{fit([(s.get('n_wide'), h(s, 'get_fn_x')) for s in st1])} (time {fit([(s.get('n_wide'), t(s, 'get_fn_x')) for s in st1])}); "
                     f"get file block as mcp_reader {fit([(s.get('n_wide'), h(s, 'get_core_x')) for s in st1])}, as postgres "
                     f"{fit([(s.get('n_wide'), h(s, 'get_core_x_pg')) for s in st1])} over {len(st1)} sizes")
    st2 = [s for s in stages(ans.get('f2') or {}) if not s.get('skipped')]
    if st2:
        lines.append(f"f2 erase claim (dry) time over fenced fixture blobs {fit([(s.get('fenced_fixture'), fnum(s.get('claim_ms'))) for s in st2])}; "
                     f"live selection (step e) hits {fit([(s.get('fenced_fixture'), h(s, 'claim_e_x')) for s in st2])} over {len(st2)} sizes "
                     f"(both bounded by p_limit {CLAIM_LIMIT})")
    return lines


F2_SCENARIOS = ['tomb_file', 'tomb_link', 'tomb_one_of_two', 'fence_shared', 'delete_deal', 'cloud_off', 'scrub_dry']


def problems(c, a):
    bad = []
    m = a.get('meta') or {}
    if a.get('main_err'):
        bad.append(f"{c}: main block: {a['main_err'][:200]}")
    live = m.get('md5') or {}
    for n, want in PINS.items():
        if live.get(n) != want:
            bad.append(f'{c}: {n} live md5 {live.get(n)} is not the repo body {want} ({DEFS[n][0][:14]}:{DEFS[n][1]})')
    if (m.get('switches') or {}).get('messages_upload') is not True:
        bad.append(f'{c}: messages_upload is off on this database: the readers answer not_entitled, nothing can be measured (record "off"; do not flip it)')
    if a.get('writes') is None:
        bad.append(f'{c}: no write list')
    for t in sorted(set((a.get('writes') or {}).keys()) - DB_WRITES):
        bad.append(f'{c}: wrote {t}, outside the listed tables')
    for s in stages(a):
        if not s.get('skipped'):
            walk_errors(c, s.get('label'), s, bad)
            if fnum(s.get('stage_ms')) is None:
                bad.append(f"{c} {s.get('label')}: no stage_ms (the guard predicts from it)")
    labels = [s.get('label') for s in stages(a)]
    measured = [s for s in stages(a) if not s.get('skipped')]
    if c in ('f0', 'f1'):
        tr = a.get('trap') or {}
        if tr.get('get_ok') is not True or tr.get('list_ok') is not True:
            bad.append(f"{c}: a reader did not answer (get {tr.get('get_err') or tr.get('get_ok')}, list {tr.get('list_err') or tr.get('list_ok')})")
        elif (tr.get('get') or {}).get('n') is None or (tr.get('list') or {}).get('n') is None:
            bad.append(f"{c}: the readers answered without a files list for M25 (answer keys {tr.get('get_answer_keys')})")
    if c == 'f0':
        want = ['f0', 'f0-guard']
        if labels != want:
            bad.append(f'f0: stages {labels}, expected {want}')
        s = measured[0] if measured else {}
        if not ((s.get('list_q_x') or {}).get('plan') or {}).get('plans'):
            bad.append('f0: the kept plan has no child nodes (v_trim recursion)')
        if a.get('added') != F0_ADD[0] * F0_ADD[1]:
            bad.append(f"f0: fl_msgs wrote {a.get('added')} file rows, expected {F0_ADD[0] * F0_ADD[1]}")
        if a.get('fits') is not True:
            bad.append('f0: v_fits did not answer')
        g = [x for x in stages(a) if x.get('label') == 'f0-guard']
        if not g or g[0].get('skipped') or not (g[0].get('list_core_x_pg') or {}).get('ok'):
            bad.append('f0: the stage guard and the read as postgres (f0-guard) did not run')
        if a.get('writes_control') != 1:
            bad.append(f"f0: the write counter control read {a.get('writes_control')}, expected 1 (an undone insert must count)")
        for k in ('tomb_file', 'claim_dry'):
            r = a.get(k) or {}
            if r.get('ok') is not True or not isinstance(r.get('answer'), dict):
                bad.append(f"f0: {k} did not run: {r.get('err') or r.get('answer')}")
        if not (isinstance(a.get('claim_dry'), dict) and isinstance(a['claim_dry'].get('answer'), dict) and 'run_id' in a['claim_dry']['answer']):
            bad.append('f0: the dry erase claim gave no run_id')
    if c in ('f1', 'f2'):
        if labels[:1] != ['N'] or len(labels) != 3:
            bad.append(f'{c}: stages {labels}, expected N, 2N, 4N')
        if len(measured) < 2:
            bad.append(f'{c}: fewer than two sizes measured (no exponent)')
    if c == 'f2':
        for k in F2_SCENARIOS:
            r = a.get(k)
            if not isinstance(r, dict):
                bad.append(f'f2: scenario {k} missing')
            elif r.get('ok') is not True:
                bad.append(f"f2: scenario {k}: {r.get('err') or 'not ok'}")
        for s in measured:
            if s.get('claim_ok') is not True:
                bad.append(f"f2 {s.get('label')}: the dry claim gave no run_id")
    if c == 'f3':
        if (a.get('file_rows') or {}).get('n') != SIZE_ROWS:
            bad.append(f"f3: {(a.get('file_rows') or {}).get('n')} file rows measured, expected {SIZE_ROWS}")
        if len(a.get('toast') or []) != 3:
            bad.append('f3: the three TOAST values are not measured')
    return bad


def judge(text, want=tuple(CALLS)):
    ans, errs = extract_all(text)
    bad = list(errs) if not ans else []
    for c in want:
        if c not in ans:
            bad.append(f'call {c}: no answer')
            continue
        bad += problems(c, ans[c])
    lines = breakdown({c: ans[c] for c in want if c in ans})
    if 'f0' in want and 'f0' in ans:
        p0 = problems('f0', ans['f0'])
        lines.append('f0: structure OK' if not p0 else 'f0: STRUCTURE FAILED: ' + p0[0])
    return lines, bad


# ------------------------------------------------------------------------------------------------ selftest
def planted():
    pins = dict(PINS)
    sw = {'one_computer': True, 'messages_upload': True, 'messages_all': True}
    meta = lambda c: {'call': c, 'md5': pins, 'switches': sw, 'total_s': 6.5, 'fixture_ms': 800, 'setup_ms': 40}
    x = lambda ms, hits, plan=True: dict({'ok': True, 'mode': 'explain', 'wall_ms': ms + 0.1, 'exec_ms': ms, 'hits': hits, 'rows': 1},
                                         **({'plan': {'node': 'Aggregate', 'rows': 1, 'loops': 1, 'hit': hits,
                                                      'plans': [{'node': 'Index Scan', 'rel': 'cloud_message_files', 'rows': 25, 'loops': 1}]}} if plan else {}))
    shows = lambda n, more: {'n': n, 'more': more, 'keys': ['file_id', 'filename', 'mime_type', 'not_saved_reason', 'size_bytes'],
                             'filename_chars': [30] * n, 'mime_set': n, 'size_sum': n * 20000}
    trap = {'list_ok': True, 'get_ok': True, 'list': shows(20, 5), 'get': shows(20, 5), 'list_messages': 7, 'list_bytes': 9000, 'get_bytes': 6000,
            'list_answer_keys': ['about', 'deal_id', 'kind', 'messages', 'messages_hidden', 'page', 'v'],
            'get_answer_keys': ['about', 'files', 'files_more', 'kind', 'message', 'v']}
    reads = lambda k, mult: {'list_fn_x': x(4, 900, False), 'get_fn_x': x(2 * mult, 300 * mult, False), 'list_q_x': x(3, 850),
                             'list_core_x': x(1, 400), 'list_core_x_pg': x(1, 390), 'get_q_x': x(2 * mult, 280 * mult),
                             'get_core_x': x(mult, 200 * mult), 'get_core_x_pg': x(mult, 195 * mult), 'n_msgs': MSG_N * mult, 'n_wide': k}
    writes = {t: {'ins': 1, 'upd': 0, 'del': 0} for t in ['auth.users', 'public.users', 'public.cloud_messages', 'public.cloud_message_files',
                                                           'public.cloud_blobs', 'public.member_addons', 'public.cloud_autosave_settings']}
    f0s = dict(reads(25, 1), label='f0', stage_ms=300)
    f0 = {'meta': dict(meta('f0'), server_version_num=170004, ledger=['20261220150000', '20261220160000', '20261220170000', '20261220180000', '20261220190000'],
                       approval_version=4, erase_job_live=False, policies=[]),
          'main_err': None, 'trap': trap, 'trap_m1': shows(1, 0), 'added': 6, 'fits': True, 'writes_control': 1,
          'tomb_file': {'ok': True, 'answer': {'ok': False, 'error': 'feature_off'}},
          'claim_dry': {'ok': True, 'answer': {'run_id': '0' * 8 + '-0000-0000-0000-' + '0' * 12, 'dry_run': True, 'counts': {}}},
          'stages': [f0s, {'label': 'f0-guard', 'list_core_x_pg': x(1, 390), 'stage_ms': 12}], 'writes': writes}
    f1 = {'meta': meta('f1'), 'main_err': None, 'trap': trap, 'trap_m1': shows(1, 0), 'writes': writes,
          'stages': [dict(reads(WIDE_N * m, m), label=l, stage_ms=400 * m) for l, m in (('N', 1), ('2N', 2), ('4N', 4))]}
    cnt = lambda live, rem, name, blob: {'files': {'rows': live + rem, 'live': live, 'removed': rem, 'filename_set': name, 'blob_set': blob,
                                                   'mime_set': live + rem, 'size_set': live + rem, 'removed_with_mime': rem, 'removed_with_size': rem,
                                                   'removed_with_name': 0}, 'messages': {'rows': 1, 'removed': 0}}
    blobs = lambda asked, fenced: {'asked': asked, 'rows': asked, 'fenced': fenced, 'live': asked - fenced}
    f2 = {'meta': meta('f2'), 'main_err': None, 'writes': writes, 'fenced_others': 3,
          'tomb_file': {'ok': True, 'before': cnt(1, 0, 1, 1), 'answer': {'ok': False, 'error': 'feature_off'}, 'after': cnt(1, 0, 1, 1)},
          'tomb_link': {'ok': True, 'before': cnt(25, 0, 25, 25), 'answer': {'ok': True, 'results': [{'status': 'removed'}]}, 'after': cnt(0, 25, 0, 0),
                        'blobs_before': blobs(25, 0), 'blobs_after': blobs(25, 25), 'get_after': True},
          'tomb_one_of_two': {'ok': True, 'before': cnt(3, 0, 3, 3), 'answer': {'ok': True, 'results': [{'status': 'removed'}]}, 'after': cnt(3, 0, 3, 3),
                              'blobs_after': blobs(3, 0)},
          'fence_shared': {'ok': True, 'shared': 2, 'blobs_before': blobs(1, 0), 'answer_a': {'ok': True}, 'blobs_after_a': blobs(1, 0),
                           'answer_b': {'ok': True}, 'blobs_after_b': blobs(1, 1)},
          'delete_deal': {'ok': True, 'before': cnt(46, 0, 46, 46), 'answer': {'ok': True, 'restorable': True}, 'after': cnt(46, 0, 46, 46),
                          'blobs_after': blobs(46, 0), 'deal_removed': True, 'get_after': True, 'list_after': True},
          'cloud_off': {'ok': True, 'before_files': 51, 'after_files': 0, 'after_messages': 0, 'purge_owed': False, 'blobs_after': blobs(52, 52),
                        'erase_job_live': False, 'answer': {'success': True}},
          'scrub_dry': {'ok': True, 'run': True, 'answer': {'state': 'dry_run'}},
          'stages': [{'label': l, 'stage_ms': 200 * m, 'fenced_fixture': FENCED_N * m, 'claim_ms': 30 * m, 'claim_ok': True, 'claim': {'run_id': 'r'},
                      'claim_e_x': x(10 * m, 500 * m), 'claim_d_x': x(5, 100)} for l, m in (('N', 1), ('2N', 2), ('4N', 4))]}
    f3 = {'meta': meta('f3'), 'main_err': None, 'writes': writes, 'written': SIZE_ROWS,
          'file_rows': {'n': SIZE_ROWS, 'row_bytes_sum': 260000, 'row_bytes_avg': 260.0, 'name_chars_min': 13, 'name_chars_max': 76, 'name_chars_avg': 44.5},
          'blob_rows': {'n': SIZE_ROWS, 'row_bytes_sum': 230000},
          'relations_before': {'files_total': 100000, 'files_indexes': 50000, 'blobs_total': 80000},
          'relations_after': {'files_total': 600000, 'files_indexes': 250000, 'blobs_total': 400000},
          'toast': [{'id': 1, 'chars': TOAST_CHARS, 'raw_bytes': TOAST_CHARS, 'stored_bytes': 2400},
                    {'id': 2, 'chars': TOAST_CHARS, 'raw_bytes': TOAST_CHARS, 'stored_bytes': 120000},
                    {'id': 3, 'chars': TOAST_CHARS, 'raw_bytes': TOAST_CHARS, 'stored_bytes': 60000}]}
    return {'f0': f0, 'f1': f1, 'f2': f2, 'f3': f3}


def wrap_all(answers, sep='\nkt-sql: HTTP 400\n'):
    return sep.join('ERROR: P0001: ' + MARK + ' ' + json.dumps(a) for a in answers.values())


PLANT_RULE = {'set_config of session_replication_role': 'set by set_config()',
              'a harness temp object under a switched role': 'harness temp objects named under a switched role',
              'SET LOCAL session_replication_role inside a helper': 'inside a function'}


def selftest(green_ok=False):
    good = planted()
    mut = P.mutate
    cases = [  # (what, answers, calls judged, expect problems, path proven changed, a line the breakdown must contain)
        ('four good answers', good, None, False, None, 'TRAP CONFIRMED'),
        ('a body differs from the repo (f1 list reader)', mut(good, ['f1', 'meta', 'md5', '_mcp_r_list_deal_messages'], '0' * 32), None, True,
         ['f1', 'meta', 'md5', '_mcp_r_list_deal_messages'], None),
        ('messages_upload off (f0)', mut(good, ['f0', 'meta', 'switches', 'messages_upload'], False), ('f0',), True,
         ['f0', 'meta', 'switches', 'messages_upload'], 'f0: STRUCTURE FAILED'),
        ('f2 turn-off writes mcp_call_log (listed): clean', mut(good, ['f2', 'writes', 'public.mcp_call_log'], {'ins': 1, 'upd': 0, 'del': 0}), None, False,
         ['f2', 'writes', 'public.mcp_call_log'], None),
        ('a write to a table still outside the lists (f2 mcp_tokens)', mut(good, ['f2', 'writes', 'public.mcp_tokens'], {'ins': 1, 'upd': 0, 'del': 0}), None, True,
         ['f2', 'writes', 'public.mcp_tokens'], None),
        ('a write outside the list (f2)', mut(good, ['f2', 'writes', 'public.mcp_settings'], {'ins': 0, 'upd': 1, 'del': 0}), None, True,
         ['f2', 'writes', 'public.mcp_settings'], None),
        ('the write counter control read 0 (f0)', mut(good, ['f0', 'writes_control'], 0), ('f0',), True, ['f0', 'writes_control'], 'f0: STRUCTURE FAILED'),
        ('a main-block error (f2)', mut(good, ['f2', 'main_err'], 'ERROR 42501 permission denied'), None, True, ['f2', 'main_err'], None),
        ('a step errored (f1 2N get core as postgres)', mut(good, ['f1', 'stages', 1, 'get_core_x_pg'], {'ok': False, 'mode': 'explain', 'err': 'ERR 42501 x'}),
         None, True, ['f1', 'stages', 1, 'get_core_x_pg'], None),
        ('f1 4N skipped: a note', mut(good, ['f1', 'stages', 2], {'label': '4N', 'skipped': True, 'predicted_ms': 52000}), None, False,
         ['f1', 'stages', 2], 'skipped'),
        ('f1 2N and 4N skipped: no exponent', mut(mut(good, ['f1', 'stages', 1], {'label': '2N', 'skipped': True, 'predicted_ms': 1}),
                                                  ['f1', 'stages', 2], {'label': '4N', 'skipped': True, 'predicted_ms': 1}), None, True, ['f1', 'stages', 1], None),
        ('a reader not answering (f1 get)', mut(mut(good, ['f1', 'trap', 'get_ok'], False), ['f1', 'trap', 'get_err'], 'ERR 42501'), None, True,
         ['f1', 'trap', 'get_ok'], None),
        ('no files in the answers: trap not reproduced (a finding)', mut(mut(good, ['f1', 'trap', 'get', 'n'], 0), ['f1', 'trap', 'list', 'n'], 0), ('f1',), False,
         ['f1', 'trap', 'get', 'n'], 'TRAP NOT REPRODUCED'),
        ('a scenario missing (f2 fence_shared)', mut(good, ['f2', 'fence_shared'], KeyError), None, True, ['f2', 'fence_shared'], None),
        ('a scenario errored (f2 cloud_off)', mut(good, ['f2', 'cloud_off'], {'ok': False, 'err': 'ERR 23503 fk'}), None, True, ['f2', 'cloud_off'], None),
        ('failing f0: the plan tree', mut(good, ['f0', 'stages', 0, 'list_q_x', 'plan', 'plans'], KeyError), ('f0',), True,
         ['f0', 'stages', 0, 'list_q_x', 'plan', 'plans'], 'f0: STRUCTURE FAILED'),
        ('failing f0: the guard stage skipped', mut(good, ['f0', 'stages', 1], {'label': 'f0-guard', 'skipped': True, 'predicted_ms': 1}), ('f0',), True,
         ['f0', 'stages', 1], 'f0: STRUCTURE FAILED'),
        ('failing f0: no run_id from the dry claim', mut(good, ['f0', 'claim_dry', 'answer'], {'dry_run': True}), ('f0',), True,
         ['f0', 'claim_dry', 'answer'], 'f0: STRUCTURE FAILED'),
        ('only f0 sent, judged as f0', {'f0': good['f0']}, ('f0',), False, None, 'f0: structure OK'),
        ('a missing call (f3)', mut(good, ['f3'], KeyError), None, True, ['f3'], None),
        ('f3 TOAST values missing', mut(good, ['f3', 'toast'], []), None, True, ['f3', 'toast'], None),
        ('a stage without stage_ms (f2 2N)', mut(good, ['f2', 'stages', 1, 'stage_ms'], KeyError), None, True, ['f2', 'stages', 1, 'stage_ms'], None),
    ]
    if green_ok:
        cases[1] = (cases[1][0] + ' (expected green: negative control)',) + cases[1][1:3] + (False,) + cases[1][4:]
    wrong = 0
    for what, ans, want, expect_bad, path, need in cases:
        if path is not None:
            g_, m_ = good, ans
            for p_ in path[:-1]:
                g_ = g_[p_]
                m_ = m_[p_] if (isinstance(m_, dict) and p_ in m_) or (isinstance(m_, list) and isinstance(p_, int) and p_ < len(m_)) else {}
            gk = g_.get(path[-1], '<absent>') if isinstance(g_, dict) else g_[path[-1]]
            mk = m_.get(path[-1], '<absent>') if isinstance(m_, dict) else (m_[path[-1]] if isinstance(m_, list) else '<absent>')
            if gk == mk:
                print(f'BAD {what}: the planted mutation did not apply')
                wrong += 1
                continue
            print(f'MUTATION APPLIED {what}: {path[-1]} {str(gk)[:36]} -> {str(mk)[:36]}')
        lines, probs = judge(wrap_all(ans), want or tuple(CALLS))
        ok = bool(probs) == expect_bad and (need is None or any(need in line for line in lines))
        wrong += 0 if ok else 1
        print(('ok  ' if ok else 'BAD ') + what + (f' (problems: {probs[0][:90]})' if probs else ' (clean)'))
    for what, text in [('no answer', 'kt-sql: HTTP 200'), ('a fixture refusal (no answer)', 'ERROR: P0001: FIXTURE claim computer IA failed: {}')]:
        _, probs = judge(text)
        wrong += 0 if probs else 1
        print(('ok  ' if probs else 'BAD ') + what)
    texts = probe_texts()
    b0 = all_static(texts)
    if b0:
        print('BAD static rules red on the generated calls: ' + '; '.join(b0[:3]))
        wrong += 1
    base = texts['f2']
    tail = f"  RAISE EXCEPTION '{MARK} %', x_fin;"
    helper_end = "  RETURN c;\nEND $h$;\n-- n email messages"
    plants = {
        'a TRUNCATE': (tail, "  TRUNCATE public.cloud_blobs;\n" + tail),
        'a pg_sleep': (tail, "  PERFORM pg_sleep(1);\n" + tail),
        'a dblink': (tail, "  PERFORM dblink('x', 'SELECT 1');\n" + tail),
        'a NOTIFY': (tail, "  NOTIFY fx4275;\n" + tail),
        'a COPY': (tail, "  COPY public.cloud_blobs TO STDOUT;\n" + tail),
        'a COMMIT': (tail, "  COMMIT;\n" + tail),
        'a SAVEPOINT': (tail, "  SAVEPOINT s1;\n" + tail),
        'set_config of session_replication_role': (tail, "  PERFORM set_config('session_replication_role', 'replica', true);\n" + tail),
        'SET LOCAL session_replication_role inside a helper': (helper_end, helper_end.replace('  RETURN c;', "  SET LOCAL session_replication_role = origin;\n  RETURN c;")),
        'a write outside the listed tables': (tail, "  INSERT INTO public.mcp_tokens (id) VALUES (NULL);\n" + tail),
        'a switch flipped': (tail, "  UPDATE public.cloud_release_switches SET messages_upload = true WHERE id AND pg_temp.f('U') IS NOT NULL;\n" + tail),
        'an unkeyed DELETE': (tail, "  DELETE FROM public.cloud_blobs WHERE true;\n" + tail),
        'DDL on a product object': (tail, "  EXECUTE 'x'; CREATE INDEX fx ON public.cloud_blobs (id);\n" + tail),
        'a GRANT': (tail, "  GRANT SELECT ON public.cloud_blobs TO anon;\n" + tail),
        'a storage API call': (tail, "  PERFORM storage.foldername('a/b');\n" + tail),
        'a live erase claim': (CLAIM_DRY, CLAIM_DRY.replace('cloud_blob_erase_claim(true', 'cloud_blob_erase_claim(false')),
        'a RETURN in the main block': (tail, "  RETURN;\n" + tail),
        'the answer RAISE made a NOTICE': (tail, tail.replace('RAISE EXCEPTION', 'RAISE NOTICE')),
        'a harness temp object under a switched role': ("    EXECUTE 'RESET ROLE';  -- nothing of the harness", "    PERFORM pg_temp.fl_ms(t0, t0);\n    EXECUTE 'RESET ROLE';  -- nothing of the harness"),
        'statement_timeout 90s': (f"SET LOCAL statement_timeout = '{TIMEOUT}';", "SET LOCAL statement_timeout = '90s';"),
        'a stored query that writes': (P.dq(QUERIES['claim_e']), P.dq(QUERIES['claim_e'] + ' FOR UPDATE OF b SKIP LOCKED')),
    }
    for name, (old, new) in plants.items():
        n_ = base.count(old)
        if n_ < 1:
            print(f'BAD static {name}: the planted text matches {n_} times')
            wrong += 1
            continue
        planted_text = base.replace(old, new, 1)
        if planted_text == base:
            print(f'BAD static {name}: the plant did not change the text')
            wrong += 1
            continue
        print(f'MUTATION APPLIED static {name}: +{len(new) - len(old)} chars')
        probs = static_problems(planted_text, 'f2')
        want = PLANT_RULE.get(name)
        hit = [p_ for p_ in probs if want in p_] if want else probs
        print(('STATIC RED ' if hit else 'BAD STATIC GREEN ') + f'{name}: ' + (hit[0][:100] if hit else 'its rule did not fire'))
        wrong += 0 if hit else 1
    print(f'calls: {", ".join(CALLS)}; stored queries {len(QUERIES)}; pinned bodies {len(PINS)}')
    print('selftest: ' + ('OK' if not wrong else f'{wrong} misjudged'))
    return 1 if wrong else 0


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'write'
    if cmd == 'write':
        texts = probe_texts()
        for c, t in texts.items():
            with open(os.path.join(REPO, PATHS[c]), 'w', encoding='utf-8') as f:
                f.write(t)
            print(f'wrote {PATHS[c]} ({md5(t)}, {len(t.encode())} bytes)')
        bad = all_static(texts)
        print('\n'.join(bad) if bad else 'static rules: OK')
        return 1 if bad else 0
    if cmd == 'check':
        texts = probe_texts()
        bad = [f'{PATHS[c]} differs from what probe_files.py writes' for c, t in texts.items()
               if not (os.path.exists(os.path.join(REPO, PATHS[c])) and open(os.path.join(REPO, PATHS[c]), encoding='utf-8').read() == t)]
        # its own call files only (probe-4275-*.sql): the folder also holds the PR-1 kit of gen_f1.py, which checks its own
        stale = [p for p in sorted(os.listdir(os.path.join(REPO, REL))) if p.startswith('probe-4275-') and p.endswith('.sql') and f'{REL}/{p}' not in PATHS.values()]
        bad += [f'{REL}/{p}: a file probe_files.py does not write' for p in stale]
        bad += all_static(texts)
        print('\n'.join(bad) if bad else 'files calls match (' + ', '.join(f'{c} {md5(t)}' for c, t in texts.items()) + '); static rules OK')
        return 1 if bad else 0
    if cmd in ('judge', 'summary') and len(argv) >= 3:
        want = tuple(argv[3:]) or tuple(CALLS)
        if any(w not in CALLS for w in want):
            print(__doc__)
            return 2
        lines, probs = judge(open(argv[2], encoding='utf-8').read(), want)
        print('\n'.join(lines))
        if cmd == 'summary':
            return 0 if lines else 1
        print('\n'.join(['PROBLEMS:'] + ['  ' + p for p in probs]) if probs else f"files measurement: {', '.join(want)} complete")
        return 1 if probs else 0
    if cmd == 'selftest':
        return selftest('--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
