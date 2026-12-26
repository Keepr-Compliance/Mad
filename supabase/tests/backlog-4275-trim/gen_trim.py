#!/usr/bin/env python3
"""BACKLOG-4275 q31: migration 20270103100000 "quota trim" and its rolled-back controls.

Writes (python3 -I gen_trim.py):
  supabase/migrations/20270103100000_backlog_4275_quota_trim.sql       the migration
  supabase/tests/backlog-4275-trim/apply-20270103100000.sql            the migration text unchanged, then its ledger row
  supabase/tests/backlog-4275-trim/rollback-20270103100000.sql         the claim put back byte for byte, the new objects
                                                                       dropped, the ledger row deleted
  supabase/tests/backlog-4275-trim/postcheck-20270103100000.sql        read-only: the state after the apply
  supabase/tests/backlog-4275-trim/harness-4275trim-*.sql              staged rolled-back calls (WRITTEN, NOT SENT)
  supabase/tests/backlog-4275-trim/race-4275trim-*.sql                 the two-session files (WRITTEN, NOT SENT; not for
                                                                       the staged sitting)

What the migration does:
  - _cloud_file_trim_limit_mb(person): the strict limit reader. A number only when the person is licensed and the value
    is a well-formed plan or override value above 0 from an unambiguous source, equal to the one the upload gate uses;
    else NULL, and NULL never deletes.
  - _cloud_file_stored_bytes(person): uploaded, unfenced blobs that a live file row holds.
  - _cloud_files_trim(max blobs): people over their limit for 24 hours lose their oldest online copies until they fit.
  - cloud_blob_erase_claim: the trim is the first step of its live branch.
  - Columns cloud_message_files.trimmed_at, cloud_autosave_settings.files_over_since, files_over_limit_mb and
    files_over_seen_at.

  python3 -I gen_trim.py                 write the files
  python3 -I gen_trim.py check           regenerate in memory; fail if any written file differs or a static rule is red
  python3 -I gen_trim.py bodies          every body md5
  python3 -I gen_trim.py files           every written .sql with its md5, lock class and expected answer (the send list)
  python3 -I gen_trim.py footprint       what the harness calls write, for the send note
  python3 -I gen_trim.py judge <answers> [s0]   verdict on the saved answers (all calls, or s0 alone)
  python3 -I gen_trim.py selftest [--control-green-ok]

RENUMBERING: the version is V below (day block 20270103 is reserved for this item). Every file name and text follows it.
"""
import hashlib
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4275-trim'
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
lit = lambda s: "'" + s.replace("'", "''") + "'"

V = '20270103100000'
NAME = 'backlog_4275_quota_trim'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
PREV = '20261221115000'        # the last BACKLOG-4275 migration: must be applied
M_M1 = 'supabase/migrations/20261203100000_backlog_4271_message_layout.sql'
M_S0 = 'supabase/migrations/20261112190000_backlog_4236_cloud_autosave_schema.sql'
M_BILL = 'supabase/migrations/20261011230913_backlog_3845_billing_foundation.sql'
M_F1 = 'supabase/migrations/20261221100000_backlog_4275_files_gate.sql'

for _d in ('backlog-4276', 'backlog-4275'):
    sys.path.insert(0, os.path.join(REPO, 'supabase', 'tests', _d))
sys.path.insert(0, HERE)
from gen_t1 import edit  # noqa: E402
import gen_f3 as G3  # noqa: E402

G2, G1 = G3.G2, G3.G1
stmt_of, prosrc, fp, exec_rows = G3.stmt_of, G3.prosrc, G3.fp, G3.exec_rows


def last_file(name):
    """the last migration before V that defines public.<name>"""
    hit = None
    for f in sorted(os.listdir(os.path.join(REPO, 'supabase', 'migrations'))):
        if f.endswith('.sql') and f[:14] < V and f'CREATE OR REPLACE FUNCTION public.{name}(' in rd('supabase/migrations/' + f):
            hit = 'supabase/migrations/' + f
    return hit


# ------------------------------------------------------------------------------------------------ the claim today
CLAIM = 'cloud_blob_erase_claim'
CLAIM_SIG = 'public.cloud_blob_erase_claim(boolean,integer,integer)'
OLD_CLAIM = stmt_of(M_M1, CLAIM)
OLD_CLAIM_PIN = md5(prosrc(OLD_CLAIM))
assert last_file(CLAIM) == M_M1, last_file(CLAIM)
assert OLD_CLAIM_PIN == '3ddf2b6857085524aca99bbc2ee5a7b6', OLD_CLAIM_PIN   # the pin of the cumulative post-checks
CLAIM_GRANTS = OLD_CLAIM[OLD_CLAIM.index('\nREVOKE ALL ON FUNCTION') + 1:]
assert CLAIM_GRANTS.count('\n') == 2 and CLAIM_GRANTS.endswith('TO service_role;\n'), CLAIM_GRANTS

# functions the new ones rest on, unchanged by this migration: pinned by the pre-check
RELY = {  # name -> (file of its last definition, signature)
    '_cloud_file_quota_mb': (M_F1, 'public._cloud_file_quota_mb(uuid)'),
    '_cloud_autosave_license': (M_S0, 'public._cloud_autosave_license(uuid)'),
    '_override_effective': (M_BILL, 'public._override_effective(jsonb)'),
    '_cloud_fence_unreferenced': (M_M1, 'public._cloud_fence_unreferenced(uuid,uuid[])'),
}
for _n, (_f, _) in RELY.items():
    assert last_file(_n) == _f, (_n, last_file(_n))
RELY_PIN = {n: md5(prosrc(stmt_of(f, n))) for n, (f, _) in RELY.items()}

# ------------------------------------------------------------------------------------------------ the new functions
WAIT = '24 hours'
GAP = '3 hours'        # the clock restarts when the person was not seen over for longer than this (the job runs hourly)
BUDGET = '3 seconds'   # the trim starts no further person after this; the API login role's statement_timeout is 8 s
FN = {}  # name -> (signature as pg_proc prints it, statement)
FN['_cloud_file_trim_limit_mb'] = ('public._cloud_file_trim_limit_mb(uuid)', """-- The attachment limit in MB that may delete online copies, or NULL: never delete. Strict where _cloud_file_quota_mb is
-- forgiving. NULL, never a default or a fallback, when: no licence; the person's first assignment (not revoked, not ended)
-- is not the one their licence comes from (its brokerage or membership is suspended and another licence took over); no
-- organization plan; no plan row; an override that is there but malformed or past its paid_through (the plan value does
-- not stand in for it); a value that is not 1 to 9 digits; a value of 0. The number must equal the one the upload gate
-- uses (_cloud_file_quota_mb), which keeps its own rules: uploads are refused as before.
-- An error is raised to the caller, not answered. Caller: the erase job (service_role); no API role may execute it.
CREATE OR REPLACE FUNCTION public._cloud_file_trim_limit_mb(p_user_id uuid)
RETURNS integer LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path = '' AS $fn$
DECLARE v_lic record; v_first uuid; v_feat uuid; v_plan record; v_ovr jsonb; v_txt text;
BEGIN
  IF auth.role() IS DISTINCT FROM 'service_role' THEN                                             /*LIMIT:caller*/
    RAISE EXCEPTION 'service_role only' USING ERRCODE = '42501';
  END IF;
  SELECT l.licensed, l.organization_id INTO v_lic FROM public._cloud_autosave_license(p_user_id) l;
  IF v_lic.licensed IS NOT TRUE OR v_lic.organization_id IS NULL THEN                             /*LIMIT:licence*/
    RETURN NULL;
  END IF;
  SELECT a.organization_id INTO v_first
    FROM public.member_addons a JOIN public.organizations o ON o.id = a.organization_id
   WHERE a.user_id = p_user_id AND a.addon_key = 'cloud_autosave' AND a.revoked_at IS NULL
     AND (a.ends_at IS NULL OR a.ends_at > now()) AND o.personal_owner_user_id IS NULL
   ORDER BY a.assigned_at, a.organization_id
   LIMIT 1;
  IF v_first IS NOT NULL AND v_first IS DISTINCT FROM v_lic.organization_id THEN                  /*LIMIT:first_licence*/
    RETURN NULL;
  END IF;
  SELECT f.id INTO v_feat FROM public.feature_definitions f WHERE f.key = 'cloud_file_quota_mb';
  SELECT op.plan_id, op.feature_overrides INTO v_plan
    FROM public.organization_plans op JOIN public.plans p ON p.id = op.plan_id
   WHERE op.organization_id = v_lic.organization_id;
  IF NOT FOUND OR v_feat IS NULL THEN                                                             /*LIMIT:plan*/
    RETURN NULL;
  END IF;
  IF v_plan.feature_overrides IS NOT NULL AND jsonb_typeof(v_plan.feature_overrides) IS DISTINCT FROM 'object' THEN   /*LIMIT:overrides_shape*/
    RETURN NULL;
  END IF;
  v_ovr := v_plan.feature_overrides -> 'cloud_file_quota_mb';
  IF v_ovr IS NOT NULL AND jsonb_typeof(v_ovr) IS DISTINCT FROM 'object' THEN                     /*LIMIT:override_shape*/
    RETURN NULL;
  END IF;
  IF v_ovr IS NOT NULL AND public._override_effective(v_ovr) IS NOT TRUE THEN                     /*LIMIT:override_ended*/
    RETURN NULL;
  END IF;
  IF v_ovr IS NOT NULL THEN                                                                       /*LIMIT:source*/
    v_txt := v_ovr ->> 'value';
  ELSE
    SELECT pf.value INTO v_txt FROM public.plan_features pf WHERE pf.plan_id = v_plan.plan_id AND pf.feature_id = v_feat;
  END IF;
  IF (v_txt ~ '^[0-9]{1,9}$') IS NOT TRUE THEN                                                    /*LIMIT:parse*/
    RETURN NULL;
  END IF;
  IF v_txt::integer < 1 THEN                                                                      /*LIMIT:zero*/
    RETURN NULL;
  END IF;
  IF v_txt::integer IS DISTINCT FROM public._cloud_file_quota_mb(p_user_id) THEN                  /*LIMIT:same_as_gate*/
    RETURN NULL;
  END IF;
  RETURN v_txt::integer;
END
$fn$;
REVOKE ALL ON FUNCTION public._cloud_file_trim_limit_mb(uuid) FROM PUBLIC, anon, authenticated, service_role;
""")
FN['_cloud_file_stored_bytes'] = ('public._cloud_file_stored_bytes(uuid)', """-- The bytes the trim measures against the limit: the person's uploaded, unfenced blobs that a live file row holds, each
-- blob once. A fenced blob is already on its way out: counting it would make the next run delete more than needed.
CREATE OR REPLACE FUNCTION public._cloud_file_stored_bytes(p_user_id uuid)
RETURNS bigint LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $fn$
  SELECT coalesce(sum(b.size_bytes), 0)::bigint FROM public.cloud_blobs b
   WHERE b.owner_user_id = p_user_id
     AND b.uploaded_at IS NOT NULL AND b.purge_requested_at IS NULL                               /*STORED:unfenced*/
     AND EXISTS (SELECT 1 FROM public.cloud_message_files f
                  WHERE f.blob_id = b.id AND f.owner_user_id = b.owner_user_id AND f.removed_at IS NULL)
$fn$;
REVOKE ALL ON FUNCTION public._cloud_file_stored_bytes(uuid) FROM PUBLIC, anon, authenticated, service_role;
""")
FN['_cloud_files_trim'] = ('public._cloud_files_trim(integer)', f"""-- Deletes online file copies of people who are over a lowered attachment limit, oldest first, until they fit. At most
-- p_max_blobs blobs per call. Called by cloud_blob_erase_claim (live runs only); no API role may execute it.
-- When: only after live runs have seen the person over the SAME limit for {WAIT}. The clock (files_over_since) starts at the
--   first live run that finds them over; it restarts when the limit is not the one it started at (files_over_limit_mb),
--   lower or higher, and when no live run saw them over in the last {GAP} (files_over_seen_at): what happened to the limit
--   in a pause is not known, so a pause never counts as waiting. It is cleared when they fit or the limit cannot be read
--   for certain (_cloud_file_trim_limit_mb NULL). A limit changed and changed back between two runs is not seen.
-- Time: no further person is started {BUDGET} after the call began (trim_out_of_time 1); the rest wait for the next run.
--   Marked people first, oldest mark first; the others in an order that differs from run to run, so none is always last.
-- What: a blob, with every live file row that holds it. Age = the date of the newest message holding the blob (sent, else
--   received, else created), not the upload time: a first upload does not go in date order.
-- Row: stays live with its name, type, size and text; blob_id NULL, not_saved_reason quota_exceeded, trimmed_at, version
--   + 1 and a NEW content_hash, so the same row sent again is applied (with the stored hash it would answer unchanged and
--   the file would never come back). trimmed_at is only meaningful while blob_id is NULL.
-- Locks: a person's settings row FOR UPDATE SKIP LOCKED (every file and blob writer takes that row first: a person who is
--   writing now is left for the next run), and only when they are over the limit or marked; then the file rows (id
--   order), then the blobs (id order).
-- An error for one person undoes that person only and is counted (trim_errors); a statement timeout or a cancel is not such
--   an error: it ends the whole claim. The answer holds counts only.
CREATE OR REPLACE FUNCTION public._cloud_files_trim(p_max_blobs integer)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path = '' AS $fn$
DECLARE
  v_t0      timestamptz := clock_timestamp();
  v_p       record;
  v_was     record;
  v_mb      integer;
  v_limit   bigint;
  v_stored  bigint;
  v_ids     uuid[];
  v_freed   bigint;
  v_n       integer;
  v_left    integer := greatest(coalesce(p_max_blobs, 0), 0);
  v_people  integer := 0;
  v_blobs   integer := 0;
  v_files   integer := 0;
  v_bytes   bigint := 0;
  v_waiting integer := 0;
  v_busy    integer := 0;
  v_errors  integer := 0;
  v_late    integer := 0;
BEGIN
  IF auth.role() IS DISTINCT FROM 'service_role' THEN                                             /*TRIM:caller*/
    RAISE EXCEPTION 'service_role only' USING ERRCODE = '42501';
  END IF;
  FOR v_p IN
    SELECT x.uid, z.files_over_since IS NOT NULL AS marked
      FROM (SELECT b.owner_user_id AS uid FROM public.cloud_blobs b
             WHERE b.uploaded_at IS NOT NULL AND b.purge_requested_at IS NULL
            UNION
            SELECT y.user_id FROM public.cloud_autosave_settings y WHERE y.files_over_since IS NOT NULL) x
      JOIN public.cloud_autosave_settings z ON z.user_id = x.uid
     ORDER BY z.files_over_since NULLS LAST, md5(x.uid::text || now()::text)
  LOOP
    IF clock_timestamp() - v_t0 >= interval '{BUDGET}' THEN                                       /*TRIM:budget*/
      v_late := 1;
      EXIT;
    END IF;
    BEGIN
      v_mb := public._cloud_file_trim_limit_mb(v_p.uid);
      IF NOT v_p.marked AND (v_mb IS NULL OR public._cloud_file_stored_bytes(v_p.uid) <= v_mb::bigint * 1048576) THEN
        CONTINUE;                                                                                /*TRIM:fits*/
      END IF;
      SELECT y.files_over_since, y.files_over_limit_mb, y.files_over_seen_at INTO v_was
        FROM public.cloud_autosave_settings y WHERE y.user_id = v_p.uid FOR UPDATE SKIP LOCKED;  /*TRIM:lock*/
      IF NOT FOUND THEN
        v_busy := v_busy + 1;
        CONTINUE;
      END IF;
      -- read again under the lock
      v_mb := public._cloud_file_trim_limit_mb(v_p.uid);
      v_limit := v_mb::bigint * 1048576;
      v_stored := public._cloud_file_stored_bytes(v_p.uid);
      IF v_mb IS NULL OR v_stored <= v_limit THEN                                                /*TRIM:edge*/
        UPDATE public.cloud_autosave_settings y SET files_over_since = NULL, files_over_limit_mb = NULL, files_over_seen_at = NULL
         WHERE y.user_id = v_p.uid;                                                              /*TRIM:clear*/
        CONTINUE;
      END IF;
      IF v_was.files_over_since IS NULL
         OR v_was.files_over_limit_mb IS DISTINCT FROM v_mb                                      /*TRIM:restart*/
         OR (v_was.files_over_seen_at >= now() - interval '{GAP}') IS NOT TRUE                    /*TRIM:gap*/
      THEN
        UPDATE public.cloud_autosave_settings y SET files_over_since = now(), files_over_limit_mb = v_mb, files_over_seen_at = now()
         WHERE y.user_id = v_p.uid;                                                              /*TRIM:start*/
        v_waiting := v_waiting + 1;
        CONTINUE;
      END IF;
      UPDATE public.cloud_autosave_settings y SET files_over_seen_at = now() WHERE y.user_id = v_p.uid;   /*TRIM:seen*/
      IF v_was.files_over_since > now() - interval '{WAIT}' THEN                                 /*TRIM:wait*/
        v_waiting := v_waiting + 1;
        CONTINUE;
      END IF;
      -- oldest first: every blob whose removal is still needed once the older ones are gone
      WITH h AS (
        SELECT b.id, b.size_bytes, max(coalesce(m.sent_at, m.received_at, m.created_at)) AS age   /*TRIM:age*/
          FROM public.cloud_blobs b
          JOIN public.cloud_message_files f ON f.blob_id = b.id AND f.owner_user_id = b.owner_user_id AND f.removed_at IS NULL
          JOIN public.cloud_messages m ON m.id = f.cloud_message_id
         WHERE b.owner_user_id = v_p.uid                                                         /*TRIM:owner*/
           AND b.uploaded_at IS NOT NULL AND b.purge_requested_at IS NULL
         GROUP BY b.id, b.size_bytes),
      o AS (
        SELECT h.id, h.size_bytes, row_number() OVER (ORDER BY h.age, h.id) AS n,
               coalesce(sum(h.size_bytes) OVER (ORDER BY h.age, h.id ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS older
          FROM h)
      SELECT coalesce(array_agg(o.id ORDER BY o.id), '{{}}'), coalesce(sum(o.size_bytes), 0)::bigint INTO v_ids, v_freed
        FROM o
       WHERE v_stored - o.older > v_limit                                                        /*TRIM:until_fits*/
         AND o.n <= v_left;                                                                      /*TRIM:cap*/
      IF cardinality(v_ids) = 0 THEN
        CONTINUE;
      END IF;
      PERFORM 1 FROM public.cloud_message_files f
       WHERE f.owner_user_id = v_p.uid AND f.blob_id = ANY (v_ids) AND f.removed_at IS NULL
       ORDER BY f.id FOR UPDATE;
      UPDATE public.cloud_message_files f
         SET blob_id = NULL, not_saved_reason = 'quota_exceeded', trimmed_at = now(), updated_at = now(), version = f.version + 1,
             content_hash = encode(sha256(convert_to('trim:' || f.version::text || ':' || f.content_hash, 'UTF8')), 'hex')   /*TRIM:hash*/
       WHERE f.owner_user_id = v_p.uid AND f.blob_id = ANY (v_ids) AND f.removed_at IS NULL;     /*TRIM:detach*/
      GET DIAGNOSTICS v_n = ROW_COUNT;
      PERFORM public._cloud_fence_unreferenced(v_p.uid, v_ids);                                  /*TRIM:fence*/
      IF v_stored - v_freed <= v_limit THEN
        UPDATE public.cloud_autosave_settings y SET files_over_since = NULL, files_over_limit_mb = NULL, files_over_seen_at = NULL
         WHERE y.user_id = v_p.uid;                                                              /*TRIM:done*/
      END IF;
      v_people := v_people + 1;
      v_blobs := v_blobs + cardinality(v_ids);
      v_files := v_files + v_n;
      v_bytes := v_bytes + v_freed;
      v_left := v_left - cardinality(v_ids);
    EXCEPTION WHEN OTHERS THEN                                                                    /*TRIM:person*/
      v_errors := v_errors + 1;
      RAISE WARNING '_cloud_files_trim: one person skipped (%)', SQLSTATE;
    END;
  END LOOP;
  RETURN jsonb_build_object('trim_people', v_people, 'trim_blobs', v_blobs, 'trim_files', v_files, 'trim_bytes', v_bytes,
                            'trim_waiting', v_waiting, 'trim_busy', v_busy, 'trim_errors', v_errors, 'trim_out_of_time', v_late);
END
$fn$;
REVOKE ALL ON FUNCTION public._cloud_files_trim(integer) FROM PUBLIC, anon, authenticated, service_role;
""")
FN_PIN = {n: md5(prosrc(s)) for n, (_, s) in FN.items()}
FN_GSIG = {n: re.search(r'REVOKE ALL ON FUNCTION (public\.\w+\([^)]*\))', s).group(1) for n, (_, s) in FN.items()}
FN_VOL = {'_cloud_file_trim_limit_mb': 's', '_cloud_file_stored_bytes': 's', '_cloud_files_trim': 'v'}

TRIM_CALL = """    -- first: people over a lowered attachment limit lose their oldest online copies (the blobs fenced here are listed
    -- below, in this run). An error undoes the trim only and is counted, and the erase goes on; a statement timeout is
    -- not caught here, so the trim keeps a time budget of its own.
    BEGIN
      v_trim := public._cloud_files_trim(p_limit);                                           /*TRIM:call*/
    EXCEPTION WHEN OTHERS THEN                                                                /*TRIM:unit*/
      v_trim := jsonb_build_object('trim_errors', 1);
    END;

"""


def _claim():
    s = OLD_CLAIM
    s = edit(s, "  v_counts jsonb;\nBEGIN\n", "  v_counts jsonb;\n  v_trim jsonb := '{}'::jsonb;\nBEGIN\n", 'claim declare')
    s = edit(s, "    -- a. messages removed more than 24 h ago (rows another call holds are skipped)\n",
             TRIM_CALL + "    -- a. messages removed more than 24 h ago (rows another call holds are skipped)\n", 'claim trim')
    s = edit(s, "  v_counts := jsonb_build_object(\n", "  v_counts := v_trim || jsonb_build_object(\n", 'claim counts')
    return s


NEW_CLAIM = _claim()
NEW_CLAIM_PIN = md5(prosrc(NEW_CLAIM))
assert NEW_CLAIM.endswith(CLAIM_GRANTS) and NEW_CLAIM[:60] == OLD_CLAIM[:60]

COLUMNS = [  # table, column, type as format_type prints it
    ('cloud_message_files', 'trimmed_at', 'timestamp with time zone'),
    ('cloud_autosave_settings', 'files_over_since', 'timestamp with time zone'),
    ('cloud_autosave_settings', 'files_over_limit_mb', 'integer'),
    ('cloud_autosave_settings', 'files_over_seen_at', 'timestamp with time zone'),
]
DDL_TYPE = {'timestamp with time zone': 'timestamptz', 'integer': 'integer'}
COLUMN_SQL = ''.join(f'ALTER TABLE public.{t} ADD COLUMN {c} {DDL_TYPE[ty]} NULL;\n' for t, c, ty in COLUMNS)

# ------------------------------------------------------------------------------------------------ pre-check and post-check
attr = lambda t, c: (f"EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass('public.{t}')"
                     f" AND a.attname = '{c}' AND NOT a.attisdropped)")
LATER = f"EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version >= '{V}')"
body_md5 = lambda sig: f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(sig)}))"

PRE = f"""DO $pre4275trim$
DECLARE bad text[] := '{{}}'; f jsonb;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{PREV}') THEN
    bad := bad || 'ledger {PREV} missing'::text;
  END IF;
  -- version order is apply order: with a later version applied, this file is renumbered above it first
  IF {LATER} THEN
    bad := bad || 'ledger {V} or a later version already present'::text;
  END IF;
  f := {fp(CLAIM_SIG)};
  IF (f ->> 'md5' = '{OLD_CLAIM_PIN}' AND f ->> 'owner' = 'postgres' AND f -> 'secdef' = 'true'::jsonb AND f ->> 'vol' = 'v'
      AND f -> 'config' = to_jsonb(ARRAY['search_path=""'])) IS NOT TRUE THEN
    bad := bad || ('{CLAIM_SIG} is ' || coalesce(f::text, 'missing') || ', expected body {OLD_CLAIM_PIN}, owner postgres');
  END IF;
""" + ''.join(f"""  IF {body_md5(sig)} IS DISTINCT FROM '{RELY_PIN[n]}' THEN
    bad := bad || '{sig} is not at body {RELY_PIN[n]}'::text;
  END IF;
""" for n, (_, sig) in RELY.items()) + f"""  IF {' OR '.join(f'pg_catalog.to_regprocedure({lit(s)}) IS NOT NULL' for s, _ in FN.values())}
     OR {' OR '.join(attr(t, c) for t, c, _ in COLUMNS)} THEN
    bad := bad || 'an object of {V} already present'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'MIGRATION {V} REFUSED, nothing changed: %', bad;
  END IF;
  PERFORM set_config('keepr.m{V}_pre', jsonb_build_object('claim', f)::text, true);
END
$pre4275trim$;
"""


def state_rows():
    """the state after the apply, readable at any time (the migration's post-check adds the pre-check comparison)"""
    rows = [f"    ('claim body', {body_md5(CLAIM_SIG)} = '{NEW_CLAIM_PIN}')",
            f"    ('claim owner definer config', (SELECT p.prosecdef AND pg_catalog.pg_get_userbyid(p.proowner) = 'postgres' AND p.provolatile = 'v'"
            f" AND p.proconfig = ARRAY['search_path=\"\"'] FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(CLAIM_SIG)})) IS TRUE)"]
    rows += exec_rows(CLAIM_SIG, {'service_role'})
    for n, (sig, _) in FN.items():
        rows.append(f"    ('{n} body owner invoker config', (SELECT f ->> 'md5' = '{FN_PIN[n]}' AND f ->> 'owner' = 'postgres' AND f -> 'secdef' = 'false'::jsonb"
                    f" AND f ->> 'vol' = '{FN_VOL[n]}' AND f -> 'config' = to_jsonb(ARRAY['search_path=\"\"']) FROM (SELECT {fp(sig)} AS f) x) IS TRUE)")
        rows += exec_rows(sig, set())
    for n, (_, sig) in RELY.items():
        rows.append(f"    ('{n} unchanged', {body_md5(sig)} = '{RELY_PIN[n]}')")
    for t, c, ty in COLUMNS:
        rows.append(f"    ('column {t}.{c}', (SELECT pg_catalog.format_type(a.atttypid, a.atttypmod) = '{ty}' AND NOT a.attnotnull AND NOT a.atthasdef"
                    f" FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass('public.{t}') AND a.attname = '{c}' AND NOT a.attisdropped) IS TRUE)")
        # by attribute number: naming a missing column would raise instead of answering
        num = (f"(SELECT a.attnum FROM pg_catalog.pg_attribute a WHERE a.attrelid = pg_catalog.to_regclass('public.{t}')"
               f" AND a.attname = '{c}' AND NOT a.attisdropped)")
        for r in ('anon', 'authenticated', 'service_role', 'mcp_reader'):
            rows.append(f"    ('column {t}.{c} not writable by {r}', (has_column_privilege('{r}', pg_catalog.to_regclass('public.{t}')::oid, {num}, 'INSERT')"
                        f" OR has_column_privilege('{r}', pg_catalog.to_regclass('public.{t}')::oid, {num}, 'UPDATE')) = false)")
    return rows


POST_ROWS = (["    ('pre-check facts read', pre IS NOT NULL)",
              f"    ('claim owner, mode, config, ACL as before', ({fp(CLAIM_SIG)} - 'md5') = (pre -> 'claim') - 'md5')"] + state_rows())
POST = (f"DO $post4275trim$\nDECLARE pre jsonb := nullif(current_setting('keepr.m{V}_pre', true), '')::jsonb; bad text[];\nBEGIN\n"
        "  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n" + ',\n'.join(POST_ROWS) + "\n  ) c(k, ok)\n"
        "   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n"
        f"    RAISE EXCEPTION 'POST-CHECK {V} FAILED: %', bad;\n  END IF;\nEND\n$post4275trim$;\n")

HEADER = f"""-- ============================================================================
-- Migration {V}: online file copies over a lowered attachment limit (BACKLOG-4275)
--
-- A person whom live runs have seen over the same attachment limit for {WAIT} loses their oldest online file copies until
--   they fit. A limit whose source is not certain, or of 0, deletes nothing. The file rows stay, with name, type, size and
--   text. An upload that does not fit is still refused.
-- New: _cloud_file_trim_limit_mb(uuid) (the limit, or NULL when it is not certain: NULL never deletes),
--   _cloud_file_stored_bytes(uuid), _cloud_files_trim(integer). No API role may execute any of them.
-- Columns, nullable, no default: cloud_message_files.trimmed_at; cloud_autosave_settings.files_over_since,
--   files_over_limit_mb, files_over_seen_at. Written by _cloud_files_trim only.
-- Replaced (same signature, owner, settings, grants): cloud_blob_erase_claim: the trim is the first step of a live run; its
--   counts (trim_*) are in the run row. A dry run trims nothing.
--
-- ACID. Atomic: the claim is one transaction. The trim is a unit in it (an error undoes the trim, the erase goes on), and
--   each person is a unit in the trim. A statement timeout or a cancel is not caught by either unit: it undoes the whole
--   claim, erase steps included, and the next run starts over. So the trim starts no further person after {BUDGET}; one
--   person's work (at most p_limit blobs) and the first read of who holds files are not cut short. A person's
--   rows, blobs and clock change together or not at all. Isolation: the
--   settings row FOR UPDATE SKIP LOCKED, which every file and blob writer takes first; the limit and the bytes are read
--   again under it. An upload that started first makes the trim skip that person; one that starts after waits for the
--   claim to commit. Lock order: settings, file rows (id order), blobs (id order). Consistency: no live row keeps a blob
--   that is fenced here; a blob is fenced only when no row holds it. Durable at the claim's commit; the bytes are removed
--   after it, by the existing steps of the same run.
-- Locks until commit: ACCESS EXCLUSIVE on cloud_message_files and cloud_autosave_settings (ADD COLUMN, nullable, no
--   default: no rewrite, no scan); the pg_proc row of the claim. lock_timeout 3s first: a lock not obtained in 3 seconds
--   fails the migration and nothing is applied.
-- Pre-check: {PREV} in the ledger, no version from {V} on; the claim and the four functions the new ones call at
--   their pinned bodies; no object of this migration present. Post-check: the new bodies, owners, settings, EXECUTE per
--   role; the columns.
-- Rollback: {REL}/rollback-{V}.sql. Generated by {REL}/gen_trim.py; do not hand-edit.
-- ============================================================================

SET LOCAL lock_timeout = '3s';
"""


def migration():
    return (HEADER + '\n' + PRE + '\n'
            + '-- ============================================================================ columns\n' + COLUMN_SQL + '\n'
            + '-- ============================================================================ the limit, the bytes, the trim (owner postgres)\n'
            + '\n'.join(s for _, s in FN.values()) + '\n'
            + '-- ============================================================================ the erase job calls it\n'
            + NEW_CLAIM + '\n'
            + '-- ============================================================================ post-check\n' + POST)


MIGRATION = migration()
MIG_MD5 = md5(MIGRATION)

APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen_trim.py; do not hand-edit) marker: pre4275trim\n"
         f"-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n"
         "-- Re-run: the pre-check refuses (the ledger row is present).\n\n"
         + MIGRATION + "\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
         f"VALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

POSTCHECK = (f"-- postcheck-{V}.sql (generated by {REL}/gen_trim.py; do not hand-edit). READ ONLY: one SELECT.\n"
             f"-- Run after the apply of {V}. Pass: all_ok true, failed [].\n"
             "SELECT jsonb_build_object('all_ok', bool_and(c.ok IS TRUE), 'checks', count(*),\n"
             "         'failed', coalesce(jsonb_agg(c.k ORDER BY c.k) FILTER (WHERE c.ok IS NOT TRUE), '[]'::jsonb)) AS postcheck\n"
             "  FROM (VALUES\n"
             + ',\n'.join(state_rows() + [f"    ('ledger row', EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}' AND m.name = '{NAME}'))"])
             + "\n  ) c(k, ok);\n")

# ------------------------------------------------------------------------------------------------ rollback
RB_PRE = f"""DO $pre4275trimrb$
DECLARE bad text[] := '{{}}';
BEGIN
""" + ''.join(f"""  IF {body_md5(sig)} IS DISTINCT FROM '{pin}' THEN
    bad := bad || '{sig} is not at body {pin}'::text;
  END IF;
""" for sig, pin in [(CLAIM_SIG, NEW_CLAIM_PIN)] + [(FN[n][0], FN_PIN[n]) for n in FN]) + f"""  -- a later version of this item (its reserved day)
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}' AND m.version < '{V[:8]}999999') THEN
    bad := bad || 'a later version of this item is in the ledger'::text;
  END IF;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
  PERFORM set_config('keepr.r{V}_pre', jsonb_build_object('claim', {fp(CLAIM_SIG)})::text, true);
END
$pre4275trimrb$;
"""
RB_ROWS = (["    ('pre-check facts read', pre IS NOT NULL)",
            f"    ('claim back at its body', {body_md5(CLAIM_SIG)} = '{OLD_CLAIM_PIN}')",
            f"    ('claim owner, mode, config, ACL kept', ({fp(CLAIM_SIG)} - 'md5') = (pre -> 'claim') - 'md5')"]
           + exec_rows(CLAIM_SIG, {'service_role'})
           + ["    ('new functions gone', " + ' AND '.join(f'pg_catalog.to_regprocedure({lit(s)}) IS NULL' for s, _ in FN.values()) + ')',
              "    ('new columns gone', NOT (" + ' OR '.join(attr(t, c) for t, c, _ in COLUMNS) + '))',
              f"    ('no ledger row', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}'))"])
RB_POST = (f"DO $post4275trimrb$\nDECLARE pre jsonb := nullif(current_setting('keepr.r{V}_pre', true), '')::jsonb; bad text[];\nBEGIN\n"
           "  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n" + ',\n'.join(RB_ROWS) + "\n  ) c(k, ok)\n"
           "   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n"
           f"    RAISE EXCEPTION 'POST-CHECK ROLLBACK {V} FAILED: %', bad;\n  END IF;\nEND\n$post4275trimrb$;\n")


def rollback(claim=None):
    return (f"-- rollback-{V}.sql (generated by {REL}/gen_trim.py; do not hand-edit)\n"
            f"-- Undoes {MIG}: the claim's statement put back byte for byte; the three new functions and the\n"
            "-- four new columns dropped; the ledger row deleted. Rows trimmed meanwhile stay as they are (no blob, reason\n"
            "-- quota_exceeded): the bytes cannot be brought back; their trimmed_at and the waiting clocks go with the columns.\n"
            "-- Pre-check: every body is the one this migration wrote; no later version of this item in the ledger.\n"
            "-- ORDER: run this BEFORE any rollback of 20261221115000, 20261221110000 or 20261221100000. Those files look only\n"
            "--   for later versions below 20261222000000, so they do not notice this one.\n"
            "-- Locks: ACCESS EXCLUSIVE on cloud_message_files and cloud_autosave_settings (DROP COLUMN, no rewrite).\n"
            "-- One transaction. lock_timeout 3s first.\n"
            "SET LOCAL lock_timeout = '3s';\n" + RB_PRE + '\n' + (OLD_CLAIM if claim is None else claim)
            + ''.join(f'DROP FUNCTION {FN_GSIG[n]};\n' for n in reversed(list(FN)))
            + ''.join(f'ALTER TABLE public.{t} DROP COLUMN {c};\n' for t, c, _ in COLUMNS)
            + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';\n\n" + RB_POST)


ROLLBACK = rollback()

# ------------------------------------------------------------------------------------------------ the harness
import harness_trim as H  # noqa: E402

FILES = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK, f'{REL}/postcheck-{V}.sql': POSTCHECK}


def all_files():
    out = dict(FILES)
    out.update(H.files(sys.modules[__name__]))
    return out


def stray_sql(files, names):
    return [f'{REL}/{x}: a .sql file gen_trim.py does not write (stray)' for x in sorted(names)
            if x.endswith('.sql') and f'{REL}/{x}' not in files]


def fn_in(mig, name):
    t = mig[mig.index(f'CREATE OR REPLACE FUNCTION public.{name}('):]
    m = re.search(r'\bAS (\$\w*\$)', t)
    return t[:t.index(';\n', t.index(m.group(1), m.end())) + 2]


def in_order(text, *marks):
    return all(text.count(m) == 1 for m in marks) and [text.index(m) for m in marks] == sorted(text.index(m) for m in marks)


def static_problems(files):
    """text rules on the generated migration and rollback (the harness rules are in harness_trim)"""
    bad = []
    mig, rb = files[MIG], files[f'{REL}/rollback-{V}.sql']
    code = re.sub(r'--[^\n]*', '', mig)
    if [f for f in os.listdir(os.path.join(REPO, 'supabase', 'migrations')) if NAME in f] not in ([], [os.path.basename(MIG)]):
        bad.append('migration: another file of this name is in supabase/migrations (renumbered without removing the old one?)')
    if re.search(r'\bCREATE TABLE\b|\bCREATE (UNIQUE )?INDEX\b|\bSET NOT NULL\b|\bNOT NULL DEFAULT\b', code):
        bad.append('migration: creates a table or index, or adds a column with a default (the lock note says neither)')
    if COLUMN_SQL not in mig or len(re.findall(r'^ALTER TABLE ', code, re.M)) != len(COLUMNS):
        bad.append('migration: an ALTER TABLE other than the four nullable columns')
    grants = [l for l in mig.split('\n') if l.startswith('GRANT ')]
    if grants != [l for l in CLAIM_GRANTS.split('\n') if l.startswith('GRANT ')]:
        bad.append("migration: a GRANT other than the claim's own")
    for n, (_, s) in FN.items():
        if f'REVOKE ALL ON FUNCTION {FN_GSIG[n]} FROM PUBLIC, anon, authenticated, service_role;\n' not in mig:
            bad.append(f'migration: {n} without its REVOKE')
        if 'SECURITY INVOKER' not in fn_in(mig, n).split('$fn$')[0]:
            bad.append(f'migration: {n} must be SECURITY INVOKER (no API role executes it)')
    for n in ('_cloud_file_trim_limit_mb', '_cloud_files_trim', CLAIM):
        if "IF auth.role() IS DISTINCT FROM 'service_role' THEN" not in fn_in(mig, n):
            bad.append(f'migration: {n} without its caller check')
    # the claim: the trim only in the live branch, before its first step, wrapped in its own unit
    cl = fn_in(mig, CLAIM)
    if not in_order(cl, '/*MODE:claim*/', '\n  ELSE\n', '/*TRIM:call*/', '/*TRIM:unit*/', '/*HARD:messages_age*/', '/*ERASE:fenced*/'):
        bad.append('migration: the claim does not call the trim once, wrapped, first in its live branch')
    # the trim: lock before the second read, the clock and every write; never a wait on the settings row
    tr = fn_in(mig, '_cloud_files_trim')
    if not in_order(tr, '/*TRIM:budget*/', '/*TRIM:lock*/', '/*TRIM:edge*/', '/*TRIM:restart*/', '/*TRIM:gap*/', '/*TRIM:seen*/', '/*TRIM:wait*/', '/*TRIM:until_fits*/', '/*TRIM:detach*/', '/*TRIM:fence*/', '/*TRIM:done*/'):
        bad.append('migration: the trim steps are not in order: budget, lock, edge, clock (limit, gap), seen, wait, pick, detach, fence, done')
    if 'FOR UPDATE SKIP LOCKED;  /*TRIM:lock*/' not in tr:
        bad.append('migration: the trim waits for a settings row (lock rule: FOR UPDATE SKIP LOCKED)')
    if tr.count('public._cloud_file_trim_limit_mb(v_p.uid)') != 2 or '_cloud_file_quota_mb' in tr:
        bad.append('migration: the trim must read the strict limit twice (before and under the lock) and never the forgiving one')
    if not in_order(fn_in(mig, '_cloud_file_trim_limit_mb'), '/*LIMIT:licence*/', '/*LIMIT:first_licence*/', '/*LIMIT:plan*/', '/*LIMIT:overrides_shape*/', '/*LIMIT:override_shape*/',
                    '/*LIMIT:override_ended*/', '/*LIMIT:source*/', '/*LIMIT:parse*/', '/*LIMIT:zero*/', '/*LIMIT:same_as_gate*/'):
        bad.append('migration: the limit reader does not hold every refusal once and in order')
    if re.search(r'\bDELETE\b', prosrc(tr)):
        bad.append('migration: the trim deletes rows (it detaches and fences; the erase job deletes)')
    if re.search(r'filename\s*=|text_content\s*=|removed_at\s*=\s*now', prosrc(tr)):
        bad.append('migration: the trim changes the name or text, or removes the row')
    # rollback
    if rb.count(OLD_CLAIM) != 1:
        bad.append("rollback: the claim restore is not today's statement byte for byte")
    if rb.index('$pre4275trimrb$;') > rb.index('CREATE OR REPLACE FUNCTION') or rb.index('\nDROP FUNCTION') > rb.index(f'\nALTER TABLE public.{COLUMNS[0][0]} DROP COLUMN'):
        bad.append('rollback: pre-check, claim, functions, columns are not in that order')
    if [ln for ln in files[f'{REL}/postcheck-{V}.sql'].split('\n') if re.match(r'\s*(INSERT|UPDATE|DELETE|ALTER|CREATE|DROP|DO|SET)\b', ln)]:
        bad.append('post-check: not read-only')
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
            path = os.path.join(REPO, p)
            if not os.path.exists(path) or open(path, encoding='utf-8').read() != t:
                bad.append(f'{p} differs from what gen_trim.py writes')
        bad += stray_sql(files, os.listdir(HERE))
        bad += static_problems(files)
        print('\n'.join(bad) if bad else f'all generated files match; static rules OK ({len(files)} files)')
        return 1 if bad else 0
    if cmd == 'bodies':
        print(f'{CLAIM:28s} before {OLD_CLAIM_PIN}  after {NEW_CLAIM_PIN}')
        for n in FN:
            print(f'{n:28s} new    {FN_PIN[n]}')
        print(f'migration file md5 {MIG_MD5}')
        print(f'rollback file md5  {md5(ROLLBACK)}')
        return 0
    if cmd == 'files':
        print(H.send_list(sys.modules[__name__]))
        return 0
    if cmd == 'footprint':
        print(H.footprint(sys.modules[__name__]))
        return 0
    if cmd == 'judge' and len(argv) in (3, 4):
        want = argv[3] if len(argv) == 4 else None
        probs, lines = H.judge(open(argv[2], encoding='utf-8').read(), sys.modules[__name__], want)
        print('\n'.join(lines))
        print('\n'.join(probs) if probs else ('s0: structure OK' if want == 's0' else
                                              'TRIM controls: OK (every clean unit all PASS; every mutation unit red on its named checks)'))
        return 1 if probs else 0
    if cmd == 'selftest':
        return H.selftest(sys.modules[__name__], green_ok='--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
