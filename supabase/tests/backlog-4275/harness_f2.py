"""BACKLOG-4275 PR-2a: the rolled-back hosted-test calls for migration 20261221110000 (file writes). Imported by gen_f2.py,
which writes and checks them. WRITTEN, NOT SENT: the send list is in README.md.

Each call file is many top-level statements sent as one call (one implicit transaction): statement_timeout 45 s,
lock_timeout 3 s, idle_in_transaction_session_timeout 60 s; the test-database guard of backlog-4271-sw; the fixture (one
invented '@example.test' person U with Keepr Cloud in brokerage O on computer IA, a second licensed person U2 in O2;
deal D1 with messages MA (2 files), MB (2 files), MC (none); deal D2 with message MP (3 files); every file with its own
uploaded blob; one uploaded blob of U2), whose first check refuses unless 20261221100000 is in the ledger,
20261221110000 is not, the five functions and the purge are at their pinned bodies, messages_upload is on and no live
erase run is recent (so "erase job not live" can be shown); then exactly one main block that ends in an unconditional
RAISE EXCEPTION 'F2-ANSWER <json>': nothing persists.

The erase job's live indicator (_cloud_erase_job_live: a recent 'live' row of cloud_blob_erase_runs) is set by a fixture
row this call inserts (id from gen_random_uuid()) and removed by deleting that row: the erase job is never invoked.

The main block (as postgres):
  1. The base, before any unit: the catalogue facts of the five functions, the purge and the trigger.
  2. Per unit, in a subtransaction that undoes itself: part A (the migration as committed, then the unit's statement on
     top; catalogue; the write gate through register and the writer; the writer's rows; the quota; the state answer;
     the inner functions refused to an API role); then, with triggers off (SET LOCAL in this block), the metadata CHECK
     attempts; then part B with triggers on (removal clears the metadata, tombstone kind file, deal delete then purge,
     Keepr Cloud off, a second run refused, the rollback and what it restores).
A unit is skipped (recorded, the judge fails it) once the call has run 38 s.
"""
import difflib
import json
import os
import re

import harness_t1 as H1
import probe_t2 as P
import probe_files as PF

MARK = 'F2-ANSWER'
TIMEOUT = '45s'
SKIP_AFTER_S = 38
FIX_FILES = 2 + 2 + 3          # MA, MB, MP (MC has none)
QUOTA_DEFAULT_BYTES = 5120 * 1048576
CALLS = {  # call -> (units after clean, expected seconds, file); at most 6 units per call
    's0': (['M_grant_authenticated'], '4 to 10', 'harness-4275f2-s0-structure.sql'),
    'c1': (['M_no_files_enabled', 'M_no_files_switch', 'M_no_erase_live', 'M_no_messages_upload', 'M_register_ungated'],
           '8 to 20', 'harness-4275f2-controls-1.sql'),
    'c2': (['M_writer_ungated', 'M_writer_resend_applied', 'M_writer_pending_blob', 'M_writer_fenced_blob', 'M_writer_foreign_blob'],
           '8 to 20', 'harness-4275f2-controls-2.sql'),
    'c3': (['M_writer_removed_deal', 'M_writer_removed_link', 'M_writer_client_size', 'M_inner_granted', 'M_state_quota_null'],
           '8 to 20', 'harness-4275f2-controls-3.sql'),
    'c4': (['M_quota_per_file', 'M_quota_uploaded_only', 'M_quota_same_content_counted', 'M_quota_int4', 'M_quota_removes'],
           '8 to 20', 'harness-4275f2-controls-4.sql'),
    'c5': (['M_quota_strict', 'M_quota_no_pending_cap', 'M_tomb_file_off', 'M_tomb_file_no_owner', 'M_tomb_file_no_clock'],
           '8 to 20', 'harness-4275f2-controls-5.sql'),
    'c6': (['M_meta_when_narrow', 'M_meta_fn_text_only', 'M_meta_check_omitted', 'M_meta_ck_no_filename', 'M_meta_ck_no_mime_type'],
           '8 to 20', 'harness-4275f2-controls-6.sql'),
    'c7': (['M_meta_ck_no_size_bytes', 'M_meta_ck_no_blob_id', 'M_purge_no_fence', 'M_rb_one_char', 'M_reader_names_write'],
           '8 to 20', 'harness-4275f2-controls-7.sql'),
    'c8': (['M_tomb_no_caller'], '3 to 8', 'harness-4275f2-controls-8.sql'),
}
RACE = {'a': 'race-4275f2-a-holds.sql', 'b': 'race-4275f2-b-waits.sql'}


def statements(sql):
    """the top-level statements of a migration or rollback text (comment lines between them dropped): a DO block through
    '$tag$;', a function through the ';' after its closing dollar quote, any other statement through the line ending ';'"""
    out, cur, tag = [], [], None
    for line in sql.split('\n'):
        if tag is None and not cur and (line.startswith('--') or not line.strip()):
            continue
        cur.append(line)
        if len(cur) == 1:
            m = re.match(r'DO (\$\w+\$)\s*$', line)
            if m:
                tag = m.group(1) + ';'
                continue
        if tag is not None:
            if line.strip() == tag:
                out.append('\n'.join(cur))
                cur, tag = [], None
            continue
        joined = '\n'.join(cur)
        if joined.startswith('CREATE OR REPLACE FUNCTION'):
            m = re.search(r'\bAS (\$\w*\$)', joined)
            if not (m and joined.count(m.group(1)) >= 2 and line.rstrip().endswith(';')):
                continue
            out.append(joined)
            cur = []
            continue
        if re.sub(r'\s*/\*[^*]*\*/\s*$', '', line).rstrip().endswith(';'):
            out.append(joined)
            cur = []
    assert not cur and tag is None, ('unterminated statement', cur[:2])
    return out


def head(g, call):
    units = ', '.join(['clean'] + CALLS[call][0])
    return (f"-- (generated by {g.REL}/gen_f2.py; do not hand-edit). Many statements sent as one call (one transaction). Ends in RAISE: nothing persists.\n"
            "-- A call that answers HTTP 200 COMMITTED: stop and report.\n"
            f"-- F2 controls, call {call} (send order s0, c1, c2, c3, c4; stop unless s0 is OK). Expected {CALLS[call][1]} s.\n"
            f"-- Needs: {g.PREV} APPLIED, {g.V} NOT applied, the five functions at their pinned bodies. Test database only.\n"
            f"-- Units: {units}. Migration {g.V} md5 {g.MIG_MD5}.\n"
            f"-- Answer: ERROR P0001 {MARK} <json>; read it with: python3 -I {g.REL}/gen_f2.py judge <saved answers> [s0]\n"
            f"SET LOCAL statement_timeout = '{TIMEOUT}';\n"
            "SET LOCAL lock_timeout = '3s';\n"
            "SET LOCAL idle_in_transaction_session_timeout = '60s';\n"
            "CREATE TEMP TABLE t_probe (k text PRIMARY KEY, v numeric) ON COMMIT DROP;\n"
            "INSERT INTO pg_temp.t_probe (k, v) VALUES ('t_start', extract(epoch FROM clock_timestamp()));\n")


def pick(text, names):
    out = []
    for m in re.finditer(r'((?:--[^\n]*\n)*)CREATE FUNCTION pg_temp\.(\w+)\(.*?\$h\$;\n', text, re.S):
        if m.group(2) in names:
            out.append(m.group(0))
    assert sorted(re.findall(r'CREATE FUNCTION pg_temp\.(\w+)\(', ''.join(out))) == sorted(names), names
    return ''.join(out)


GET_TOOL_SIG = 'public.mcp_get_message(text,bytea,text,text,integer)'


def live_sigs(g):
    return [g.OLD[k][2] for k in g.OLD] + [s for s, _ in g.FN.values()] + [g.PURGE_SIG, GET_TOOL_SIG]


F2_HELPERS = r"""-- F2 helpers (plpgsql; none sets session_replication_role: the main block does, with SET LOCAL statements)
CREATE TEMP TABLE t_f2 (k text PRIMARY KEY, v jsonb) ON COMMIT DROP;
-- the catalogue facts of a function (NULL when absent), as postgres
CREATE FUNCTION pg_temp.f2_fp(sig text) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r jsonb;
BEGIN
  SELECT jsonb_build_object('md5', md5(p.prosrc), 'owner', pg_catalog.pg_get_userbyid(p.proowner), 'secdef', p.prosecdef,
         'vol', p.provolatile::text, 'config', to_jsonb(p.proconfig), 'acl', to_jsonb(p.proacl::text[]),
         'exec', (SELECT jsonb_object_agg(x, has_function_privilege(x, p.oid, 'EXECUTE'))
                    FROM unnest(ARRAY['public', 'anon', 'authenticated', 'service_role', 'mcp_reader', 'postgres']) x))
    INTO r FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(sig);
  RETURN r;
END $h$;
-- the trigger's definition (NULL when absent)
CREATE FUNCTION pg_temp.f2_trig() RETURNS text LANGUAGE plpgsql VOLATILE AS $h$
BEGIN
  RETURN (SELECT pg_catalog.pg_get_triggerdef(t.oid) FROM pg_catalog.pg_trigger t
           WHERE t.tgrelid = pg_catalog.to_regclass('public.cloud_message_files') AND t.tgname = 'cloud_message_files_text_clear');
END $h$;
-- what makes a unit's mutation visible: every body of the migration (and the purge) with its security, the trigger's
-- WHEN, the metadata CHECK, EXECUTE of the two inner functions for authenticated
CREATE FUNCTION pg_temp.f2_live() RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r jsonb;
BEGIN
  SELECT jsonb_object_agg(x.sig, (SELECT coalesce(md5(p.prosrc), '-') || ':' || coalesce(p.prosecdef::text, '-') FROM pg_catalog.pg_proc p
                                   WHERE p.oid = pg_catalog.to_regprocedure(x.sig)))
    INTO r FROM unnest(ARRAY[{{LIVE_SIGS}}]) x(sig);
  RETURN coalesce(r, '{}'::jsonb) || jsonb_build_object(
    'trigger_wide', coalesce(pg_temp.f2_trig() LIKE '%mime_type IS NOT NULL%', false),
    'meta_check', EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conrelid = pg_catalog.to_regclass('public.cloud_message_files')
                          AND k.conname = 'cloud_message_files_removed_meta_ck'),
    'meta_cols', (SELECT jsonb_agg(c ORDER BY c) FROM unnest(ARRAY['blob_id', 'filename', 'mime_type', 'size_bytes']) c
                   WHERE EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conrelid = pg_catalog.to_regclass('public.cloud_message_files')
                                  AND k.conname = 'cloud_message_files_removed_meta_ck' AND pg_catalog.pg_get_constraintdef(k.oid) LIKE '%' || c || ' IS NULL%')),
    'auth_gate', has_function_privilege('authenticated', pg_catalog.to_regprocedure('public._cloud_files_gate(uuid,uuid)'), 'EXECUTE'),
    'auth_quota', has_function_privilege('authenticated', pg_catalog.to_regprocedure('public._cloud_files_quota(uuid,text,bigint)'), 'EXECUTE'));
END $h$;
-- the person's attachments setting, the release switch files_upload (the one shared row: written only inside a unit,
-- which is undone) and the erase job's live indicator (this call's own run row, inserted or deleted)
CREATE FUNCTION pg_temp.f2_inputs(own boolean, sw boolean, live boolean) RETURNS void LANGUAGE plpgsql AS $h$
BEGIN
  UPDATE public.cloud_autosave_settings SET files_enabled = own WHERE user_id = pg_temp.f('U');
  UPDATE public.cloud_release_switches SET files_upload = sw WHERE id;
  IF live THEN
    INSERT INTO public.cloud_blob_erase_runs (id, started_at, ended_at, mode, outcome, scope_step_at)
    VALUES (pg_temp.f('ER'), now(), now(), 'live', 'ok', now()) ON CONFLICT (id) DO NOTHING;
  ELSE
    DELETE FROM public.cloud_blob_erase_runs r WHERE r.id = pg_temp.f('ER');
  END IF;
END $h$;
-- a content hash of this call (64 hex)
CREATE FUNCTION pg_temp.f2_sha(k text) RETURNS text LANGUAGE sql STABLE AS $h$
  SELECT encode(sha256(convert_to('fx4275f2:' || k || ':' || pg_temp.s('RUN'), 'UTF8')), 'hex')
$h$;
-- cloud_register_blob as U from computer IA
CREATE FUNCTION pg_temp.f2_reg(k text, size bigint) RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  RETURN pg_temp.as_user('U', format('SELECT public.cloud_register_blob(%L::uuid, %L::uuid, %L, %s::bigint, %L)',
                                     pg_temp.s('U'), pg_temp.s('IA'), pg_temp.f2_sha(k), size, 'application/pdf'));
END $h$;
-- cloud_upsert_files as U from computer IA on deal d
CREATE FUNCTION pg_temp.f2_put(d text, rows jsonb) RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  RETURN pg_temp.as_user('U', format('SELECT public.cloud_upsert_files(%L::uuid, %L::uuid, %L::uuid, %L::jsonb)',
                                     pg_temp.s('U'), pg_temp.s('IA'), pg_temp.s(d), rows::text));
END $h$;
-- one writer row for message m (attachment local id l; blob sha b or none; extra keys merged)
CREATE FUNCTION pg_temp.f2_row(m text, l text, b text, extra jsonb) RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  RETURN jsonb_strip_nulls(jsonb_build_object('local_id', l, 'content_hash', pg_temp.f2_sha('row:' || l), 'message_channel_kind', 'email',
           'message_local_id', (SELECT mm.local_message_id FROM public.cloud_messages mm WHERE mm.id = pg_temp.f(m)),
           'filename', 'Fx ' || l || '.pdf', 'mime_type', 'application/pdf', 'size_bytes', 1234, 'blob_sha256', b)) || coalesce(extra, '{}'::jsonb);
END $h$;
-- the file rows U holds with local id l on message m: {n, version, blob, mime, size}
CREATE FUNCTION pg_temp.f2_frow(m text, l text) RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  RETURN (SELECT jsonb_build_object('n', count(*), 'version', max(ff.version), 'blob', max(ff.blob_id::text), 'mime', max(ff.mime_type),
                                    'size', max(ff.size_bytes))
            FROM public.cloud_message_files ff WHERE ff.owner_user_id = pg_temp.f('U') AND ff.cloud_message_id = pg_temp.f(m) AND ff.local_attachment_id = l);
END $h$;
-- the statuses (or reasons) of a writer answer, in order
CREATE FUNCTION pg_temp.f2_st(a jsonb) RETURNS text LANGUAGE plpgsql IMMUTABLE AS $h$
BEGIN
  IF a ->> 'ok' IS DISTINCT FROM 'true' THEN RETURN 'refused:' || coalesce(a ->> 'error', a::text); END IF;
  RETURN (SELECT string_agg(coalesce(e ->> 'reason', e ->> 'status'), ',' ORDER BY n) FROM jsonb_array_elements(a -> 'results') WITH ORDINALITY x(e, n));
END $h$;
-- U's blobs and file rows: unfenced blobs (count, bytes), live file rows
CREATE FUNCTION pg_temp.f2_held() RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  RETURN jsonb_build_object(
    'blobs', (SELECT count(*) FROM public.cloud_blobs bb WHERE bb.owner_user_id = pg_temp.f('U') AND bb.purge_requested_at IS NULL),
    'bytes', (SELECT coalesce(sum(bb.size_bytes), 0) FROM public.cloud_blobs bb WHERE bb.owner_user_id = pg_temp.f('U') AND bb.purge_requested_at IS NULL),
    'uploaded_bytes', (SELECT coalesce(sum(bb.size_bytes), 0) FROM public.cloud_blobs bb WHERE bb.owner_user_id = pg_temp.f('U')
                        AND bb.purge_requested_at IS NULL AND bb.uploaded_at IS NOT NULL),
    'files', (SELECT count(*) FROM public.cloud_message_files ff WHERE ff.owner_user_id = pg_temp.f('U') AND ff.removed_at IS NULL));
END $h$;
-- the quota key's override on brokerage O: NULL removes it
CREATE FUNCTION pg_temp.f2_ovr(v text) RETURNS void LANGUAGE plpgsql AS $h$
BEGIN
  UPDATE public.organization_plans op
     SET feature_overrides = CASE WHEN v IS NULL THEN coalesce(op.feature_overrides, '{}'::jsonb) - 'cloud_file_quota_mb'
                                  ELSE coalesce(op.feature_overrides, '{}'::jsonb) || jsonb_build_object('cloud_file_quota_mb', jsonb_build_object('value', v)) END
   WHERE op.organization_id = pg_temp.f('O');
END $h$;
-- an answer without its storage_path and blob_id when it is an object; any other answer (a raised error comes back from
-- call_as as a text, a scalar) unchanged, so a mutant that makes register raise reds the checks instead of the unit
CREATE FUNCTION pg_temp.f2_keys(a jsonb) RETURNS jsonb LANGUAGE plpgsql IMMUTABLE AS $h$
BEGIN
  RETURN CASE WHEN jsonb_typeof(a) = 'object' THEN a - 'storage_path' - 'blob_id' ELSE a END;
END $h$;
-- the gate through register and the writer: open, then each input closed alone
CREATE FUNCTION pg_temp.f2_gate() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE r jsonb := '{}'; c record;
BEGIN
  FOR c IN SELECT * FROM (VALUES ('open', true, true, true, true), ('setting_off', false, true, true, true), ('switch_off', true, false, true, true),
                                 ('erase_not_live', true, true, false, true), ('messages_off', true, true, true, false)) x(k, own, sw, live, msgs) LOOP
    PERFORM pg_temp.f2_inputs(c.own, c.sw, c.live);
    UPDATE public.cloud_release_switches SET messages_upload = c.msgs WHERE id;
    r := r || jsonb_build_object(c.k, jsonb_build_object(
           'register', pg_temp.f2_keys(pg_temp.f2_reg('gate:' || c.k, 1000)),
           'write', pg_temp.f2_st(pg_temp.f2_put('D1', jsonb_build_array(pg_temp.f2_row('MC', 'gate-' || c.k, NULL, NULL))))));
  END LOOP;
  UPDATE public.cloud_release_switches SET messages_upload = true WHERE id;
  PERFORM pg_temp.f2_inputs(true, true, true);
  RETURN r;
END $h$;
-- the writer: one batch sent twice (an own uploaded blob; no blob; a pending blob; U2's blob; a message of another deal;
-- an own uploaded then fenced blob)
CREATE FUNCTION pg_temp.f2_write() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE b jsonb; a1 jsonb; a2 jsonb; up text; upsize bigint; pend text; r jsonb; fr jsonb;
BEGIN
  SELECT bb.sha256, bb.size_bytes INTO up, upsize FROM public.cloud_message_files ff JOIN public.cloud_blobs bb ON bb.id = ff.blob_id
   WHERE ff.cloud_message_id = pg_temp.f('MB') ORDER BY ff.local_attachment_id DESC LIMIT 1;
  r := pg_temp.f2_reg('pending', 2000);
  pend := pg_temp.f2_sha('pending');
  fr := pg_temp.f2_reg('fenced', 3000);
  PERFORM pg_temp.put('FB', (fr ->> 'blob_id')::uuid);
  UPDATE public.cloud_blobs bb SET uploaded_at = now(), purge_requested_at = now() WHERE bb.id = pg_temp.f('FB') AND bb.owner_user_id = pg_temp.f('U');
  b := jsonb_build_array(pg_temp.f2_row('MA', 'w-1', up, NULL),
                         pg_temp.f2_row('MA', 'w-2', NULL, '{"not_saved_reason": "too_large", "text_content": "Fx text", "text_state": "extracted"}'),
                         pg_temp.f2_row('MA', 'w-3', pend, NULL),
                         pg_temp.f2_row('MA', 'w-4', pg_temp.tx('U2SHA'), NULL),
                         pg_temp.f2_row('MP', 'w-5', NULL, NULL),
                         pg_temp.f2_row('MA', 'w-6', pg_temp.f2_sha('fenced'), NULL));
  a1 := pg_temp.f2_put('D1', b);
  r := jsonb_build_object('pending_register', r ->> 'state', 'fenced_register', fr ->> 'state', 'a1', pg_temp.f2_st(a1),
                          'w1', pg_temp.f2_frow('MA', 'w-1'), 'w2', pg_temp.f2_frow('MA', 'w-2'), 'w3', pg_temp.f2_frow('MA', 'w-3'),
                          'w4', pg_temp.f2_frow('MA', 'w-4'), 'w6', pg_temp.f2_frow('MA', 'w-6'),
                          'w1_size_is_blob', (pg_temp.f2_frow('MA', 'w-1') ->> 'size')::bigint = upsize AND upsize <> 1234,
                          'w1_blob_is_up', (SELECT bb.sha256 = up FROM public.cloud_message_files ff JOIN public.cloud_blobs bb ON bb.id = ff.blob_id
                                             WHERE ff.cloud_message_id = pg_temp.f('MA') AND ff.local_attachment_id = 'w-1'));
  a2 := pg_temp.f2_put('D1', b);
  RETURN r || jsonb_build_object('a2', pg_temp.f2_st(a2), 'w1_after', pg_temp.f2_frow('MA', 'w-1'), 'w2_after', pg_temp.f2_frow('MA', 'w-2'),
                                 'ma_rows', (SELECT count(*) FROM public.cloud_message_files ff WHERE ff.cloud_message_id = pg_temp.f('MA')));
END $h$;
-- writes refused on a soft-deleted deal (not_found) and through a removed link (parent_missing); undone
CREATE FUNCTION pg_temp.f2_dead() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE r jsonb := '{}';
BEGIN
  BEGIN
    r := r || jsonb_build_object('delete', pg_temp.as_user('U', format('SELECT public.cloud_delete_deal(%L::uuid, %L::uuid)', pg_temp.s('U'), pg_temp.s('D2'))) ->> 'ok');
    r := r || jsonb_build_object('deleted_deal', pg_temp.f2_st(pg_temp.f2_put('D2', jsonb_build_array(pg_temp.f2_row('MP', 'dead-1', NULL, NULL)))),
                                 'deleted_deal_rows', pg_temp.f2_frow('MP', 'dead-1') ->> 'n');
    UPDATE public.cloud_message_links l SET removed_at = now() WHERE l.cloud_message_id = pg_temp.f('MC') AND l.owner_user_id = pg_temp.f('U');
    r := r || jsonb_build_object('removed_link', pg_temp.f2_st(pg_temp.f2_put('D1', jsonb_build_array(pg_temp.f2_row('MC', 'dead-2', NULL, NULL)))),
                                 'removed_link_rows', pg_temp.f2_frow('MC', 'dead-2') ->> 'n');
    RAISE EXCEPTION USING ERRCODE = 'MC000', MESSAGE = 'f2 dead done';
  EXCEPTION WHEN SQLSTATE 'MC000' THEN NULL;
            WHEN OTHERS THEN r := r || jsonb_build_object('err', 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200));
  END;
  RETURN r;
END $h$;
-- the quota: each block undone. Default limit; a 1 MB limit (total, pending counted, same content adds nothing); a 0 MB
-- limit (refuses, keeps everything)
CREATE FUNCTION pg_temp.f2_quota() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE r jsonb := '{}'; h0 jsonb; room bigint; p0 bigint; ok boolean := true; i integer;
BEGIN
  PERFORM pg_temp.f2_inputs(true, true, true);
  BEGIN
    r := r || jsonb_build_object('default_50mb', pg_temp.f2_reg('q:big', 52428800) ->> 'state');
    RAISE EXCEPTION USING ERRCODE = 'MC000', MESSAGE = 'f2 quota 1 done';
  EXCEPTION WHEN SQLSTATE 'MC000' THEN NULL;
            WHEN OTHERS THEN r := r || jsonb_build_object('err1', 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200));
  END;
  BEGIN
    PERFORM pg_temp.f2_ovr('1');
    r := r || jsonb_build_object('held_before', pg_temp.f2_held());
    r := r || jsonb_build_object('a_400k', pg_temp.f2_reg('q:a', 400000) ->> 'state');
    r := r || jsonb_build_object('b_600k', coalesce(pg_temp.f2_reg('q:b', 600000) ->> 'error', 'accepted'));
    r := r || jsonb_build_object('c_500k', pg_temp.f2_reg('q:c', 500000) ->> 'state');
    r := r || jsonb_build_object('a_again', coalesce(pg_temp.f2_reg('q:a', 400000) ->> 'state', 'refused'),
                                 'held_after', pg_temp.f2_held());
    -- the exact edge: room = limit - counted; one byte more is refused, exactly the room is taken
    room := 1048576 - (pg_temp.f2_held() ->> 'bytes')::bigint;
    r := r || jsonb_build_object('room', room, 'edge_plus_1', coalesce(pg_temp.f2_reg('q:edge+1', room + 1) ->> 'error', 'accepted'));
    r := r || jsonb_build_object('edge_equal', coalesce(pg_temp.f2_reg('q:edge', room) ->> 'state', 'refused'));
    RAISE EXCEPTION USING ERRCODE = 'MC000', MESSAGE = 'f2 quota 2 done';
  EXCEPTION WHEN SQLSTATE 'MC000' THEN NULL;
            WHEN OTHERS THEN r := r || jsonb_build_object('err2', 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200));
  END;
  BEGIN
    PERFORM pg_temp.f2_ovr('0');
    h0 := pg_temp.f2_held();
    r := r || jsonb_build_object('zero', coalesce(pg_temp.f2_reg('q:k', 1000) ->> 'error', 'accepted'),
                                 'zero_kept', pg_temp.f2_held() = h0,
                                 'zero_state_over', pg_temp.as_user('U', 'SELECT public.get_my_cloud_autosave_state()') -> 'storage' -> 'over_quota');
    RAISE EXCEPTION USING ERRCODE = 'MC000', MESSAGE = 'f2 quota 3 done';
  EXCEPTION WHEN SQLSTATE 'MC000' THEN NULL;
            WHEN OTHERS THEN r := r || jsonb_build_object('err3', 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200));
  END;
  -- the pending cap: up to 40 pending blobs (registered, not confirmed, not fenced) are taken; the 41st is refused; a
  -- content already held is still answered
  BEGIN
    p0 := (SELECT count(*) FROM public.cloud_blobs bb WHERE bb.owner_user_id = pg_temp.f('U') AND bb.uploaded_at IS NULL AND bb.purge_requested_at IS NULL);
    FOR i IN 1 .. (40 - p0) LOOP
      ok := ok AND (pg_temp.f2_reg('cap:' || i, 1) ->> 'state') IS NOT DISTINCT FROM 'new';
    END LOOP;
    r := r || jsonb_build_object('cap_p0', p0, 'cap_filled', ok,
                                 'cap_pending', (SELECT count(*) FROM public.cloud_blobs bb WHERE bb.owner_user_id = pg_temp.f('U') AND bb.uploaded_at IS NULL AND bb.purge_requested_at IS NULL));
    r := r || jsonb_build_object('cap_41', coalesce(pg_temp.f2_reg('cap:41', 1) ->> 'error', 'accepted'),
                                 'cap_same', coalesce(pg_temp.f2_reg('cap:1', 1) ->> 'state', 'refused'));
    RAISE EXCEPTION USING ERRCODE = 'MC000', MESSAGE = 'f2 quota 4 done';
  EXCEPTION WHEN SQLSTATE 'MC000' THEN NULL;
            WHEN OTHERS THEN r := r || jsonb_build_object('err4', 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200));
  END;
  RETURN r;
END $h$;
-- the state answer's storage keys, with the figures counted here independently
CREATE FUNCTION pg_temp.f2_state() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE st jsonb; h jsonb := pg_temp.f2_held();
BEGIN
  st := pg_temp.as_user('U', 'SELECT public.get_my_cloud_autosave_state()');
  RETURN jsonb_build_object('storage', st -> 'storage', 'counted_here', h -> 'bytes', 'uploaded_here', h -> 'uploaded_bytes');
END $h$;
-- the two inner functions called directly as authenticated (U's own id)
CREATE FUNCTION pg_temp.f2_inner() RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  RETURN jsonb_build_object(
    'gate', left(pg_temp.call_as(pg_temp.f('U'), format('SELECT to_jsonb(public._cloud_files_gate(%L::uuid, %L::uuid))', pg_temp.s('U'), pg_temp.s('IA')), 'authenticated'), 9),
    'quota', left(pg_temp.call_as(pg_temp.f('U'), format('SELECT public._cloud_files_quota(%L::uuid, NULL::text, 0::bigint)', pg_temp.s('U')), 'authenticated'), 9));
END $h$;
-- the metadata CHECK with triggers off (the main block has set session_replication_role = replica): a removed row that
-- names a type, and a live row removed without clearing its type; each attempt's SQLSTATE and constraint; undone
CREATE FUNCTION pg_temp.f2_meta_off() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE r jsonb := '{}'; st text; cn text; c record;
BEGIN
  BEGIN
    BEGIN
      INSERT INTO public.cloud_message_files (owner_user_id, cloud_message_id, local_attachment_id, filename, mime_type, size_bytes, content_hash, removed_at)
      VALUES (pg_temp.f('U'), pg_temp.f('MC'), 'fx4275f2-off-ins', NULL, 'application/pdf', 10, pg_temp.f2_sha('off-ins'), now());
      r := r || jsonb_build_object('insert_removed', 'stored');
    EXCEPTION WHEN OTHERS THEN
      GET STACKED DIAGNOSTICS st = RETURNED_SQLSTATE, cn = CONSTRAINT_NAME;
      r := r || jsonb_build_object('insert_removed', st || ' ' || coalesce(nullif(cn, ''), '-'));
    END;
    FOR c IN SELECT * FROM (VALUES ('only_filename', 'Fx only.pdf', NULL, NULL, NULL), ('only_mime_type', NULL, 'application/pdf', NULL, NULL),
                                   ('only_size_bytes', NULL, NULL, 10, NULL), ('only_blob_id', NULL, NULL, NULL, gen_random_uuid())) x(k, fn, mt, sz, bl) LOOP
      BEGIN
        INSERT INTO public.cloud_message_files (owner_user_id, cloud_message_id, local_attachment_id, filename, mime_type, size_bytes, blob_id, content_hash, removed_at)
        VALUES (pg_temp.f('U'), pg_temp.f('MC'), 'fx4275f2-' || c.k, c.fn, c.mt, c.sz::bigint, c.bl, pg_temp.f2_sha(c.k), now());
        r := r || jsonb_build_object(c.k, 'stored');
      EXCEPTION WHEN OTHERS THEN
        GET STACKED DIAGNOSTICS st = RETURNED_SQLSTATE, cn = CONSTRAINT_NAME;
        r := r || jsonb_build_object(c.k, st || ' ' || coalesce(nullif(cn, ''), '-'));
      END;
    END LOOP;
    BEGIN
      UPDATE public.cloud_message_files f SET removed_at = now(), filename = NULL, blob_id = NULL
       WHERE f.id = (SELECT x.id FROM public.cloud_message_files x WHERE x.cloud_message_id = pg_temp.f('MB') ORDER BY x.local_attachment_id LIMIT 1)
         AND f.owner_user_id = pg_temp.f('U');
      r := r || jsonb_build_object('update_removed', 'stored');
    EXCEPTION WHEN OTHERS THEN
      GET STACKED DIAGNOSTICS st = RETURNED_SQLSTATE, cn = CONSTRAINT_NAME;
      r := r || jsonb_build_object('update_removed', st || ' ' || coalesce(nullif(cn, ''), '-'));
    END;
    RAISE EXCEPTION USING ERRCODE = 'MC000', MESSAGE = 'f2 meta off done';
  EXCEPTION
    WHEN SQLSTATE 'MC000' THEN NULL;
    WHEN OTHERS THEN r := r || jsonb_build_object('err', 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200));
  END;
  RETURN r;
END $h$;
-- removal clears the metadata (triggers on): a remover's UPDATE on a row with text and on one without; removing MA's
-- link (the orphan rule); undone
CREATE FUNCTION pg_temp.f2_meta_on() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE r jsonb := '{}'; f1 uuid; f2 uuid; lk uuid;
BEGIN
  BEGIN
    SELECT x.id INTO f1 FROM public.cloud_message_files x WHERE x.cloud_message_id = pg_temp.f('MB') ORDER BY x.local_attachment_id LIMIT 1;
    SELECT x.id INTO f2 FROM public.cloud_message_files x WHERE x.cloud_message_id = pg_temp.f('MB') ORDER BY x.local_attachment_id DESC LIMIT 1;
    PERFORM pg_temp.put('MF1', f1);
    PERFORM pg_temp.put('MF2', f2);
    UPDATE public.cloud_message_files f SET text_content = 'Fx text', text_state = 'extracted' WHERE f.id = pg_temp.f('MF1');
    BEGIN
      UPDATE public.cloud_message_files f SET removed_at = now(), version = f.version + 1, filename = NULL, blob_id = NULL
       WHERE f.id IN (pg_temp.f('MF1'), pg_temp.f('MF2'));
      r := r || jsonb_build_object('update', 'stored');
    EXCEPTION WHEN OTHERS THEN r := r || jsonb_build_object('update', 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 120));
    END;
    r := r || jsonb_build_object('mb', (pg_temp.fl_counts(pg_temp.f('U'), ARRAY[pg_temp.f('MB')]) -> 'files')
                                       || jsonb_build_object('text_left', (SELECT count(x.text_content) FROM public.cloud_message_files x
                                                                           WHERE x.cloud_message_id = pg_temp.f('MB'))));
    lk := (SELECT l.id FROM public.cloud_message_links l WHERE l.cloud_message_id = pg_temp.f('MA'));
    r := r || jsonb_build_object('tomb_message', pg_temp.as_user('U', format('SELECT public.cloud_tombstone(%L::uuid, %L::uuid, %L, ARRAY[%L::uuid])',
            pg_temp.s('U'), pg_temp.s('IA'), 'message', lk)) ->> 'ok');
    r := r || jsonb_build_object('ma', pg_temp.fl_counts(pg_temp.f('U'), ARRAY[pg_temp.f('MA')]) -> 'files');
    RAISE EXCEPTION USING ERRCODE = 'MC000', MESSAGE = 'f2 meta on done';
  EXCEPTION
    WHEN SQLSTATE 'MC000' THEN NULL;
    WHEN OTHERS THEN r := r || jsonb_build_object('err', 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200));
  END;
  RETURN r;
END $h$;
-- tombstone kind file with every attachments input closed: one of MB's files and an unknown id; then again; undone
CREATE FUNCTION pg_temp.f2_tomb() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE r jsonb := '{}'; q text; b uuid; b2 uuid; t0 timestamptz;
BEGIN
  BEGIN
    PERFORM pg_temp.f2_inputs(false, false, false);
    t0 := (SELECT d.last_synced_at FROM public.cloud_deals d WHERE d.id = pg_temp.f('D1'));
    b2 := (SELECT x.blob_id FROM public.cloud_message_files x WHERE x.id = pg_temp.f('FU2'));
    PERFORM pg_temp.put('TF', (SELECT x.id FROM public.cloud_message_files x WHERE x.cloud_message_id = pg_temp.f('MB') ORDER BY x.local_attachment_id LIMIT 1));
    b := (SELECT x.blob_id FROM public.cloud_message_files x WHERE x.id = pg_temp.f('TF'));
    q := format('SELECT public.cloud_tombstone(%L::uuid, %L::uuid, %L, ARRAY[%L::uuid, %L::uuid, %L::uuid])', pg_temp.s('U'), pg_temp.s('IA'), 'file',
                pg_temp.s('TF'), pg_temp.s('FU2'), gen_random_uuid());
    r := jsonb_build_object('first', pg_temp.f2_st(pg_temp.as_user('U', q)));
    r := r || jsonb_build_object('clock_moved', (SELECT d.last_synced_at IS NOT NULL AND (t0 IS NULL OR d.last_synced_at > t0) FROM public.cloud_deals d WHERE d.id = pg_temp.f('D1')),
                            'other_row', (SELECT jsonb_build_object('removed', x.removed_at IS NOT NULL, 'name_kept', x.filename IS NOT NULL, 'blob_kept', x.blob_id IS NOT NULL)
                                          FROM public.cloud_message_files x WHERE x.id = pg_temp.f('FU2')),
                            'other_blob', pg_temp.fl_blobs(ARRAY[b2]));
    r := r || jsonb_build_object('second', pg_temp.f2_st(pg_temp.as_user('U', q)));
    r := r || jsonb_build_object('row', (SELECT jsonb_build_object('removed', x.removed_at IS NOT NULL, 'name', x.filename, 'mime', x.mime_type, 'size', x.size_bytes,
                                                              'blob', x.blob_id) FROM public.cloud_message_files x WHERE x.id = pg_temp.f('TF')),
                            'blob', pg_temp.fl_blobs(ARRAY[b]));
    RAISE EXCEPTION USING ERRCODE = 'MC000', MESSAGE = 'f2 tomb done';
  EXCEPTION
    WHEN SQLSTATE 'MC000' THEN NULL;
    WHEN OTHERS THEN r := r || jsonb_build_object('err', 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200));
  END;
  RETURN r;
END $h$;
-- deal D2 deleted (soft: files and blobs kept), then deleted for good (the purge: file rows gone, blobs fenced); undone
CREATE FUNCTION pg_temp.f2_purge() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE r jsonb := '{}'; bids uuid[];
BEGIN
  BEGIN
    bids := (SELECT array_agg(x.blob_id) FROM public.cloud_message_files x WHERE x.cloud_message_id = pg_temp.f('MP'));
    r := jsonb_build_object('delete', pg_temp.as_user('U', format('SELECT public.cloud_delete_deal(%L::uuid, %L::uuid)', pg_temp.s('U'), pg_temp.s('D2'))) ->> 'ok');
    r := r || jsonb_build_object('after_delete', jsonb_build_object(
           'files', (SELECT count(*) FROM public.cloud_message_files x WHERE x.cloud_message_id = pg_temp.f('MP') AND x.removed_at IS NULL),
           'blobs', pg_temp.fl_blobs(bids)));
    r := r || jsonb_build_object('purge', pg_temp.as_user('U', format('SELECT public.cloud_purge_deal_now(%L::uuid, %L::uuid)', pg_temp.s('U'), pg_temp.s('D2'))) ->> 'status');
    r := r || jsonb_build_object('after_purge', jsonb_build_object(
           'files', (SELECT count(*) FROM public.cloud_message_files x WHERE x.cloud_message_id = pg_temp.f('MP')),
           'blobs', pg_temp.fl_blobs(bids)));
    RAISE EXCEPTION USING ERRCODE = 'MC000', MESSAGE = 'f2 purge done';
  EXCEPTION
    WHEN SQLSTATE 'MC000' THEN NULL;
    WHEN OTHERS THEN r := r || jsonb_build_object('err', 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200));
  END;
  RETURN r;
END $h$;
-- Keepr Cloud turned off by U: every file row gone, every blob fenced; undone
CREATE FUNCTION pg_temp.f2_off() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE r jsonb := '{}';
BEGIN
  BEGIN
    r := jsonb_build_object('answer', pg_temp.as_user('U', format('SELECT public.set_my_cloud_autosave(%L::uuid, false, NULL::integer, %L::uuid)',
                                                                  pg_temp.s('U'), pg_temp.s('IA'))) ->> 'success');
    -- read in a later statement: a statement's own subqueries do not see what the functions it calls wrote
    r := r || jsonb_build_object('files', (SELECT count(*) FROM public.cloud_message_files x WHERE x.owner_user_id = pg_temp.f('U')),
                                 'unfenced', (SELECT count(*) FROM public.cloud_blobs x WHERE x.owner_user_id = pg_temp.f('U') AND x.purge_requested_at IS NULL));
    RAISE EXCEPTION USING ERRCODE = 'MC000', MESSAGE = 'f2 off done';
  EXCEPTION
    WHEN SQLSTATE 'MC000' THEN NULL;
    WHEN OTHERS THEN r := r || jsonb_build_object('err', 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200));
  END;
  RETURN r;
END $h$;
-- the AI-app read path reaches no write: functions owned by mcp_reader, or named mcp_ / _mcp_, whose body names a write
-- function (catalog read over prosrc)
CREATE FUNCTION pg_temp.f2_read_path() RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  RETURN coalesce((SELECT jsonb_agg(p.proname::text ORDER BY p.proname) FROM pg_catalog.pg_proc p
                    WHERE p.pronamespace = 'public'::regnamespace
                      AND (p.proowner = (SELECT r.oid FROM pg_catalog.pg_roles r WHERE r.rolname = 'mcp_reader') OR p.proname ~ '^_?mcp_')
                      AND p.prosrc ~ '{{WRITE_RE}}'), '[]'::jsonb);
END $h$;
-- the four functions called with no signed-in person: as postgres with no request claims, and as mcp_reader (the
-- readers' owner) with no person in the claims; each answer, and U's rows before and after
CREATE FUNCTION pg_temp.f2_noauth() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE r jsonb := '{}'; q record; a text; h0 jsonb; c0 bigint;
BEGIN
  h0 := pg_temp.f2_held();
  c0 := (SELECT count(*) FROM public.cloud_message_files x WHERE x.owner_user_id = pg_temp.f('U'));
  FOR q IN SELECT * FROM (VALUES
      ('register', format('SELECT public.cloud_register_blob(%L::uuid, %L::uuid, %L, 1000::bigint, %L)', pg_temp.s('U'), pg_temp.s('IA'), pg_temp.f2_sha('noauth'), 'application/pdf')),
      ('writer', format('SELECT public.cloud_upsert_files(%L::uuid, %L::uuid, %L::uuid, %L::jsonb)', pg_temp.s('U'), pg_temp.s('IA'), pg_temp.s('D1'),
                        jsonb_build_array(pg_temp.f2_row('MC', 'noauth-1', NULL, NULL))::text)),
      ('tombstone', format('SELECT public.cloud_tombstone(%L::uuid, %L::uuid, %L, ARRAY[%L::uuid])', pg_temp.s('U'), pg_temp.s('IA'), 'file',
                           (SELECT x.id FROM public.cloud_message_files x WHERE x.cloud_message_id = pg_temp.f('MB') ORDER BY x.local_attachment_id LIMIT 1))),
      ('state', 'SELECT public.get_my_cloud_autosave_state()')) x(k, sql) LOOP
    PERFORM pg_temp.claims(NULL);
    BEGIN
      EXECUTE q.sql INTO a;
      a := coalesce(a, 'null');
    EXCEPTION WHEN OTHERS THEN
      a := 'ERR ' || SQLSTATE;
    END;
    r := r || jsonb_build_object(q.k || '_postgres', a);
    a := pg_temp.call_as(NULL, q.sql, 'mcp_reader');
    r := r || jsonb_build_object(q.k || '_mcp_reader', CASE WHEN a LIKE 'ERR %' THEN left(a, 9) ELSE a END);
  END LOOP;
  RETURN r || jsonb_build_object('held_same', pg_temp.f2_held() = h0,
                                 'rows_same', (SELECT count(*) FROM public.cloud_message_files x WHERE x.owner_user_id = pg_temp.f('U')) = c0);
END $h$;
-- is version v in the ledger
CREATE FUNCTION pg_temp.f2_ledger(v text) RETURNS boolean LANGUAGE plpgsql VOLATILE AS $h$
BEGIN
  RETURN EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = v);
END $h$;
"""


def helpers(g):
    live = ', '.join(f"'{s}'" for s in live_sigs(g))
    write_re = '\\m(' + '|'.join(g.WRITE_FNS) + ')\\M'
    return ("-- harness helpers (temporary objects; dropped with the transaction)\n"
            "CREATE TEMP TABLE t_fx (k text PRIMARY KEY, v uuid) ON COMMIT DROP;\n"
            "CREATE TEMP TABLE t_tx (k text PRIMARY KEY, v text) ON COMMIT DROP;\n"
            + pick(H1.HELPERS, ['f', 's', 'put', 'tx', 'put_tx', 'j', 'pass', 'claims', 'api_claims', 'call_as', 'as_user', 'run', 'fx_check'])
            + pick(PF.FL_HELPERS, ['fl_ms', 'fl_h', 'fl_name', 'fl_files', 'fl_msgs', 'fl_link', 'fl_blobs', 'fl_counts', 'fl_writes'])
            + F2_HELPERS.replace('{{LIVE_SIGS}}', live).replace('{{WRITE_RE}}', write_re))


# ------------------------------------------------------------------------------------------------ fixture
FIXTURE = r"""DO $fx$
DECLARE r jsonb;
BEGIN
  PERFORM pg_temp.put('RUN', gen_random_uuid());
  PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY['U', 'U2', 'O', 'O2', 'IA', 'D1', 'D2', 'ER', 'B2']) x;
  {{PRE}}
  -- DIRECT (GoTrue, the portal and billing write these): two people, two brokerages, memberships, plans; triggers off
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  SELECT pg_temp.f(u), 'fx4275f2-' || left(pg_temp.s('RUN'), 8) || '-' || lower(u) || '@example.test', 'authenticated', 'authenticated',
         '00000000-0000-0000-0000-000000000000', '{"provider":"email"}', '{}', now(), now()
    FROM unnest(ARRAY['U', 'U2']) u;
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  SELECT pg_temp.f(u), 'fx4275f2-' || left(pg_temp.s('RUN'), 8) || '-' || lower(u) || '@example.test', 'email', pg_temp.s(u), 'Fixture 4275 ' || u
    FROM unnest(ARRAY['U', 'U2']) u ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug)
  SELECT pg_temp.f(o), 'Fixture 4275 ' || o, 'fx4275f2-' || lower(o) || '-' || left(pg_temp.s('RUN'), 12)
    FROM unnest(ARRAY['O', 'O2']) o;
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status)
  VALUES (gen_random_uuid(), pg_temp.f('O'), pg_temp.f('U'), 'agent', 'active'),
         (gen_random_uuid(), pg_temp.f('O2'), pg_temp.f('U2'), 'agent', 'active');
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  SELECT pg_temp.f(o), (SELECT p.id FROM public.plans p WHERE p.tier = 'team' ORDER BY p.sort_order, p.name LIMIT 1),
         '{"cloud_autosave_assignable":{"enabled":true}}'
    FROM unnest(ARRAY['O', 'O2']) o;
  SET LOCAL session_replication_role = origin;
  -- Keepr Cloud through the product functions: both assigned (service_role); U turns it on and claims computer IA
  r := pg_temp.j(pg_temp.call_as(NULL, format('SELECT to_jsonb(public.assign_member_addon(%L::uuid, %L::uuid, %L, true, NULL::timestamptz))',
         pg_temp.s('O'), pg_temp.s('U'), 'cloud_autosave'), 'service_role'));
  PERFORM pg_temp.fx_check('assign Keepr Cloud U', r ->> 'state' = 'assigned', r::text);
  r := pg_temp.j(pg_temp.call_as(NULL, format('SELECT to_jsonb(public.assign_member_addon(%L::uuid, %L::uuid, %L, true, NULL::timestamptz))',
         pg_temp.s('O2'), pg_temp.s('U2'), 'cloud_autosave'), 'service_role'));
  PERFORM pg_temp.fx_check('assign Keepr Cloud U2', r ->> 'state' = 'assigned', r::text);
  r := pg_temp.as_user('U', format('SELECT public.set_my_cloud_autosave(%L::uuid, true, %s, NULL::uuid)', pg_temp.s('U'),
                       (SELECT public._cloud_autosave_current_notice_version())));
  PERFORM pg_temp.fx_check('turn Keepr Cloud on', r ->> 'success' = 'true', r::text);
  r := pg_temp.as_user('U', format('SELECT public.cloud_claim_install(%L::uuid, %L::uuid, false)', pg_temp.s('U'), pg_temp.s('IA')));
  PERFORM pg_temp.fx_check('claim computer IA', r ->> 'ok' = 'true', r::text);
  -- DIRECT, triggers off (written as no writer stored them before this migration): deals D1, D2 of IA; on D1 messages MA,
  -- MB (2 files each), MC (none); on D2 message MP (3 files); each file with its own uploaded blob; one uploaded blob of U2
  SET LOCAL session_replication_role = replica;
  INSERT INTO public.cloud_deals (id, owner_user_id, source_install_id, local_transaction_id, property_address, content_hash, is_confirmed)
  SELECT pg_temp.f(d), pg_temp.f('U'), pg_temp.f('IA'), 'fx4275f2-' || lower(d), 'Fx 4275 ' || d || ' Lane', pg_temp.fl_h(d || ':' || pg_temp.s('RUN')), true
    FROM unnest(ARRAY['D1', 'D2']) d;
  PERFORM pg_temp.put('MA', (pg_temp.fl_msgs(pg_temp.f('U'), pg_temp.f('IA'), pg_temp.f('D1'), 1, 2, 'ma'))[1]);
  PERFORM pg_temp.put('MB', (pg_temp.fl_msgs(pg_temp.f('U'), pg_temp.f('IA'), pg_temp.f('D1'), 1, 2, 'mb'))[1]);
  PERFORM pg_temp.put('MC', (pg_temp.fl_msgs(pg_temp.f('U'), pg_temp.f('IA'), pg_temp.f('D1'), 1, 0, 'mc'))[1]);
  PERFORM pg_temp.put('MP', (pg_temp.fl_msgs(pg_temp.f('U'), pg_temp.f('IA'), pg_temp.f('D2'), 1, 3, 'mp'))[1]);
  -- U2's own message with one file and its blob (same computer id as U's, so only the owner predicate keeps it out)
  PERFORM pg_temp.put('MU2', (pg_temp.fl_msgs(pg_temp.f('U2'), pg_temp.f('IA'), NULL, 1, 1, 'mu2'))[1]);
  PERFORM pg_temp.put('FU2', (SELECT ff.id FROM public.cloud_message_files ff WHERE ff.cloud_message_id = pg_temp.f('MU2')));
  PERFORM pg_temp.put_tx('U2SHA', pg_temp.fl_h('u2-blob:' || pg_temp.s('RUN')));
  INSERT INTO public.cloud_blobs (id, owner_user_id, sha256, size_bytes, mime_type, storage_path, uploaded_at)
  VALUES (pg_temp.f('B2'), pg_temp.f('U2'), pg_temp.tx('U2SHA'), 3000, 'application/pdf', pg_temp.s('U2') || '/' || pg_temp.s('B2'), now());
  SET LOCAL session_replication_role = origin;
  PERFORM pg_temp.fx_check('fixture file rows', (SELECT count(*) FROM public.cloud_message_files ff WHERE ff.owner_user_id = pg_temp.f('U')) = {{FILES}}, NULL);
END
$fx$;
"""


def fixtures(g):
    pre = (f"PERFORM pg_temp.fx_check('{g.PREV} applied, {g.V} not, the five functions and the purge at their pinned bodies, messages_upload on, no live erase run',\n"
           f"    EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{g.PREV}')\n"
           f"    AND NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version >= '{g.V}')\n"
           + ''.join(f"    AND (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{g.OLD[k][2]}')) IS NOT DISTINCT FROM '{g.OLD_PIN[k]}'\n"
                     for k in g.OLD)
           + f"    AND (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{g.PURGE_SIG}')) IS NOT DISTINCT FROM '{g.PURGE_PIN}'\n"
           + "    AND coalesce((SELECT w.messages_upload FROM public.cloud_release_switches w WHERE w.id), false)\n"
           + "    AND public._cloud_erase_job_live() IS NOT TRUE\n"
           + "    , NULL);")
    return FIXTURE.replace('{{PRE}}', pre).replace('{{FILES}}', str(FIX_FILES))


# ------------------------------------------------------------------------------------------------ checks
def P_(name, cond, detail):
    return f"  res := res || jsonb_build_object('{name}', pg_temp.pass({cond}, left(({detail})::text, 900)));\n"


def base_k(k):
    return f"(SELECT b.v FROM pg_temp.t_f2 b WHERE b.k = '{k}')"


EXEC_INNER = '{"anon": false, "public": false, "postgres": true, "mcp_reader": false, "service_role": false, "authenticated": false}'
GATE_WANT = {'open': ('new', 'applied'), 'setting_off': ('files_off', 'refused:files_off'), 'messages_off': ('feature_off', 'refused:feature_off'),
             'switch_off': ('feature_off', 'refused:feature_off'), 'erase_not_live': ('feature_off', 'refused:feature_off')}


def gate_cond():
    out = []
    for k, (reg, wr) in GATE_WANT.items():
        if reg == 'new':
            out.append(f"x -> '{k}' -> 'register' ->> 'state' = 'new' AND x -> '{k}' -> 'register' ->> 'ok' = 'true'")
        else:
            out.append(f"x -> '{k}' -> 'register' ->> 'error' = '{reg}'")
    reg_c = ' AND '.join(out)
    wr_c = ' AND '.join(f"x -> '{k}' ->> 'write' = '{wr}'" for k, (_, wr) in GATE_WANT.items())
    return reg_c, wr_c


def part_a(g):
    """apply the migration (and the unit's statement); catalogue; the gate; the writer; the quota; the state; the inner functions"""
    cat = ''
    for k in g.OLD:
        cat += f"  x := pg_temp.f2_fp('{g.OLD[k][2]}'); b := {base_k('fp:' + k)};\n"
        cat += f"  fa := fa || jsonb_build_object('{k}', x - 'md5');\n"
        cat += "  ok_acl := ok_acl AND x -> 'acl' IS NOT DISTINCT FROM b -> 'acl' AND x -> 'exec' IS NOT DISTINCT FROM b -> 'exec';\n"
        cat += ("  ok_mode := ok_mode AND x -> 'secdef' IS NOT DISTINCT FROM b -> 'secdef' AND x ->> 'vol' IS NOT DISTINCT FROM b ->> 'vol'"
                " AND x ->> 'owner' IS NOT DISTINCT FROM b ->> 'owner' AND x -> 'config' IS NOT DISTINCT FROM b -> 'config';\n")
    for n, (sig, _) in g.FN.items():
        cat += f"  x := pg_temp.f2_fp('{sig}');\n  fa := fa || jsonb_build_object('{n}', x - 'md5');\n"
        cat += f"  ok_acl := ok_acl AND x -> 'exec' IS NOT DISTINCT FROM '{EXEC_INNER}'::jsonb;\n"
        cat += ("  ok_mode := ok_mode AND x ->> 'owner' IS NOT DISTINCT FROM 'postgres' AND x -> 'secdef' IS NOT DISTINCT FROM 'false'::jsonb"
                " AND x -> 'config' IS NOT DISTINCT FROM to_jsonb(ARRAY['search_path=\"\"']);\n")
    reg_c, wr_c = gate_cond()
    w_ok = ("w ->> 'a1' = 'applied,applied,blob_unavailable,blob_unavailable,parent_missing,blob_unavailable'"
            " AND w ->> 'a2' = 'unchanged,unchanged,blob_unavailable,blob_unavailable,parent_missing,blob_unavailable'"
            " AND w -> 'w1' ->> 'version' = '1' AND w -> 'w1_after' = w -> 'w1' AND w -> 'w2_after' = w -> 'w2' AND (w ->> 'ma_rows')::int = 4")
    return (
        "  applied := pg_temp.run({{MIG}});\n"
        + P_('T_applied', "applied = 'ok'", "applied")
        + "  IF applied <> 'ok' THEN RETURN res; END IF;\n"
        + P_('T_live', "pg_temp.f2_live() = '{{LIVE}}'::jsonb", "pg_temp.f2_live()")
        + "  -- the catalogue facts of the five functions against the base (read before any unit), and of the two new ones\n"
        + cat
        + P_('C_acl_exact', 'ok_acl', 'fa')
        + P_('C_owner_mode', 'ok_mode', 'fa')
        + "  -- the write gate through register and the writer: open, then the setting, the switch, the erase job each closed alone\n"
        + "  x := pg_temp.f2_gate();\n"
        + P_('C_gate_register', reg_c, 'x')
        + P_('C_gate_write', wr_c, 'x')
        + "  -- the writer (gate open): one batch sent twice\n"
        + "  w := pg_temp.f2_write();\n"
        + P_('C_idempotent', w_ok, 'w')
        + P_('C_writer_blob', "w ->> 'w1_blob_is_up' = 'true' AND w -> 'w1' ->> 'mime' = 'application/pdf' AND w ->> 'w1_size_is_blob' = 'true'"
             " AND w -> 'w2' ->> 'blob' IS NULL AND w -> 'w2' ->> 'n' = '1'", 'w')
        + P_('C_no_partial', "w ->> 'pending_register' = 'new' AND split_part(w ->> 'a1', ',', 3) = 'blob_unavailable' AND w -> 'w3' ->> 'n' = '0'", 'w')
        + P_('C_no_fenced_blob', "w ->> 'fenced_register' = 'new' AND split_part(w ->> 'a1', ',', 6) = 'blob_unavailable' AND w -> 'w6' ->> 'n' = '0'", 'w')
        + "  -- writes refused on a soft-deleted deal and through a removed link\n"
        + "  x := pg_temp.f2_dead();\n"
        + P_('C_writer_dead', "x ->> 'delete' = 'true' AND x ->> 'deleted_deal' = 'refused:not_found' AND x ->> 'deleted_deal_rows' = '0'"
             " AND x ->> 'removed_link' = 'parent_missing' AND x ->> 'removed_link_rows' = '0'", 'x')
        + P_('C_writer_own_blob', "split_part(w ->> 'a1', ',', 4) = 'blob_unavailable' AND w -> 'w4' ->> 'n' = '0'", 'w')
        + "  -- the quota\n"
        + "  q := pg_temp.f2_quota();\n"
        + P_('C_quota_default', "q ->> 'default_50mb' = 'new'", 'q')
        + P_('C_quota_total', "q ->> 'a_400k' = 'new' AND q ->> 'b_600k' = 'quota_exceeded' AND q ->> 'c_500k' = 'new'", 'q')
        + P_('C_quota_same', "q ->> 'a_again' = 'pending' AND (q -> 'held_after' ->> 'bytes')::bigint = (q -> 'held_before' ->> 'bytes')::bigint + 900000", 'q')
        + P_('C_quota_edge', "(q ->> 'room')::bigint > 0 AND q ->> 'edge_plus_1' = 'quota_exceeded' AND q ->> 'edge_equal' = 'new'", 'q')
        + P_('C_quota_pending_cap', "(q ->> 'cap_p0')::int BETWEEN 1 AND 39 AND q -> 'cap_filled' = 'true'::jsonb AND (q ->> 'cap_pending')::int = 40"
             " AND q ->> 'cap_41' = 'too_many_pending' AND q ->> 'cap_same' = 'pending'", 'q')
        + P_('C_quota_keeps', "q ->> 'zero' = 'quota_exceeded' AND q -> 'zero_kept' = 'true'::jsonb AND q -> 'zero_state_over' = 'true'::jsonb", 'q')
        + "  -- the state answer\n"
        + "  st := pg_temp.f2_state();\n"
        + P_('C_state_quota', f"(st -> 'storage' ->> 'quota_bytes')::bigint = {QUOTA_DEFAULT_BYTES}"
             " AND st -> 'storage' -> 'counted_bytes' = st -> 'counted_here' AND st -> 'storage' -> 'used_bytes' = st -> 'uploaded_here'"
             " AND st -> 'storage' -> 'over_quota' = 'false'::jsonb", 'st')
        + "  -- the inner functions, called directly as authenticated\n"
        + "  x := pg_temp.f2_inner();\n"
        + P_('C_inner_refused', "x ->> 'gate' = 'ERR 42501' AND x ->> 'quota' = 'ERR 42501'", 'x')
        + "  -- the AI-app read path reaches no write (catalog), and the four functions refuse a caller with no signed-in person\n"
        + "  x := pg_temp.f2_read_path();\n"
        + P_('C_read_path', "x = '[]'::jsonb", 'x')
        + "  x := pg_temp.f2_noauth();\n"
        + P_('C_no_caller', "x -> 'held_same' = 'true'::jsonb AND x -> 'rows_same' = 'true'::jsonb AND " + ' AND '.join(
            f"x ->> '{k}_{who}' = '{v if v.startswith('ERR') else v}'" for k, v in NOAUTH_WANT.items() for who in ('postgres', 'mcp_reader')), 'x')
    )


def part_b(g):
    """with triggers on: removal clears the metadata; tombstone file; deal delete and purge; Keepr Cloud off; rerun; rollback"""
    s = ''
    off = base_k('meta_off')
    want = '23514 cloud_message_files_removed_meta_ck'
    one = ' AND '.join(f"{off} ->> 'only_{c}' = '{want}'" for c in META_COLS)
    s += P_('C_meta_check', f"{off} ->> 'insert_removed' = '{want}' AND {off} ->> 'update_removed' = '{want}' AND {one}", off)
    s += "  x := pg_temp.f2_meta_on();\n"
    zero = lambda k: (f"(x -> '{k}' ->> 'removed_with_mime')::int = 0 AND (x -> '{k}' ->> 'removed_with_size')::int = 0"
                      f" AND (x -> '{k}' ->> 'removed_with_name')::int = 0")
    s += P_('C_meta_cleared', f"x ->> 'update' = 'stored' AND (x -> 'mb' ->> 'removed')::int = 2 AND {zero('mb')} AND (x -> 'mb' ->> 'text_left')::int = 0"
                              f" AND x ->> 'tomb_message' = 'true' AND (x -> 'ma' ->> 'removed')::int = 4 AND {zero('ma')}", 'x')
    s += "  x := pg_temp.f2_tomb();\n"
    s += P_('C_tomb_file', "x ->> 'first' = 'removed,not_found,not_found' AND x ->> 'second' = 'unchanged,not_found,not_found'"
                           " AND x ->> 'clock_moved' = 'true'"
                           " AND x -> 'other_row' = '{\"removed\": false, \"blob_kept\": true, \"name_kept\": true}'::jsonb AND x -> 'other_blob' ->> 'live' = '1'"
                           " AND x -> 'row' = '{\"blob\": null, \"mime\": null, \"name\": null, \"size\": null, \"removed\": true}'::jsonb"
                           " AND x -> 'blob' ->> 'fenced' = '1'", 'x')
    s += "  x := pg_temp.f2_purge();\n"
    s += P_('C_purge_files', "x ->> 'delete' = 'true' AND x -> 'after_delete' ->> 'files' = '3' AND x -> 'after_delete' -> 'blobs' ->> 'live' = '3'"
                             " AND x ->> 'purge' = 'purged' AND x -> 'after_purge' ->> 'files' = '0' AND x -> 'after_purge' -> 'blobs' ->> 'fenced' = '3'", 'x')
    s += "  x := pg_temp.f2_off();\n"
    s += P_('C_cloud_off', "x ->> 'answer' = 'true' AND x ->> 'files' = '0' AND x ->> 'unfenced' = '0'", 'x')
    s += "  t := pg_temp.run({{COMMITTED}});\n"
    s += P_('C_rerun_refused', f"t LIKE 'ERR P0001 MIGRATION {g.V} REFUSED%'", 't')
    s += ("  -- the rollback (the committed statements put back first: a mutation unit leaves its own in place)\n"
          "  t := pg_temp.run({{COMMITTED_FIX}} || {{RB}});\n")
    s += P_('C_rb_runs', "t = 'ok'", 't')
    rb = ' AND '.join(f"pg_temp.f2_fp('{g.OLD[k][2]}') = {base_k('fp:' + k)}" for k in g.OLD)
    gone = ' AND '.join(f"pg_catalog.to_regprocedure('{sg}') IS NULL" for sg, _ in g.FN.values())
    s += P_('C_rb_restored', f"{rb} AND {gone} AND pg_temp.f2_trig() = {base_k('trig')} #>> '{{}}' AND NOT (pg_temp.f2_live() ->> 'meta_check')::boolean"
                             f" AND NOT pg_temp.f2_ledger('{g.V}')",
            "jsonb_build_object(" + ', '.join(f"'{k}', pg_temp.f2_fp('{g.OLD[k][2]}') = {base_k('fp:' + k)}" for k in g.OLD)
            + f", 'gone', {gone}, 'trig', pg_temp.f2_trig())")
    return s


META_COLS = ('filename', 'mime_type', 'size_bytes', 'blob_id')


# what each function answers to a caller with no signed-in person (text of the answer, or the error's SQLSTATE)
NOAUTH_WANT = {'register': '{"ok": false, "error": "not_entitled"}', 'writer': '{"ok": false, "error": "not_entitled"}', 'tombstone': '{"ok": false, "error": "not_authorized"}', 'state': 'ERR 42501'}


def check_names(g):
    return re.findall(r"jsonb_build_object\('([A-Z][A-Za-z0-9_]+)', pg_temp\.pass", part_a(g) + part_b(g))


# ------------------------------------------------------------------------------------------------ mutations
def line_of(text, marker):
    ls = [l for l in text.split('\n') if marker in l]
    assert len(ls) == 1, (marker, len(ls))
    return ls[0] + '\n'


def block_of(text, marker, n_after):
    ls = text.split('\n')
    i = [k for k, l in enumerate(ls) if marker in l]
    assert len(i) == 1, (marker, len(i))
    return '\n'.join(ls[i[0]:i[0] + 1 + n_after]) + '\n'


def mutations(g):
    """name -> (statements put on top of the committed migration, rollback text, checks that must go red, why)"""
    E = lambda text, old, new, what, first=False: (text.replace(old, new, 1) if first and old in text else g.edit(text, old, new, what))
    GT = g.G1.NEW_STMT['get_tool']
    rb = g.ROLLBACK
    gate = g.FN['_cloud_files_gate'][1]
    quota = g.FN['_cloud_files_quota'][1]
    reg, wr, tomb, state = g.NEW_STMT['register'], g.NEW_STMT['writer'], g.NEW_STMT['tombstone'], g.NEW_STMT['state']
    return {
        'M_grant_authenticated': ('GRANT EXECUTE ON FUNCTION public._cloud_files_gate(uuid, uuid) TO authenticated;\n', rb,
                                  ['C_acl_exact'], 'a GRANT to authenticated added on the write gate'),
        'M_no_files_enabled': (E(gate, block_of(gate, '/*FGATE:files_enabled*/', 2), '', 'M_no_files_enabled'), rb,
                               ['C_gate_register', 'C_gate_write'], "the gate ignores the person's attachments setting"),
        'M_no_files_switch': (E(gate, block_of(gate, '/*FGATE:files_upload*/', 2), '', 'M_no_files_switch'), rb,
                              ['C_gate_register', 'C_gate_write'], 'the gate ignores the files_upload switch (write allowed with the switch off)'),
        'M_no_erase_live': (E(gate, block_of(gate, '/*FGATE:erase_live*/', 2), '', 'M_no_erase_live'), rb,
                            ['C_gate_register', 'C_gate_write'], 'the gate ignores whether the erase job is live'),
        'M_no_messages_upload': (E(gate, block_of(gate, '/*FGATE:messages_upload*/', 2), '', 'M_no_messages_upload'), rb,
                                 ['C_gate_register', 'C_gate_write'], 'the gate ignores the messages_upload switch'),
        'M_register_ungated': (E(reg, line_of(reg, '/*GATE:files:register*/'), '  v_gate := NULL;\n', 'M_register_ungated'), rb,
                               ['C_gate_register'], 'register does not call the gate (the files switch and setting not read)'),
        'M_writer_ungated': (E(wr, line_of(wr, '/*GATE:files:write*/'), '  v_gate := NULL;\n', 'M_writer_ungated'), rb,
                             ['C_gate_write'], 'the writer does not call the gate'),
        'M_quota_per_file': (E(quota, "WHEN v_counted + v_adds <= v_quota THEN NULL", "WHEN v_adds <= v_quota THEN NULL", 'M_quota_per_file'), rb,
                             ['C_quota_total'], 'the quota checked per file, not on the total'),
        'M_quota_uploaded_only': (E(quota, 'WHERE b.owner_user_id = p_user_id AND b.purge_requested_at IS NULL;                               /*QUOTA:counted*/',
                                    'WHERE b.owner_user_id = p_user_id AND b.purge_requested_at IS NULL AND b.uploaded_at IS NOT NULL; /*QUOTA:counted*/', 'M_quota_uploaded_only'), rb,
                                  ['C_quota_total'], 'the quota counts uploaded blobs only (pending registrations overshoot)'),
        'M_quota_same_content_counted': (E(quota, 'WHEN p_sha256 IS NOT NULL AND EXISTS', 'WHEN false AND EXISTS', 'M_quota_same_content_counted'), rb,
                                         ['C_quota_same'], 'a blob of content already held counted again'),
        'M_quota_int4': (E(quota, f'public._cloud_file_quota_mb(p_user_id)::bigint * {g.QUOTA_UNIT}', f'public._cloud_file_quota_mb(p_user_id) * {g.QUOTA_UNIT}',
                           'M_quota_int4'), rb,
                         ['C_quota_default'], 'the limit computed in integer (5120 MB in bytes overflows)'),
        'M_quota_removes': (E(reg, "    RETURN jsonb_build_object('ok', false, 'error', coalesce(v_q ->> 'reason', 'quota_exceeded'), 'quota_bytes', v_q -> 'quota_bytes',\n",
                              "    UPDATE public.cloud_blobs SET purge_requested_at = now() WHERE owner_user_id = v_uid AND purge_requested_at IS NULL;\n"
                              "    RETURN jsonb_build_object('ok', false, 'error', coalesce(v_q ->> 'reason', 'quota_exceeded'), 'quota_bytes', v_q -> 'quota_bytes',\n", 'M_quota_removes'), rb,
                            ['C_quota_keeps'], 'over the limit, the stored blobs are fenced (deleted) instead of new ones refused'),
        'M_quota_strict': (E(quota, "WHEN v_counted + v_adds <= v_quota THEN NULL", "WHEN v_counted + v_adds < v_quota THEN NULL", 'M_quota_strict'), rb,
                           ['C_quota_edge'], 'the limit itself refused (< instead of <=)'),
        'M_quota_no_pending_cap': (E(quota, line_of(quota, '/*QUOTA:pending_cap*/'), '', 'M_quota_no_pending_cap'), rb,
                                   ['C_quota_pending_cap'], 'no cap on pending blobs'),
        'M_state_quota_null': (E(state, "'quota_bytes', (q ->> 'quota_bytes')::bigint,", "'quota_bytes', NULL::bigint,", 'M_state_quota_null'), rb,
                               ['C_state_quota'], 'the state answer keeps quota_bytes NULL'),
        'M_writer_resend_applied': (E(wr, "    v_status := public._cloud_row_status(cur.version, cur.removed_at, cur.content_hash, r ->> 'content_hash',\n"
                                          "                                         (r ->> 'base_version')::bigint);                    /*FILE:status*/\n",
                                      "    v_status := 'applied';                                                                   /*FILE:status*/\n", 'M_writer_resend_applied'), rb,
                                    ['C_idempotent'], 'a re-sent row is written again (version bumped)'),
        'M_writer_pending_blob': (E(wr, line_of(wr, '/*FILE:uploaded*/'), '', 'M_writer_pending_blob'), rb,
                                  ['C_no_partial'], 'a row may point at a blob not yet uploaded'),
        'M_writer_fenced_blob': (E(wr, line_of(wr, '/*FILE:unfenced*/'), '         ;\n', 'M_writer_fenced_blob'), rb,
                                 ['C_no_fenced_blob'], "a row may name the person's own fenced blob"),
        'M_writer_removed_deal': (E(wr, line_of(wr, '/*GATE:live:files*/'), '', 'M_writer_removed_deal'), rb,
                                  ['C_writer_dead'], 'the writer writes to a soft-deleted deal'),
        'M_writer_removed_link': (E(wr, "                      AND l.removed_at IS NULL);                                             /*FILE:livelink*/\n",
                                    "                      );                                                                     /*FILE:livelink*/\n", 'M_writer_removed_link'), rb,
                                  ['C_writer_dead'], 'the writer writes through a removed link'),
        'M_writer_client_size': (E(wr, "        size_bytes = CASE WHEN v_blob IS NOT NULL THEN v_bsize ELSE (r ->> 'size_bytes')::bigint END,   /*FILE:size_from_blob*/\n",
                                   "        size_bytes = (r ->> 'size_bytes')::bigint,   /*FILE:size_from_blob*/\n", 'M_writer_client_size'), rb,
                                 ['C_writer_blob'], "the writer stores the client's size although a blob is attached"),
        'M_writer_foreign_blob': (E(wr, "       WHERE b.owner_user_id = v_uid                                                          /*OWNER:fileblob*/\n",
                                    "       WHERE true                                                                             /*OWNER:fileblob*/\n", 'M_writer_foreign_blob'), rb,
                                  ['C_writer_own_blob'], "a row may name another person's blob"),
        'M_inner_granted': (E(E(quota, 'RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY INVOKER', 'RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER', 'M_inner_granted'),
                              'FROM PUBLIC, anon, authenticated, service_role;\n',
                              'FROM PUBLIC, anon, authenticated, service_role;\nGRANT EXECUTE ON FUNCTION public._cloud_files_quota(uuid, text, bigint) TO authenticated;\n',
                              'M_inner_granted'), rb,
                            ['C_inner_refused', 'C_acl_exact'], 'the quota rule callable by an API role (SECURITY DEFINER, granted)'),
        'M_tomb_file_off': (E(tomb, "  IF p_kind = 'file' THEN                                                                    /*TOMB:file*/\n",
                              "  IF p_kind = 'file' THEN RETURN jsonb_build_object('ok', false, 'error', 'feature_off'); END IF;   /*TOMB:file_off*/\n"
                              "  IF p_kind = 'file' THEN                                                                    /*TOMB:file*/\n", 'M_tomb_file_off'), rb,
                            ['C_tomb_file'], 'tombstone kind file still answers feature_off'),
        'M_tomb_file_no_owner': (E(tomb, "       WHERE f.owner_user_id = v_uid AND f.id = ANY (p_cloud_ids)                             /*OWNER:file_tombstone*/\n",
                                   "       WHERE f.id = ANY (p_cloud_ids)                                                         /*OWNER:file_tombstone*/\n", 'M_tomb_file_no_owner'), rb,
                                 ['C_tomb_file'], "tombstone kind file removes another person's row"),
        'M_tomb_file_no_clock': (E(tomb, block_of(tomb, '-- as the message arm does for its deal', 2), '', 'M_tomb_file_no_clock'), rb,
                                 ['C_tomb_file'], "tombstone kind file does not mark the deal changed (the message arm does)"),
        'M_meta_when_narrow': (g.OLD_TRIGGER_SQL, rb, ['C_meta_cleared'], "the trigger's WHEN left as PR-1 (fires on text only)"),
        'M_meta_fn_text_only': (g.OLD_STMT['text_clear'], rb, ['C_meta_cleared'], 'the trigger function clears the text only'),
        'M_meta_check_omitted': (f'ALTER TABLE public.cloud_message_files DROP CONSTRAINT {g.META_CK};\n', rb,
                                 ['C_meta_check'], 'the metadata CHECK left out'),
        **{f'M_meta_ck_no_{c}': (f'ALTER TABLE public.cloud_message_files DROP CONSTRAINT {g.META_CK};\n'
                                 + E(g.META_CK_SQL, f'{c} IS NULL AND ' if c != 'blob_id' else ' AND blob_id IS NULL', '', f'M_meta_ck_no_{c}'), rb,
                                 ['C_meta_check'], f'the metadata CHECK does not test {c}') for c in META_COLS},
        'M_reader_names_write': (E(GT, "\nBEGIN\n", "\nBEGIN\n  -- public.cloud_tombstone(\n", 'M_reader_names_write', first=True), rb,
                                 ['C_read_path'], 'an AI-app wrapper body names a write function'),
        'M_tomb_no_caller': (E(E(tomb, "  IF v_uid IS NULL THEN RETURN jsonb_build_object('ok', false, 'error', 'not_authorized'); END IF;\n", '', 'M_tomb_no_caller'),
                               line_of(tomb, '/*WHO:tombstone*/'), '', 'M_tomb_no_caller'), rb,
                             ['C_no_caller'], 'the tombstone without its caller check (no signed-in person still answered)'),
        'M_purge_no_fence': (E(g.PURGE_STMT, line_of(g.PURGE_STMT, '/*PURGEDEAL:fence*/'), '', 'M_purge_no_fence'), rb,
                             ['C_purge_files'], 'the purge removes the file rows but does not fence their blobs'),
        'M_rb_one_char': ('', g.rollback({'register': E(g.OLD_STMT['register'], '/*BODY:4263-s1*/', '/*BODY:4263-s2*/', 'M_rb_one_char')}),
                          ['C_rb_restored'], 'the rollback restores register one character off'),
    }


def live_want(g, stmt):
    """the f2_live() answer after the committed migration with stmt on top"""
    bodies = {g.OLD[k][2]: g.NEW_STMT[k] for k in g.OLD}
    bodies.update({s: t for s, t in g.FN.values()})
    bodies[g.PURGE_SIG] = g.PURGE_STMT
    bodies[GET_TOOL_SIG] = g.G1.NEW_STMT['get_tool']
    out = {}

    def fact(t):
        t = t[t.index('CREATE OR REPLACE FUNCTION'):]
        return g.md5(g.prosrc(t)), 'SECURITY DEFINER' in t[:t.index(' AS $')]
    for sig, t in bodies.items():
        out[sig] = fact(t)
    for m in re.finditer(r'CREATE OR REPLACE FUNCTION public\.(\w+)\(', stmt):
        t = stmt[m.start():]
        sig = next(s for s in bodies if s.startswith(f'public.{m.group(1)}('))
        out[sig] = fact(t)
    want = {sig: f"{h}:{str(sd).lower()}" for sig, (h, sd) in out.items()}
    want['trigger_wide'] = g.OLD_TRIGGER_SQL not in stmt
    want['meta_check'] = f'DROP CONSTRAINT {g.META_CK}' not in stmt or f'ADD CONSTRAINT {g.META_CK}' in stmt
    ck = stmt[stmt.index(f'ADD CONSTRAINT {g.META_CK}'):] if f'ADD CONSTRAINT {g.META_CK}' in stmt else g.META_CK_SQL
    want['meta_cols'] = sorted(c for c in META_COLS if f'{c} IS NULL' in ck) if want['meta_check'] else None
    want['auth_gate'] = 'public._cloud_files_gate(uuid, uuid) TO authenticated' in stmt
    want['auth_quota'] = 'public._cloud_files_quota(uuid, text, bigint) TO authenticated' in stmt
    return want


# ------------------------------------------------------------------------------------------------ the call text
def unit_fns(g, u, stmt, rbkey):
    m = "(SELECT v FROM pg_temp.t_sql WHERE k = 'mig')" + (' || ' + H1.arr(statements(stmt), '$m$') if stmt else '')
    a = part_a(g).replace('{{MIG}}', m).replace('{{LIVE}}', json.dumps(live_want(g, stmt), sort_keys=True))
    b = (part_b(g).replace('{{COMMITTED}}', "(SELECT v FROM pg_temp.t_sql WHERE k = 'mig')")
         .replace('{{COMMITTED_FIX}}', "(SELECT v FROM pg_temp.t_sql WHERE k = 'fix')")
         .replace('{{RB}}', f"(SELECT v FROM pg_temp.t_sql WHERE k = '{rbkey}')"))
    n = u.lower()
    return (f"CREATE FUNCTION pg_temp.u_{n}_a() RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
            "DECLARE res jsonb := '{}'; x jsonb; b jsonb; fa jsonb := '{}'; w jsonb; q jsonb; st jsonb; applied text;\n"
            "  ok_acl boolean := true; ok_mode boolean := true;\n"
            "BEGIN\n" + a + "  RETURN res;\nEND $h$;\n"
            f"CREATE FUNCTION pg_temp.u_{n}_b() RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
            "DECLARE res jsonb := '{}'; x jsonb; t text;\n"
            "BEGIN\n" + b + "  RETURN res;\nEND $h$;\n")


def main_block(g, call, units):
    out = [f"DO $f2{call}$",
           "DECLARE res jsonb := '{}'; base jsonb := '{}'; um jsonb := '{}'; meta jsonb; main_err text; fin text; started numeric; r jsonb;",
           "  t0 timestamptz;",
           "BEGIN",
           "  SELECT v INTO started FROM pg_temp.t_probe WHERE k = 't_start';",
           f"  meta := jsonb_build_object('call', '{call}', 'migration_md5', '{g.MIG_MD5}', 'rollback_md5', '{g.md5(g.ROLLBACK)}',",
           "    'live', (SELECT jsonb_object_agg(x.sig, (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(x.sig)))",
           "               FROM unnest(ARRAY[" + ', '.join(f"'{g.OLD[k][2]}'" for k in g.OLD) + f", '{g.PURGE_SIG}']) x(sig)),",
           "    'setup_ms', round(((SELECT v FROM pg_temp.t_probe WHERE k = 't_fx0') - started) * 1000, 2),",
           "    'fixture_ms', round(((SELECT v FROM pg_temp.t_probe WHERE k = 't_fx1') - (SELECT v FROM pg_temp.t_probe WHERE k = 't_fx0')) * 1000, 2));",
           "  -- the base: the five functions' facts and the trigger today; an error is recorded and no unit runs after it",
           "  BEGIN",
           "    t0 := clock_timestamp();",
           "    INSERT INTO pg_temp.t_f2 (k, v)",
           "    SELECT 'fp:' || x.k, pg_temp.f2_fp(x.sig) FROM (VALUES " + ', '.join(f"('{k}', '{g.OLD[k][2]}')" for k in g.OLD) + ") x(k, sig);",
           "    INSERT INTO pg_temp.t_f2 (k, v) VALUES ('trig', to_jsonb(pg_temp.f2_trig()));",
           "    base := jsonb_build_object('files_u', (SELECT count(*) FROM public.cloud_message_files ff WHERE ff.owner_user_id = pg_temp.f('U')),",
           "                               'trigger_today', pg_temp.f2_trig(),",
           "                               'erase_live', public._cloud_erase_job_live(),",
           "                               'base_ms', pg_temp.fl_ms(t0, clock_timestamp()));",
           "  EXCEPTION WHEN OTHERS THEN",
           "    main_err := 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300);",
           "  END;"]
    for u in units:
        n = u.lower()
        out += [f"  -- unit {u}",
                "  IF main_err IS NOT NULL THEN",
                f"    res := res || jsonb_build_object('{u}', 'NOT RUN: the base failed');",
                f"  ELSIF extract(epoch FROM clock_timestamp()) - started > {SKIP_AFTER_S} THEN",
                f"    res := res || jsonb_build_object('{u}', 'SKIPPED: the call has run ' || round(extract(epoch FROM clock_timestamp()) - started, 1) || ' s');",
                "  ELSE",
                "    t0 := clock_timestamp();",
                "    BEGIN",
                *([] if u == 'clean' else [f"      RAISE NOTICE 'MUTATION APPLIED {u}';"]),
                f"      r := pg_temp.u_{n}_a();",
                "      IF r ->> 'T_applied' = 'PASS' THEN",
                "        -- triggers off: the metadata CHECK attempts",
                f"        {PF.REPLICA}",
                "        INSERT INTO pg_temp.t_f2 (k, v) VALUES ('meta_off', pg_temp.f2_meta_off()) ON CONFLICT (k) DO UPDATE SET v = excluded.v;",
                f"        {PF.ORIGIN}",
                f"        r := r || pg_temp.u_{n}_b();",
                "      END IF;",
                f"      res := res || jsonb_build_object('{u}', r);",
                "      RAISE EXCEPTION 'undo-unit';",
                "    EXCEPTION WHEN OTHERS THEN",
                f"      IF SQLERRM <> 'undo-unit' THEN res := res || jsonb_build_object('{u}', 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300)); END IF;",
                "    END;",
                f"    um := um || jsonb_build_object('{u}', pg_temp.fl_ms(t0, clock_timestamp()));",
                "  END IF;"]
    out += ["  BEGIN",
            "    fin := jsonb_build_object('meta', meta || jsonb_build_object('unit_ms', um, 'total_s', round(extract(epoch FROM clock_timestamp()) - started, 3),",
            "                                                                 'writes', pg_temp.fl_writes()),",
            "                              'main_err', main_err, 'base', base, 'units', res)::text;",
            "  EXCEPTION WHEN OTHERS THEN",
            f"    fin := jsonb_build_object('meta', jsonb_build_object('call', '{call}'), 'main_err', 'answer assembly: ' || SQLERRM)::text;",
            "  END;",
            f"  RAISE EXCEPTION '{MARK} %', fin;",
            f"END\n$f2{call}$;\n"]
    return '\n'.join(out)


def fix_text(g):
    """the committed statements, put back before the rollback runs (a mutation unit leaves its own text in place, which
    the rollback's pre-check would refuse)"""
    return ''.join(g.NEW_STMT[k] for k in g.OLD) + ''.join(s for _, s in g.FN.values()) + g.TRIGGER_SQL


def call_text(g, call):
    muts = mutations(g)
    units = ['clean'] + CALLS[call][0]
    store = {'mig': (g.MIGRATION, '$m$'), 'fix': (fix_text(g), '$m$'), 'rb': (g.ROLLBACK, '$r$')}
    fns = unit_fns(g, 'clean', '', 'rb')
    for u in units[1:]:
        stmt, rbt, _, _ = muts[u]
        key = 'rb'
        if rbt != g.ROLLBACK:
            key = 'rb:' + u
            store[key] = (rbt, '$r$')
        fns += unit_fns(g, u, stmt, key)
    rows = [f"('{k}', {H1.arr(statements(v), tag)})" for k, (v, tag) in store.items()]
    sql = ("CREATE TEMP TABLE t_sql (k text PRIMARY KEY, v text[]) ON COMMIT DROP;\n"
           "INSERT INTO pg_temp.t_sql (k, v) VALUES\n" + ',\n'.join(rows) + ";\n")
    fx = ("INSERT INTO pg_temp.t_probe (k, v) VALUES ('t_fx0', extract(epoch FROM clock_timestamp()));\n" + fixtures(g)
          + "INSERT INTO pg_temp.t_probe (k, v) VALUES ('t_fx1', extract(epoch FROM clock_timestamp()));\n")
    return head(g, call) + PF.GUARD + helpers(g) + sql + fx + fns + main_block(g, call, units)


# ------------------------------------------------------------------------------------------------ the two-session race pair
def race_text(g, side):
    who = ("  SELECT s.user_id INTO z FROM public.cloud_autosave_settings s JOIN auth.users u ON u.id = s.user_id\n"
           "   WHERE u.email LIKE '%@example.test' ORDER BY s.user_id LIMIT 1;\n"
           f"  IF z IS NULL THEN RAISE EXCEPTION 'RACE-{side.upper()}-ANSWER %', json_build_object('error', 'no committed example.test person with a settings row'); END IF;\n"
           "  PERFORM set_config('request.jwt.claims', json_build_object('sub', z, 'role', 'authenticated')::text, true);\n"
           "  PERFORM set_config('request.jwt.claim.sub', z::text, true);\n"
           "  PERFORM set_config('request.jwt.claim.role', 'authenticated', true);\n")
    call = ("public.cloud_register_blob(z, '00000000-0000-0000-0000-000000000000'::uuid, repeat('a', 64), 1::bigint, 'application/octet-stream')::text")
    if side == 'a':
        body = (f"  t0 := clock_timestamp();\n  r := {call};\n"
                "  -- hold the person's settings row lock (taken by register before its gate) while B runs\n"
                "  PERFORM pg_sleep(12);\n"
                "  RAISE EXCEPTION 'RACE-A-ANSWER %', json_build_object('person', left(z::text, 8), 'answer', r,\n"
                "    'held_s', round(extract(epoch FROM clock_timestamp() - t0)::numeric, 1));\n")
    else:
        body = ("  t0 := clock_timestamp();\n"
                "  BEGIN\n"
                f"    r := {call};\n"
                "  EXCEPTION WHEN lock_not_available THEN r := 'blocked';\n"
                "  END;\n"
                "  RAISE EXCEPTION 'RACE-B-ANSWER %', json_build_object('person', left(z::text, 8), 'answer', r, 'serialized', r = 'blocked',\n"
                "    'waited_s', round(extract(epoch FROM clock_timestamp() - t0)::numeric, 1));\n")
    return (f"-- (generated by {g.REL}/gen_f2.py; do not hand-edit). NOT FOR THE STAGED SITTING: needs its own before-note.\n"
            f"-- Two-session control of the quota lock (migration {g.V} APPLIED): send {RACE['a']} first, then {RACE['b']} in a\n"
            "-- second session 2 to 4 s later. A takes the settings row lock of one committed '@example.test' person through\n"
            "-- cloud_register_blob (the lock is taken before the gate, so a refused register still holds it) and holds it 12 s;\n"
            "-- B calls register for the same person with lock_timeout 3 s and must answer serialized true (lock_not_available).\n"
            "-- A register that locks FOR SHARE lets B through at once (serialized false). Both end in RAISE: nothing persists,\n"
            "-- nothing is written (the register is refused at the gate or the install check before any insert).\n"
            f"SET LOCAL statement_timeout = '{TIMEOUT}';\n"
            "SET LOCAL lock_timeout = '3s';\n"
            "SET LOCAL idle_in_transaction_session_timeout = '60s';\n"
            + PF.GUARD
            + f"DO $race{side}$\nDECLARE z uuid; r text; t0 timestamptz;\nBEGIN\n" + who + body + f"END\n$race{side}$;\n")


def files(g):
    out = {f'{g.REL}/{CALLS[c][2]}': call_text(g, c) for c in CALLS}
    out.update({f'{g.REL}/{RACE[s]}': race_text(g, s) for s in RACE})
    return out


# ------------------------------------------------------------------------------------------------ static rules
OWN_WRITES = {'auth.users', 'public.users', 'public.organizations', 'public.organization_members', 'public.organization_plans',
              'public.cloud_deals', 'public.cloud_messages', 'public.cloud_message_links', 'public.cloud_message_files', 'public.cloud_blobs',
              'public.cloud_autosave_settings', 'public.cloud_release_switches', 'public.cloud_blob_erase_runs'}
PRODUCT_WRITES = {
    'public.member_addons': 'assign_member_addon (fixture)',
    'public.cloud_autosave_settings': 'set_my_cloud_autosave, cloud_claim_install (fixture); turning off',
    'public.cloud_todo_feed_head': 'set_my_cloud_autosave on (fixture); cloud_delete_deal, cloud_purge_deal_now; turning off',
    'public.cloud_todo_history': 'cloud_delete_deal, cloud_purge_deal_now; turning off',
    'public.cloud_deals': 'cloud_upsert_files (last_synced_at); cloud_delete_deal, cloud_purge_deal_now; turning off',
    'public.cloud_messages': 'cloud_tombstone message (orphan rule), cloud_purge_deal_now; turning off',
    'public.cloud_message_links': 'cloud_tombstone message; cascades of the purge and turning off',
    'public.cloud_message_files': 'cloud_upsert_files, cloud_tombstone; cascades',
    'public.cloud_blobs': 'cloud_register_blob, the fence helper; turning off',
    'public.cloud_todo_ops': 'turning off (fixture-keyed DELETE)',
    'public.cloud_removed_installs': 'turning off (fixture-keyed DELETE)',
    'public.cloud_off_purges': 'turning off (fixture-keyed DELETE)',
    'public.mcp_connections': 'turning off through _mcp_disconnect_all_for (fixture-keyed DELETE, 0 rows)',
    'public.mcp_authorization_requests': 'turning off through _mcp_disconnect_all_for (fixture-keyed DELETE, 0 rows)',
    'public.mcp_call_log': 'turning off through _mcp_disconnect_all_for (one INSERT)',
    'supabase_migrations.schema_migrations': 'the rollback under test (its ledger DELETE: 0 rows)',
}
DB_WRITES = OWN_WRITES | set(PRODUCT_WRITES)


def own(text):
    return H1.harness_own(text)


def static_one(text, call, g):
    bad = []
    o = own(text)
    for p in PF.FORBIDDEN:
        if re.search(p, o, re.I):
            bad.append(f'{call}: forbidden: {p}')
    if 'COMMIT' in re.sub(r'ON COMMIT DROP|COMMITTED', '', o):
        bad.append(f'{call}: COMMIT')
    end = f"  RAISE EXCEPTION '{MARK} %', fin;\nEND\n$f2{call}$;"
    if not o.rstrip().endswith(end):
        bad.append(f'{call}: the main block does not end in the unconditional answer RAISE')
    mb = o[o.rfind(f'DO $f2{call}$'):]
    if re.search(r'^\s*RETURN\b', mb, re.M) or o.count(f'DO $f2{call}$') != 1 or len(re.findall(r'^DO \$f2', o, re.M)) != 1:
        bad.append(f'{call}: the main block has a RETURN, or there is not exactly one main block')
    first = '\n'.join(o.split('\n')[:12])
    for s in (f"SET LOCAL statement_timeout = '{TIMEOUT}';", "SET LOCAL lock_timeout = '3s';", "SET LOCAL idle_in_transaction_session_timeout = '60s';"):
        if s not in first:
            bad.append(f'{call}: {s} not set first')
    if 'DO $guard4271sw$' not in o or o.index('DO $guard4271sw$') > o.index('DO $fx$'):
        bad.append(f'{call}: the test-database guard is not before the fixture')
    for m in re.finditer(r'\b(UPDATE|DELETE FROM)\s+' + H1.TABLE + r'([^;]*);', o):
        w = re.search(r'\bWHERE\b(.*)$', m.group(3), re.S)
        cond = w.group(1) if w else ''
        if not (re.fullmatch(r'\s*id\s*', cond) or 'pg_temp.' in cond):
            bad.append(f'{call}: not keyed to rows of this call: {m.group(0)[:120]!r}')
    for m in re.finditer(r'\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+' + H1.TABLE, o):
        if m.group(1) not in OWN_WRITES:
            bad.append(f'{call}: writes {m.group(1)}, outside the listed tables')
    if re.search(r'\b(CREATE|ALTER|DROP)\s+(OR\s+REPLACE\s+)?(FUNCTION|TABLE|POLICY|INDEX|TRIGGER)\s+public\.', o, re.I) \
            or re.search(r'\bDROP\s+TRIGGER\b', o, re.I):
        bad.append(f'{call}: DDL on a public object in the call text (only the stored migration, rollback and unit statements may)')
    if re.search(r"set_config\(\s*'session_replication_role'", o, re.I):
        bad.append(f'{call}: session_replication_role set by set_config() (only a SET LOCAL statement in a DO block may set it)')
    for fm in re.finditer(r'CREATE FUNCTION pg_temp\.(\w+)\(.*?\$h\$(.*?)\$h\$;', o, re.S):
        if 'session_replication_role' in fm.group(2):
            bad.append(f'{call}: pg_temp.{fm.group(1)} sets session_replication_role inside a function (only the DO blocks may)')
    if re.search(r'cloud_blob_erase_(claim|scrub|finish|invoke)|cloud_off_purge\s*\(', o):
        bad.append(f'{call}: the erase job or the batched purge is invoked (only the live indicator row may be set)')
    if text.count(f"('mig', {H1.arr(statements(g.MIGRATION), '$m$')})") != 1:
        bad.append(f'{call}: the stored migration is not the committed one')
    if text.count(f"('rb', {H1.arr(statements(g.ROLLBACK), '$r$')})") != 1:
        bad.append(f'{call}: the stored rollback is not the committed one')
    if text.count("applied := pg_temp.run((SELECT v FROM pg_temp.t_sql WHERE k = 'mig')") != text.count('CREATE FUNCTION pg_temp.u_') // 2:
        bad.append(f'{call}: a unit does not apply the committed migration first')
    fx = o.split('$fx$;')[0]
    if (f"    AND NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version >= '{g.V}')\n" not in fx
            or f"    EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{g.PREV}')\n" not in fx
            or any(f"IS NOT DISTINCT FROM '{g.OLD_PIN[k]}'" not in fx for k in g.OLD)
            or '    AND public._cloud_erase_job_live() IS NOT TRUE\n' not in fx):
        bad.append(f'{call}: the fixture does not refuse unless {g.PREV} is applied, {g.V} absent, the bodies pinned and no live erase run')
    bad += PF.role_problems(text, call)
    bad += snapshot_problems(o, call)
    return bad


MINUS_ON_ANSWER_RE = re.compile(r"pg_temp\.(as_user|call_as|f2_reg|f2_put)\((?:[^()]|\([^()]*\))*\)\s*#?-(?![>-])\s*'")
CALL_RE = re.compile(r'pg_temp\.(as_user|call_as|f2_reg|f2_put)\(')
INLINE_READ_RE = re.compile(r'\(\s*SELECT\b[^;]*?\bFROM\s+public\.', re.S)


def snapshot_problems(helpers_text, call):
    """one statement reads one snapshot, taken before the functions it calls write: a statement that calls a product
    function and also reads a public table inline reads the state BEFORE that call (s0 of 2026-12-21, C_cloud_off)"""
    bad = []
    for fm in re.finditer(r'CREATE FUNCTION pg_temp\.(\w+)\(.*?\$h\$(.*?)\$h\$;', helpers_text, re.S):
        for st in fm.group(2).split(';'):
            if MINUS_ON_ANSWER_RE.search(st):
                bad.append(f'{call}: pg_temp.{fm.group(1)} applies a jsonb minus to a product answer, which is a text when the call raised '
                           f'(22023 cannot delete from scalar ends the unit): {" ".join(st.split())[:140]!r}')
            if CALL_RE.search(st) and INLINE_READ_RE.search(st):
                bad.append(f'{call}: pg_temp.{fm.group(1)} calls a product function and reads a public table in the same statement '
                           f'(the read sees the state before the call): {" ".join(st.split())[:140]!r}')
    return bad


def race_static(text, side):
    bad = []
    o = text
    for p in PF.FORBIDDEN:
        if p == r'\bpg_sleep' and side == 'a':
            continue
        if re.search(p, o, re.I):
            bad.append(f'race {side}: forbidden: {p}')
    if re.search(r'\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+' + H1.TABLE, o):
        bad.append(f'race {side}: writes a table (the pair only takes a lock)')
    if 'NOT FOR THE STAGED SITTING' not in o.split('\n')[0]:
        bad.append(f'race {side}: not marked as outside the staged sitting')
    if not o.rstrip().endswith(f'END\n$race{side}$;') or f"RAISE EXCEPTION 'RACE-{side.upper()}-ANSWER %'" not in o:
        bad.append(f'race {side}: does not end in its answer RAISE')
    if 'COMMIT' in o or 'DO $guard4271sw$' not in o:
        bad.append(f'race {side}: COMMIT, or the test-database guard missing')
    return bad


def static_problems(files_, g):
    bad = []
    hs = {p: t for p, t in files_.items() if '/harness-4275f2-' in p}
    if sorted(hs) != sorted(f'{g.REL}/{c[2]}' for c in CALLS.values()):
        bad.append(f'harness: {len(hs)} files, expected {len(CALLS)}')
    for c, (_, _, fname) in CALLS.items():
        t = files_.get(f'{g.REL}/{fname}')
        if t is not None:
            bad += static_one(t, c, g)
    for s, fname in RACE.items():
        t = files_.get(f'{g.REL}/{fname}')
        bad += race_static(t, s) if t is not None else [f'race {s}: missing']
    names = check_names(g)
    muts = mutations(g)
    placed = [u for c in CALLS.values() for u in c[0]]
    if sorted(placed) != sorted(muts) or len(set(placed)) != len(placed):
        bad.append('harness: every mutation must be placed in exactly one call')
    for u, (stmt, rbt, red, _) in muts.items():
        if not stmt and rbt == g.ROLLBACK:
            bad.append(f'{u}: the mutation changes nothing')
        for c in red:
            if c not in names:
                bad.append(f'{u}: names a check that does not exist: {c}')
    if len(set(names)) != len(names):
        bad.append('duplicate check names')
    return bad


def footprint(g):
    text = '\n'.join(t for p, t in files(g).items() if '/harness-' in p)
    o = own(text)
    ins = sorted({m.group(1) for m in re.finditer(r'\bINSERT\s+INTO\s+' + H1.TABLE, o)})
    upd = sorted({m.group(1) for m in re.finditer(r'(?<!DO )\bUPDATE\s+' + H1.TABLE, o)})
    dele = sorted({m.group(1) for m in re.finditer(r'\bDELETE\s+FROM\s+' + H1.TABLE, o)})
    return '\n'.join([
        f'calls: {len(CALLS)} (' + ', '.join(f'{c} {CALLS[c][2]} ~{CALLS[c][1]} s' for c in CALLS) + '); each ends in RAISE (rolled back)',
        'harness writes directly (INSERT): ' + ', '.join(ins),
        'harness writes directly (UPDATE): ' + (', '.join(upd) or 'none'),
        'harness writes directly (DELETE): ' + (', '.join(dele) or 'none'),
        'through product functions: ' + '; '.join(f'{t} ({w})' for t, w in sorted(PRODUCT_WRITES.items())),
        'DDL per unit, undone with the unit: the migration under test, the unit\'s statement, the rollback under test '
        '(ACCESS EXCLUSIVE on cloud_message_files for the CHECK, SHARE ROW EXCLUSIVE for the trigger, about 1 s per unit)',
        'shared rows written inside each unit (undone at its end): public.cloud_release_switches (the one switch row); '
        'public.cloud_blob_erase_runs gets one row of this call (the live indicator), inside units only',
        f'not for the staged sitting: {", ".join(RACE.values())} (two sessions; a lock only, no write)',
    ])


# ------------------------------------------------------------------------------------------------ judge
def extract(text):
    out, errs, seen = {}, [], set()
    parts = [text] + [P.unwrap(l) for l in text.split('\n') if l.strip().startswith('{')]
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
    return out, errs


def judge(text, g, want=None, green_ok=False):
    calls = [want] if want else list(CALLS)
    ans, bad = extract(text)
    lines = []
    names = check_names(g)
    muts = mutations(g)
    if not ans and not bad:
        return [f'no {MARK} in the answers'], lines
    for c in calls:
        a = ans.get(c)
        if not isinstance(a, dict):
            bad.append(f'{c}: no answer')
            continue
        meta, base, units = a.get('meta') or {}, a.get('base') or {}, a.get('units') or {}
        lines.append(f"{c}: total {meta.get('total_s')} s; fixture {meta.get('fixture_ms')} ms; base {base.get('base_ms')} ms; units ms {json.dumps(meta.get('unit_ms'))}")
        if meta.get('migration_md5') != g.MIG_MD5:
            bad.append(f"{c}: migration md5 {meta.get('migration_md5')} is not {g.MIG_MD5}")
        live = meta.get('live') or {}
        for k in g.OLD:
            if live.get(g.OLD[k][2]) != g.OLD_PIN[k]:
                bad.append(f"{c}: {k} was {live.get(g.OLD[k][2])} at the start, not {g.OLD_PIN[k]}")
        if live.get(g.PURGE_SIG) != g.PURGE_PIN:
            bad.append(f"{c}: the purge was {live.get(g.PURGE_SIG)} at the start, not {g.PURGE_PIN}")
        if a.get('main_err'):
            bad.append(f"{c}: main block error: {str(a.get('main_err'))[:200]}")
        if base.get('files_u') != FIX_FILES or base.get('erase_live') is not False:
            bad.append(f"{c}: base files {base.get('files_u')} (want {FIX_FILES}), erase live {base.get('erase_live')} (want false)")
        writes = meta.get('writes')
        if not isinstance(writes, dict) or not writes:
            bad.append(f'{c}: no write counts (the footprint is unmeasured)')
        else:
            extra = sorted(set(writes) - DB_WRITES)
            if extra:
                bad.append(f'{c}: wrote tables outside the listed footprint: {extra}')
            lines.append(f"{c}: tables written (rolled back): {', '.join(sorted(writes))}")
        for u in ['clean'] + CALLS[c][0]:
            got = units.get(u)
            if not isinstance(got, dict):
                bad.append(f'{c} {u}: {str(got)[:200]}')
                continue
            lines.append(f"{c} {u}: " + ('all checks' if u == 'clean' else ', '.join(f'{k} red' for k in names if k in got and got[k] != 'PASS') or 'none red'))
            if u == 'clean':
                bad += [f'{c} clean: {k} missing' for k in names if k not in got]
                bad += [f'{c} clean: {k} {got[k][:200]}' for k in names if k in got and got[k] != 'PASS']
                continue
            for k in ('T_applied', 'T_live'):
                if got.get(k) != 'PASS':
                    bad.append(f'{c} {u}: the mutation is not in place ({k} {str(got.get(k))[:120]})')
            if green_ok:
                continue
            for k in muts[u][2]:
                if k not in got:
                    bad.append(f'{c} {u}: {k} missing')
                elif got[k] == 'PASS':
                    bad.append(f'{c} {u}: {k} stayed green (not a control)')
    return bad, lines


# ------------------------------------------------------------------------------------------------ selftest
def planted(g):
    names = check_names(g)
    muts = mutations(g)
    out = {}
    for c, (us, _, _) in CALLS.items():
        units = {'clean': {k: 'PASS' for k in names}}
        for u in us:
            units[u] = {k: ('FAIL: x' if k in muts[u][2] else 'PASS') for k in names}
        base = {'files_u': FIX_FILES, 'erase_live': False, 'trigger_today': 'x', 'base_ms': 900}
        out[c] = {'meta': {'call': c, 'migration_md5': g.MIG_MD5, 'live': {**{g.OLD[k][2]: g.OLD_PIN[k] for k in g.OLD}, g.PURGE_SIG: g.PURGE_PIN},
                           'total_s': 12, 'writes': {t: {'ins': 1} for t in sorted(DB_WRITES)}},
                  'main_err': None, 'base': base, 'units': units}
    return out


def wrap(answers):
    return '\nkt-sql: HTTP 400\n'.join(f'ERROR: P0001: {MARK} ' + json.dumps(a) for a in answers.values())


def mutate(answers, path, value):
    a = json.loads(json.dumps(answers))
    cur = a
    for p in path[:-1]:
        cur = cur[p]
    if value is KeyError:
        del cur[path[-1]]
    else:
        cur[path[-1]] = value
    return a


def static_plants(g):
    base = g.all_files()
    mk = g.MIG
    hk = f'{g.REL}/{CALLS["c1"][2]}'
    rk = f'{g.REL}/{RACE["b"]}'
    sub = lambda k, old, new: {**base, k: g.edit(base[k], old, new, 'plant')}
    tail = f"  RAISE EXCEPTION '{MARK} %', fin;"
    lock = "FOR NO KEY UPDATE;        /*LOCK:register*/"
    return [
        ('migration names mcp_settings', 'names mcp_settings', sub(mk, "SET LOCAL lock_timeout = '3s';\n", "SET LOCAL lock_timeout = '3s';\nSELECT 1 FROM public.mcp_settings;\n")),
        ('register locks the settings row FOR SHARE (race)', 'race rule', sub(mk, lock, "FOR SHARE;        /*LOCK:register*/")),
        ('quota in integer', 'not computed in bigint', sub(mk, f'public._cloud_file_quota_mb(p_user_id)::bigint * {g.QUOTA_UNIT}', f'public._cloud_file_quota_mb(p_user_id) * {g.QUOTA_UNIT}')),
        ('quota rule removes', 'quota rule writes', sub(mk, "                            'reason', v_reason, 'allowed', v_reason IS NULL);",
                                                         "                            'reason', v_reason, 'allowed', v_reason IS NULL);\n  DELETE FROM public.cloud_blobs b WHERE false;")),
        ('grant to authenticated', 'a GRANT other than', sub(mk, "REVOKE ALL ON FUNCTION public._cloud_files_gate(uuid, uuid) FROM PUBLIC, anon, authenticated, service_role;\n",
                                                              "REVOKE ALL ON FUNCTION public._cloud_files_gate(uuid, uuid) FROM PUBLIC, anon, authenticated, service_role;\nGRANT EXECUTE ON FUNCTION public._cloud_files_gate(uuid, uuid) TO authenticated;\n")),
        ('rollback restores a body one character off', 'restore is not', sub(f'{g.REL}/rollback-{g.V}.sql', '/*BODY:4263-s1*/', '/*BODY:4263-s2*/')),
        ('harness: set_config of session_replication_role', 'set by set_config()', sub(hk, tail, "  PERFORM set_config('session_replication_role', 'origin', true);\n" + tail)),
        ('harness: SET LOCAL session_replication_role inside a function', 'inside a function',
         sub(hk, 'CREATE FUNCTION pg_temp.f2_ledger(v text) RETURNS boolean LANGUAGE plpgsql VOLATILE AS $h$\nBEGIN\n',
             'CREATE FUNCTION pg_temp.f2_ledger(v text) RETURNS boolean LANGUAGE plpgsql VOLATILE AS $h$\nBEGIN\n  SET LOCAL session_replication_role = origin;\n')),
        ('harness: a write outside the footprint', 'outside the listed tables', sub(hk, tail, "  INSERT INTO public.org_deals (organization_id) VALUES (NULL);\n" + tail)),
        ('harness: an unkeyed UPDATE', 'not keyed to rows', sub(hk, tail, "  UPDATE public.cloud_autosave_settings SET files_enabled = false WHERE true;\n" + tail)),
        ('harness: the erase job invoked', 'erase job', sub(hk, tail, "  PERFORM public.cloud_blob_erase_invoke();\n" + tail)),
        ('harness: a COMMIT', ': COMMIT', sub(hk, tail, "  COMMIT;\n" + tail)),
        ('harness: a pg_sleep', 'pg_sleep', sub(hk, tail, "  PERFORM pg_sleep(1);\n" + tail)),
        ('harness: the answer RAISE made a NOTICE', 'unconditional answer RAISE', sub(hk, tail, tail.replace('RAISE EXCEPTION', 'RAISE NOTICE'))),
        ('harness: statement_timeout 120s', 'statement_timeout', sub(hk, f"SET LOCAL statement_timeout = '{TIMEOUT}';", "SET LOCAL statement_timeout = '120s';")),
        ('harness: the fixture precondition inverted', 'the fixture does not refuse',
         sub(hk, f"    AND NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version >= '{g.V}')\n",
             f"    AND EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version >= '{g.V}')\n")),
        ('harness: DDL in the call text', 'DDL on a public object', sub(hk, tail, "  DROP TRIGGER x ON public.cloud_message_files;\n" + tail)),
        ('harness: a temp object under a switched role', 'ROLE', sub(hk, "    EXECUTE q INTO j;\n", "    EXECUTE q INTO j;\n    PERFORM pg_temp.claims(NULL);\n")),
        ('mcp_reader expected unable to execute a function granted to authenticated', 'membership row',
         sub(mk, "('public.cloud_register_blob(uuid,uuid,text,bigint,text) execute mcp_reader', has_function_privilege('mcp_reader', pg_catalog.to_regprocedure('public.cloud_register_blob(uuid,uuid,text,bigint,text)'), 'EXECUTE') = true)",
                 "('public.cloud_register_blob(uuid,uuid,text,bigint,text) execute mcp_reader', has_function_privilege('mcp_reader', pg_catalog.to_regprocedure('public.cloud_register_blob(uuid,uuid,text,bigint,text)'), 'EXECUTE') = false)")),
        ('an mcp_ function in the migration names a write function', 'read path',
         sub(mk, "-- ============================================================================ post-check\n",
             "CREATE OR REPLACE FUNCTION public._mcp_fx_probe() RETURNS void LANGUAGE sql AS $fn$ SELECT public.cloud_confirm_blob(NULL, NULL, NULL) $fn$;\n"
             "-- ============================================================================ post-check\n")),
        ('the post-check without the catalog read-path row', 'read-path rule from the catalog',
         sub(mk, "    ('no mcp_reader-owned or mcp_ function names a write function', ", "    ('no mcp_reader-owned or mcp_ function names a write fn', ")),
        ('harness: a call and an inline read in one statement', 'same statement',
         sub(hk, "    r := jsonb_build_object('answer', pg_temp.as_user('U', format('SELECT public.set_my_cloud_autosave(%L::uuid, false, NULL::integer, %L::uuid)',\n"
                 "                                                                  pg_temp.s('U'), pg_temp.s('IA'))) ->> 'success');\n",
             "    r := jsonb_build_object('answer', pg_temp.as_user('U', format('SELECT public.set_my_cloud_autosave(%L::uuid, false, NULL::integer, %L::uuid)',\n"
             "                                                                  pg_temp.s('U'), pg_temp.s('IA'))) ->> 'success',\n"
             "                            'files', (SELECT count(*) FROM public.cloud_message_files x WHERE x.owner_user_id = pg_temp.f('U')));\n")),
        ('harness: a jsonb minus on a register answer', 'jsonb minus',
         sub(hk, "'register', pg_temp.f2_keys(pg_temp.f2_reg('gate:' || c.k, 1000)),", "'register', pg_temp.f2_reg('gate:' || c.k, 1000) - 'storage_path' - 'blob_id',")),
        ('migration: a reader reaches a write function through a helper', 'reaches',
         sub(mk, "-- ============================================================================ post-check\n",
             "CREATE OR REPLACE FUNCTION public._mcp_fx_probe() RETURNS void LANGUAGE sql AS $fn$ SELECT public._cloud_fx_helper() $fn$;\n"
             "CREATE OR REPLACE FUNCTION public._cloud_fx_helper() RETURNS void LANGUAGE sql AS $fn$ SELECT public.cloud_tombstone(NULL, NULL, NULL, NULL) $fn$;\n"
             "-- ============================================================================ post-check\n")),
        ('race: B writes a table', 'writes a table', sub(rk, "  t0 := clock_timestamp();\n", "  t0 := clock_timestamp();\n  UPDATE public.cloud_blobs SET size_bytes = 1 WHERE false;\n")),
        ('race: B sleeps', 'pg_sleep', sub(rk, "  t0 := clock_timestamp();\n", "  t0 := clock_timestamp();\n  PERFORM pg_sleep(1);\n")),
    ]


def selftest(g, green_ok=False):
    names = check_names(g)
    muts = mutations(g)
    good = planted(g)
    first = CALLS['c1'][0][0]
    J = lambda text, want=None: judge(text, g, want, green_ok)[0]
    cases = [
        ('five good answers', good, None, False),
        ('only s0, judged as s0', {'s0': good['s0']}, 's0', False),
        ('s0 alone judged as all calls', {'s0': good['s0']}, None, True),
        ('another migration md5', mutate(good, ['c2', 'meta', 'migration_md5'], '0' * 32), None, True),
        ('a function not at its pin at the start', mutate(good, ['c1', 'meta', 'live', g.OLD['register'][2]], '0' * 32), None, True),
        ('the purge not at its pin at the start', mutate(good, ['c4', 'meta', 'live', g.PURGE_SIG], '0' * 32), None, True),
        ('a clean check red', mutate(good, ['c1', 'units', 'clean', 'C_gate_register'], 'FAIL: x'), None, True),
        ('a clean check missing', mutate(good, ['c2', 'units', 'clean', 'C_rb_restored'], KeyError), None, True),
        ('a mutation that stays green', mutate(good, ['c1', 'units', first, muts[first][2][0]], 'PASS'), None, True),
        ('a mutation not in place', mutate(good, ['c5', 'units', 'M_tomb_file_off', 'T_live'], 'FAIL: md5'), None, True),
        ('a mutation that did not apply', mutate(good, ['c1', 'units', first, 'T_applied'], 'FAIL: ERR'), None, True),
        ('a unit errored', mutate(good, ['c7', 'units', 'M_purge_no_fence'], 'ERROR 42601 x'), None, True),
        ('a unit skipped for time', mutate(good, ['c4', 'units', 'M_quota_removes'], 'SKIPPED: the call has run 38.4 s'), None, True),
        ('a main-block error', mutate(good, ['c1', 'main_err'], 'ERROR 42501 x'), None, True),
        ('the erase job was live before the call', mutate(good, ['c1', 'base', 'erase_live'], True), None, True),
        ('the fixture files differ', mutate(good, ['c3', 'base', 'files_u'], 6), None, True),
        ('a write outside the footprint', mutate(good, ['s0', 'meta', 'writes', 'public.org_deals'], {'ins': 1}), None, True),
        ('no write counts', mutate(good, ['s0', 'meta', 'writes'], KeyError), None, True),
        ('a missing call', mutate(good, ['c4'], KeyError), None, True),
        ('no answer', None, None, True),
    ]
    wrong = 0
    for what, answers, want, expect_bad in cases:
        got = bool(J('kt-sql: HTTP 200' if answers is None else wrap(answers), want))
        ok = got == expect_bad
        wrong += 0 if ok else 1
        print(('ok  ' if ok else 'BAD ') + what + (' (problems found)' if got else ' (clean)'))
    call_of = {u: c for c, (us, _, _) in CALLS.items() for u in us}
    one = [(u, k) for u, m in muts.items() for k in m[2]]
    missed = [f'{u}: only {k} stays green' for u, k in one if not J(wrap(mutate(good, [call_of[u], 'units', u, k], 'PASS')))]
    wrong += len(missed)
    print(f'ok  each named check alone staying green is caught ({len(one)} plants)' if not missed else 'BAD ' + '; '.join(missed))
    clean_live = live_want(g, '')
    origs = {**{re.search(r'FUNCTION public\.(\w+)\(', s).group(1): s for s in g.NEW_STMT.values()},
             **{n: s for n, (_, s) in g.FN.items()}, '_cloud_todo_purge_deal': g.PURGE_STMT, 'mcp_get_message': g.G1.NEW_STMT['get_tool']}
    for u, (stmt, rbt, red, why) in muts.items():
        m = re.search(r'CREATE OR REPLACE FUNCTION public\.(\w+)\(', stmt)
        before = origs[m.group(1)] if m else (g.TRIGGER_SQL if 'TRIGGER' in stmt else '')
        diff = [l for l in difflib.unified_diff(before.split('\n'), stmt.split('\n'), lineterm='', n=0) if l[:1] in '+-' and l[:3] not in ('+++', '---')]
        diff += [l for l in difflib.unified_diff(g.ROLLBACK.split('\n'), rbt.split('\n'), lineterm='', n=0) if l[:1] in '+-' and l[:3] not in ('+++', '---')]
        changed = live_want(g, stmt) != clean_live or rbt != g.ROLLBACK
        if not diff or not red or not changed:
            wrong += 1
            print(f'BAD {u}: the mutation did not apply (diff {len(diff)} lines, live changed {changed})')
            continue
        print(f'MUTATION APPLIED {u} -> red {", ".join(red)} ({why})')
        for l in diff[:6]:
            print('    ' + l.rstrip()[:150])
    for what, rule, plant in static_plants(g):
        got = [p for p in g.static_problems(plant) if rule in p]
        ok = bool(got)
        wrong += 0 if ok else 1
        print(('STATIC RED ' if ok else 'BAD static rule did not fire: ') + what + (f': {got[0][:100]}' if got else f' (wanted: {rule})'))
    listing = ([os.path.basename(p) for p in g.all_files() if p.startswith(g.REL + '/')]
               + [os.path.basename(p) for p in g.G1.all_files() if p.startswith(g.REL + '/')]
               + [os.path.basename(p) for p in PF.PATHS.values()] + ['README.md', 'gen_f1.py', 'gen_f2.py'])
    for what, extra, expect in (('every .sql the three generators write is owned', [], False), ('a stray .sql in the folder is flagged', ['zz-stray.sql'], True)):
        got = bool(g.stray_sql(g.all_files(), listing + extra))
        wrong += 0 if got == expect else 1
        print(('STATIC RED ' if got and expect else 'ok  ' if got == expect else 'BAD ') + what)
    print(f'checks per unit: {len(names)}; mutation units: {len(muts)}; calls: {", ".join(CALLS)}')
    print('selftest: ' + ('OK' if not wrong else f'{wrong} misjudged'))
    return 1 if wrong else 0
