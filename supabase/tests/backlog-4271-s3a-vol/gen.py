#!/usr/bin/env python3
"""BACKLOG-4271 step 3, S3-A: the pre-sitting kit and PR-0, the volume measurement (dry-run database only).

Two kits in one folder. Nothing here is a migration; nothing here has been sent to any database yet.

PRE-SITTING (MF-2): the committing order that brings the dry-run database from the pre-M1 layout to the layout PR-1's
stages need: K5's sitting-1 order (fingerprint, roll back 20261119100000, M1, M2, apply 20261119100000 again, final
post-check), then 20261207100000 and its post-checks, then the fingerprint that becomes the baseline. The sends are
existing repo files (pinned by md5 in PRESIT below) plus three reads in this folder:
  presit-fp-pre.sql    the catalogue fingerprint read (byte copy of the read K5 sent; md5 62105f05...)
  presit-fp-cols.sql   the position-free column read (byte copy of the read K5 sent; md5 459e20ec...)
  presit-read.sql      the state read (ledger rows one by one, the todo-op body, table presence; ends in RAISE)

VOLUME (MF-1): made-up message volume for two fixture owners, built in byte tiers on the dry-run database:
  vol-setup.sql                 COMMITS the two owners (no messages)
  vol-grow-g.sql                COMMITS: owner G's small rows, one time-boxed batch per send, until G_ROWS
  vol-grow-f-<tier>.sql         COMMITS: owner F's mixed rows, one time-boxed batch per send, up to the tier's rows
  vol-shrink-f-<tier>.sql       COMMITS: owner F's rows above a lower tier removed, time-boxed, per send
  vol-teardown.sql              COMMITS: removes everything, time-boxed per send; the last send removes the owners
  vol-state.sql                 read (ends in RAISE): rows, links, stored bytes, relation sizes, log-file (WAL) facts and its refusal, limits
  vol-census.sql                read (ends in RAISE): every uuid column of public and auth counted for the fixture's fixed ids (before
                                teardown: what the fixture touches and how long the scan takes; after: the proof that nothing is left)
  vol-m-scan.sql                rolled back: the per-owner size scans (pg_column_size and octet_length), timed
  vol-m-off-f.sql / -g.sql      rolled back: PR-1's migration text in the call, then one turn-off, timed (in-call path)
  vol-m-purge.sql               rolled back: PR-1's migration text, a batched turn-off, then one cloud_off_purge, timed

`python3 gen.py`                         writes the files and README.md
`python3 gen.py check`                   regenerates in memory; fails if a written file differs or a static rule is red
`python3 gen.py presit <step> <answer>`  reads one saved pre-sitting answer: PASS / STOP (exit 0 / 1); step P1..P15, P3v, or
                                         lost-P3|lost-P5|lost-P6|lost-P7|lost-P10 (the presit-read answer after a LOST committing send)
`python3 gen.py state <start|built|empty> <vol-state answer>`   reads a vol-state answer (log-file refusal, rows, links, owners)
`python3 gen.py final <final-m2|final-4273r|final-s3a1> <answer>`   a final post-check answer on the dry-run database: AS EXPECTED / RECORD AND ASK / STOP
`python3 gen.py census <before answer> <after answer>`   the proof of empty: the fixture was found before, nothing is found after
`python3 gen.py space <before> <peak> <after>`   database and table sizes before, at peak and after teardown (three vol-state answers)
`python3 gen.py fpcmp <ref> <end> rehearsal|skipped`   K5's end-compare rule on two fingerprint answers
`python3 gen.py colscmp <ref> <end>`    the position-free column compare on two fp-cols answers
`python3 gen.py report <answer> <file>`  reads one saved volume answer (file = the .sql name without .sql)
`python3 gen.py ladder <dir> [--limit-ms N]`   the tier table and the recommended THRESHOLD from saved answers
`python3 gen.py tiers`                   the tier arithmetic and the disk figures (ESTIMATE)
`python3 gen.py selftest`                readers on transcribed real answers, answer mutations, text mutations
`python3 gen.py selftest --control-green-ok`   the selftest's own control: it must exit 1
"""
import hashlib
import json
import math
import os
import re
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
FOLDER = 'backlog-4271-s3a-vol'
REL = f'supabase/tests/{FOLDER}'
MIG = 'supabase/migrations/20261209100000_backlog_4271_message_scope_setting.sql'
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
HOSTED_SPLIT = "('53a38518' || '7695375e2e8695625a20a77a')"   # the hosted test database's marker row, written split
NAS_MARKER = "md5(u.id::text) = 'bbde4ef0aae0710f8ce0c22454224882'"   # the dry-run database's marker row

# ================================================================================================ the budget
# L: the statement limit (ms) a turn-off and a purge call meet through the API; its source is on the tracker (BACKLOG-4271,
# MF-3). `ladder --limit-ms` takes another value.
L_MS = 8000
# The dry-run database ran about twice as fast as hosted on small stages (ruling F). Pass on the dry-run database =
# L / 2 * 0.75 (plan addendum section 4).
def budget_ms(limit_ms):
    return limit_ms * 3 // 8

# ================================================================================================ the tiers
# Owner F: mixed rows. Row s (1-based) has a body of BODY_LEN(s) characters: 8 rows in 10 are 1,024 (a text), one is
# 22,528 and one is 71,680 (e-mails). Mean 10,240 bytes a row, the plan's heavy user (2x10^4 rows, ~200 MB).
F_PATTERN = [1024] * 8 + [22528, 71680]
F_MEAN = sum(F_PATTERN) // len(F_PATTERN)
TIERS = {'tq': 5000, 'th': 10000, 't1': 20000, 't2': 40000, 't3': 85000}   # F rows (t3: 85,000 so the top tier is ~13 % under the 1.3 GB the owner is asked for, SR delta ruling (a))
UP = ['t1', 't2', 't3']            # built upward in this order; stop at the first over budget
DOWN = ['th', 'tq']                # only if t1 is over budget (review correction 4): shrink, then measure
G_ROWS, G_LEN = 100000, 400        # owner G: many small rows (the row term, SR review of PR 3708 M1)
# links (SR review S2): link cascade cost is per row. Owner G: one link per row. Owner F: a link on every third row (the
# addendum's planned ratio). Each owner has one made-up deal, created through the real producer cloud_upsert_deal.
EVERY_F, EVERY_G = 3, 1


def links_of(k, rows):
    return rows // (EVERY_G if k == 'g' else EVERY_F)

# ---- the owner's figures (OWNER_SENTENCE below is the text he approves; every constant here must agree with it)
KEEP_GB, KEEP_DAYS, LOG_GB, FREE_GB = 1.3, 7, 2, 6
KEEP_BYTES = int(KEEP_GB * 1_000_000_000)   # the fixture tables (messages, links, deals) may total at most this; checked per chunk
GIB = 1024 ** 3
DRY_ROWS = 5                                # rows a dry-run grow twin adds (a handful)
DRY_PREFIX = 'VOL_DRY_'
WAL_ADD_BYTES = LOG_GB * GIB                # the log files the kit may add ("about 2 GB")
WAL_BASE_BYTES = 1 * GIB                    # allowance for the log files already kept before the kit starts (max_wal_size default 1 GB)
WAL_CAP = WAL_BASE_BYTES + WAL_ADD_BYTES    # 3,221,225,472: the ONE named log-directory cap; grow and measure refuse above it
assert WAL_CAP == 3221225472
# peak disk if every limit is reached: fixture KEEP_BYTES + log directory WAL_CAP + one send's overshoot (a grow send adds at
# most ~0.25 GB of log; a measured whole-tier delete writes about the tier's size again as full-page images, ESTIMATE ~1.3 GB)
PEAK_BYTES = KEEP_BYTES + WAL_CAP + 1_300_000_000
assert PEAK_BYTES < FREE_GB * 1_000_000_000
# The sentence itself is kept with the hand-over, not in this public repo. These are the figures it states; the selftest checks
# that every constant above derives from them (SENTENCE_FIGURES) so a changed constant cannot drift from the approved text.
SENTENCE_FIGURES = {'kept': '1.3 GB', 'days': '7 days', 'log': '2 GB', 'free': '6 GB'}
GROW_SECONDS, CHUNK_F, CHUNK_G, MAX_ADD_F, MAX_ADD_G = 10, 250, 5000, 20000, 50000
DEL_SECONDS, DEL_CHUNK = 10, 1000
STAGE_TIMEOUT_MS = 25000           # every file's statement bound after the guard; a cancel at it means "over budget"
TIME_BOX_MS = 15000                # a grow, shrink or teardown send over this stops the run (time budget)


def body_len(s):
    return F_PATTERN[(s - 1) % 10]


def f_bytes(rows):
    """raw bytes of F's bodies for rows 1..rows (exact)"""
    full, rest = divmod(rows, 10)
    return full * sum(F_PATTERN) + sum(F_PATTERN[:rest])


LEN_F_SQL = 'CASE (s - 1) % 10 WHEN 8 THEN 22528 WHEN 9 THEN 71680 ELSE 1024 END'   # the same pattern as F_PATTERN
assert F_PATTERN.index(22528) == 8 and F_PATTERN.index(71680) == 9 and set(F_PATTERN[:8]) == {1024}


def disk_estimate(f_rows, g_rows=G_ROWS):
    """ESTIMATE (not measured): bytes on disk of cloud_messages (heap + TOAST + indexes) for the fixture alone.
    heap tuple: 24 header + ~220 other columns + the body inline (<= 2 KB rows) or an 18-byte TOAST pointer;
    TOAST: 1,996-byte chunks, ~40 bytes per chunk tuple, 4 chunks a page; 4 btree indexes ~230 bytes a row; TOAST
    index ~32 bytes a chunk; pages ~90 % full (fillfactor 100, page overhead). A link row (cloud_message_links, migration
    20261203100000 lines 105-132): heap tuple ~220 bytes (24 header, four uuids, two short texts, the 64-character hash, a
    bigint, three timestamps, null bitmap), four btree indexes (primary key, unique (message, deal), (deal, message), owner)
    ~114 bytes of entries at ~70 % full; ESTIMATE ~407 bytes a link row."""
    heap = toast = idx = 0
    for s in range(1, 11):
        n = body_len(s)
        if n + 260 <= 2032:
            heap += 244 + n
        else:
            heap += 244 + 18
            chunks = math.ceil(n / 1996)
            toast += chunks * (1996 + 40)
            idx += chunks * 32
    per10 = (heap / 0.9) + (toast / 0.99) + idx + 10 * 230 / 0.9
    link = 220 / 0.9 + 114 / 0.7
    f = per10 * f_rows / 10 + links_of('f', f_rows) * link
    g = g_rows * ((244 + G_LEN) / 0.9 + 230 / 0.9) + links_of('g', g_rows) * link
    return int(f), int(g)


# ================================================================================================ PR-1's migration
MIGRATION = rd(MIG)
# the threshold function's statement, as PR-1's migration has it (placeholder or a set value)
BYTES_FN, ROWS_FN = '_cloud_off_inline_max_bytes', '_cloud_off_inline_max_rows'


def _thr(fn):
    m = re.search(r"CREATE OR REPLACE FUNCTION public\." + fn + r"\(\) RETURNS bigint\n"
                  r"LANGUAGE sql IMMUTABLE SECURITY INVOKER SET search_path = '' AS \$f\$\n  SELECT [^\n]*\n\$f\$;\n", MIGRATION)
    assert m, f'the threshold function {fn} is not in the migration text'
    return m.group(0)


THR_STMT, THR_ROWS_STMT = _thr(BYTES_FN), _thr(ROWS_FN)
THRESHOLD_BYTES_PR1 = int(re.search(r'SELECT (\d+)::bigint', THR_STMT).group(1))
THRESHOLD_ROWS_PR1 = int(re.search(r'SELECT (\d+)::bigint', THR_ROWS_STMT).group(1))


def thr_stmt(sql_value, fn=BYTES_FN):
    return re.sub(r"\n  SELECT [^\n]*\n", f"\n  SELECT {sql_value}\n", THR_STMT if fn == BYTES_FN else THR_ROWS_STMT)


# ================================================================================================ shared SQL
GUARD = f"""SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '3s';
DO $guard4271vol$
DECLARE n bigint := 0;
BEGIN
  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
  END IF;
  IF n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100 THEN
    RAISE EXCEPTION 'harness-s3a-vol refuses to run: TEST DATABASE ONLY (production tracker rows present)';
  END IF;
  IF EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = {HOSTED_SPLIT}) THEN   /*REFUSE:hosted*/
    RAISE EXCEPTION 'harness-s3a-vol refuses to run: the hosted test database (its marker is present); this file is for the dry-run database only';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE {NAS_MARKER}) THEN
    RAISE EXCEPTION 'harness-s3a-vol refuses to run: DRY-RUN DATABASE ONLY (dry-run database marker absent)';
  END IF;
END
$guard4271vol$;
SET LOCAL statement_timeout = '{STAGE_TIMEOUT_MS // 1000}s';
"""

# call_as: transcribed from backlog-4271-w/two-session/wbp-setup.sql (committed on the dry-run database, K5 W2)
HELPERS = """CREATE FUNCTION pg_temp.call_as(u uuid, q text, r text) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE j jsonb;
BEGIN
  BEGIN
    PERFORM set_config('request.jwt.claims', json_build_object('sub', u, 'role', r)::text, true);
    PERFORM set_config('request.jwt.claim.sub', coalesce(u::text, ''), true);
    PERFORM set_config('request.jwt.claim.role', r, true);
    EXECUTE format('SET LOCAL ROLE %I', r);
    EXECUTE q INTO j;
    EXECUTE 'RESET ROLE';
    PERFORM set_config('request.jwt.claims', '', true);
    PERFORM set_config('request.jwt.claim.sub', '', true);
    PERFORM set_config('request.jwt.claim.role', '', true);
    RETURN coalesce(j::text, 'null');
  EXCEPTION WHEN OTHERS THEN
    EXECUTE 'RESET ROLE';
    PERFORM set_config('request.jwt.claims', '', true);
    PERFORM set_config('request.jwt.claim.sub', '', true);
    PERFORM set_config('request.jwt.claim.role', '', true);
    RETURN 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200);
  END;
END $h$;
CREATE FUNCTION pg_temp.j(t text) RETURNS jsonb LANGUAGE plpgsql IMMUTABLE AS $h$
BEGIN RETURN t::jsonb; EXCEPTION WHEN OTHERS THEN RETURN to_jsonb(t); END $h$;
-- the WAL insert position (NULL where this role may not read it)
CREATE FUNCTION pg_temp.wal() RETURNS pg_lsn LANGUAGE plpgsql AS $h$
BEGIN RETURN pg_catalog.pg_current_wal_insert_lsn(); EXCEPTION WHEN OTHERS THEN RETURN NULL; END $h$;
-- block reads and hits of cloud_messages and its TOAST table in this transaction so far
CREATE FUNCTION pg_temp.blocks() RETURNS jsonb LANGUAGE sql AS $h$
  SELECT jsonb_build_object(
    'heap_fetched', pg_catalog.pg_stat_get_xact_blocks_fetched('public.cloud_messages'::regclass),
    'heap_hit', pg_catalog.pg_stat_get_xact_blocks_hit('public.cloud_messages'::regclass),
    'toast_fetched', pg_catalog.pg_stat_get_xact_blocks_fetched((SELECT c.reltoastrelid FROM pg_catalog.pg_class c WHERE c.oid = 'public.cloud_messages'::regclass)),
    'toast_hit', pg_catalog.pg_stat_get_xact_blocks_hit((SELECT c.reltoastrelid FROM pg_catalog.pg_class c WHERE c.oid = 'public.cloud_messages'::regclass)))
$h$;
CREATE FUNCTION pg_temp.ms(a timestamptz, b timestamptz) RETURNS bigint LANGUAGE sql IMMUTABLE AS $h$
  SELECT (extract(epoch FROM b - a) * 1000)::bigint
$h$;
"""

OWNER = lambda k: f"(SELECT u.id FROM auth.users u WHERE u.email = 'fx4271vol-{k}@example.test')"
INST = lambda k: f"md5('fx4271vol-install-{k}')::uuid"
PREFIX = lambda k: f'fx4271vol-{k}-'           # local_message_id = prefix || lpad(seq, 7, '0'); 12 characters + 7
ROWS_OF = lambda k: f"(SELECT count(*) FROM public.cloud_messages m WHERE m.owner_user_id = {OWNER(k)})"
BYTES_OF = lambda k: f"(SELECT coalesce(sum(pg_catalog.pg_column_size(m.body_text)), 0) FROM public.cloud_messages m WHERE m.owner_user_id = {OWNER(k)})"
SIZES = """jsonb_build_object(
      'heap', pg_catalog.pg_relation_size('public.cloud_messages'),
      'toast', coalesce(pg_catalog.pg_relation_size((SELECT c.reltoastrelid FROM pg_catalog.pg_class c WHERE c.oid = 'public.cloud_messages'::regclass)), 0),
      'indexes', pg_catalog.pg_indexes_size('public.cloud_messages'),
      'total', pg_catalog.pg_total_relation_size('public.cloud_messages'),
      'database', pg_catalog.pg_database_size(current_database()))"""


# V2: the figures that let the lane tell the owner how much space the database kept (before the build, at peak, after teardown)
SPACE = """jsonb_build_object(
      'database', pg_catalog.pg_database_size(pg_catalog.current_database()),
      'tables', (SELECT jsonb_object_agg(t.name, CASE WHEN pg_catalog.to_regclass('public.' || t.name) IS NULL THEN NULL ELSE jsonb_build_object(
                   'total', pg_catalog.pg_total_relation_size(pg_catalog.to_regclass('public.' || t.name)),
                   'indexes', pg_catalog.pg_indexes_size(pg_catalog.to_regclass('public.' || t.name))) END)
                   FROM unnest(ARRAY['cloud_messages', 'cloud_message_links', 'cloud_deals', 'cloud_message_files', 'cloud_off_purges']) AS t(name)))"""
LINKS_OF = lambda k: f"(SELECT count(*) FROM public.cloud_message_links l WHERE l.owner_user_id = {OWNER(k)})"
DEALS_OF = lambda k: f"(SELECT count(*) FROM public.cloud_deals d WHERE d.owner_user_id = {OWNER(k)})"
# the fixture's users and organization have FIXED ids, so a read-only census can look for them before AND after teardown
USER_ID = lambda k: f"md5('fx4271vol-user-{k}')::uuid"
ORG_ID = "md5('fx4271vol-org')::uuid"
# the fixture tables' total size, the cap's left-hand side (messages, links, deals)
TOTAL_SQL = ("(pg_catalog.pg_total_relation_size('public.cloud_messages') + pg_catalog.pg_total_relation_size('public.cloud_message_links')"
             " + pg_catalog.pg_total_relation_size('public.cloud_deals'))")

# V1 (SR review): the log files (WAL). Facts first, then one refusal rule over the facts; unknown is never read as fine.
# The sender runs `psql -U postgres` in the test container (nas-sql header): a role NAMED postgres, not proven to be a superuser;
# whether it may call pg_ls_waldir() is UNPROVEN until the first send. If it may not, wal_dir_bytes is null and the rule refuses.
WAL_HELPERS = f"""-- log-file facts and the refusal rule (V1); a fact that cannot be read is null and the rule refuses on null
CREATE FUNCTION pg_temp.wal_facts() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE am text; ac text; al text; cfg_ok boolean := false; ar jsonb; wd numeric; ns bigint; ni bigint; mw bigint; wk bigint;
BEGIN
  BEGIN
    am := pg_catalog.current_setting('archive_mode', true);
  EXCEPTION WHEN OTHERS THEN am := NULL;
  END;
  BEGIN
    ac := pg_catalog.current_setting('archive_command', true);
    al := pg_catalog.current_setting('archive_library', true);
    cfg_ok := true;
  EXCEPTION WHEN OTHERS THEN ac := NULL; al := NULL; cfg_ok := false;
  END;
  BEGIN
    SELECT jsonb_build_object('failed_count', a.failed_count, 'last_failed_time', a.last_failed_time, 'last_archived_time', a.last_archived_time,
             'failing', (a.failed_count > 0 AND a.last_failed_time IS NOT NULL AND (a.last_archived_time IS NULL OR a.last_failed_time >= a.last_archived_time)))
      INTO ar FROM pg_catalog.pg_stat_archiver a;
  EXCEPTION WHEN OTHERS THEN ar := NULL;
  END;
  BEGIN
    SELECT sum(f.size) INTO wd FROM pg_catalog.pg_ls_waldir() f;
  EXCEPTION WHEN OTHERS THEN wd := NULL;
  END;
  BEGIN
    SELECT count(*), count(*) FILTER (WHERE NOT s.active AND s.restart_lsn IS NOT NULL) INTO ns, ni FROM pg_catalog.pg_replication_slots s;
  EXCEPTION WHEN OTHERS THEN ns := NULL; ni := NULL;
  END;
  BEGIN
    mw := pg_catalog.pg_size_bytes(pg_catalog.current_setting('max_wal_size'));
    wk := pg_catalog.pg_size_bytes(coalesce(pg_catalog.current_setting('wal_keep_size', true), '0'));
  EXCEPTION WHEN OTHERS THEN mw := NULL; wk := NULL;
  END;
  RETURN jsonb_build_object('archive_mode', am, 'archive_command_set', CASE WHEN cfg_ok THEN coalesce(ac, '') <> '' END, 'archive_library_set', CASE WHEN cfg_ok THEN coalesce(al, '') <> '' END,
    'archiver', ar, 'wal_dir_bytes', wd, 'slots_n', ns, 'slots_inactive_holding', ni, 'max_wal_size_bytes', mw, 'wal_keep_size_bytes', wk,
    'role', current_user::text, 'is_superuser', pg_catalog.current_setting('is_superuser'),
    'can_ls_waldir', pg_catalog.has_function_privilege('pg_catalog.pg_ls_waldir()', 'execute'));
END $h$;
CREATE FUNCTION pg_temp.wal_refusal(f jsonb) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE r text[] := ARRAY[]::text[];
BEGIN
  IF f ->> 'archive_mode' IS NULL OR f ->> 'archive_mode' NOT IN ('off', 'on', 'always') THEN
    r := array_append(r, 'archive_mode unknown');
  ELSIF f ->> 'archive_mode' <> 'off' THEN
    IF f ->> 'archive_command_set' IS NULL OR f ->> 'archive_library_set' IS NULL THEN   /*VOL:wal_cfg_unknown*/
      r := array_append(r, 'archive command / library setting unknown (not readable by this role)');
    ELSIF NOT (f ->> 'archive_command_set')::boolean AND NOT (f ->> 'archive_library_set')::boolean THEN
      r := array_append(r, 'archiving is on with no archive command or library (every log file is kept)');
    ELSIF f -> 'archiver' IS NULL OR jsonb_typeof(f -> 'archiver') <> 'object' THEN
      r := array_append(r, 'archiver state unknown');
    ELSIF (f -> 'archiver' ->> 'failing')::boolean IS NOT FALSE THEN   /*VOL:wal_archiver*/
      r := array_append(r, 'archiving is on and failing');
    END IF;
  END IF;
  IF f ->> 'slots_inactive_holding' IS NULL THEN   /*VOL:wal_slots_unknown*/
    r := array_append(r, 'replication slots unknown');
  ELSIF (f ->> 'slots_inactive_holding')::bigint > 0 THEN   /*VOL:wal_slots*/
    r := array_append(r, 'an inactive replication slot holds back log files');
  END IF;
  IF f ->> 'wal_dir_bytes' IS NULL THEN   /*VOL:wal_unknown*/
    r := array_append(r, 'log directory size unknown (not readable by this role)');
  ELSIF (f ->> 'wal_dir_bytes')::numeric > {WAL_CAP} THEN   /*VOL:wal_cap*/
    r := array_append(r, 'log directory ' || (f ->> 'wal_dir_bytes') || ' bytes is above the cap {WAL_CAP}');
  END IF;
  RETURN CASE WHEN cardinality(r) > 0 THEN array_to_string(r, '; ') END;
END $h$;
"""
# the standalone guard of the measuring files (grow has its own inside its DO block)
WAL_GUARD_DO = """DO $volwal$
DECLARE w text := pg_temp.wal_refusal(pg_temp.wal_facts());
BEGIN
  IF w IS NOT NULL THEN RAISE EXCEPTION 'VOL_REFUSED log files: %', w; END IF;   /*VOL:wal_refuse*/
END
$volwal$;
"""


def head(name, kind, what):
    note = {'commits': 'ONE call that COMMITS (by design). A lost answer: send vol-state.sql first; never assume it did not run.',
            'rolled_back': 'ONE call that ends in RAISE: the transaction rolls back and nothing persists.'}[kind]
    return (f"-- {name}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
            f"-- DRY-RUN DATABASE ONLY. {note}\n"
            f"-- Read with: gen.py report <answer> {name}\n"
            f"-- {what}\n" + GUARD)


# ================================================================================================ pre-sitting files
PRESIT_READ = (head('presit-read', 'rolled_back', 'pre-sitting state read: each ledger row, the todo-op body, table presence, fixture counts')
               + """DO $presit$
DECLARE v jsonb; nf bigint;
BEGIN
  IF pg_catalog.to_regclass('public.cloud_message_files') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.cloud_message_files' INTO nf;
  END IF;
  SELECT jsonb_build_object(
    'ledger', (SELECT jsonb_object_agg(x.v, EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = x.v))
                 FROM unnest(ARRAY['20261119100000', '20261203100000', '20261203110000', '20261207100000', '20261209100000', '20261209110000']) x(v)),
    'ledger_n', (SELECT count(*) FROM supabase_migrations.schema_migrations),
    'ledger_max', (SELECT max(version) FROM supabase_migrations.schema_migrations),
    'apply_op', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p
                  WHERE p.oid = pg_catalog.to_regprocedure('public._cloud_todo_apply_op(uuid,jsonb,text,uuid,jsonb,timestamp with time zone)')),
    'tables', (SELECT jsonb_object_agg(c, pg_catalog.to_regclass('public.' || c) IS NOT NULL)
                 FROM unnest(ARRAY['cloud_messages', 'cloud_message_links', 'cloud_message_files', 'cloud_off_purges']) c),
    'message_files', nf,
    'vol_owners', (SELECT count(*) FROM auth.users u WHERE u.email LIKE 'fx4271vol-%@example.test'),
    's3a_fixture_users', (SELECT count(*) FROM auth.users u WHERE u.email LIKE 'fx4271s3a%@example.test'),
    'other_active', (SELECT count(*) FROM pg_catalog.pg_stat_activity a WHERE a.backend_type = 'client backend' AND a.pid <> pg_catalog.pg_backend_pid() AND a.state <> 'idle')
  ) INTO v;
  RAISE EXCEPTION 'PRESIT_STATE %', v::text;
END
$presit$;
""")

# ================================================================================================ volume files
STATE = (head('vol-state', 'rolled_back', 'volume state read: owners, rows, links, stored bytes, sizes, log-file facts and their refusal, role limits, layout')
         + HELPERS + WAL_HELPERS + f"""DO $volstate$
DECLARE v jsonb; slots jsonb; limits jsonb; owed bigint; wf jsonb; arch jsonb;
BEGIN
  wf := pg_temp.wal_facts();
  BEGIN
    SELECT jsonb_build_object('archived_count', a.archived_count, 'failed_count', a.failed_count) INTO arch FROM pg_catalog.pg_stat_archiver a;
  EXCEPTION WHEN OTHERS THEN arch := NULL;
  END;
  BEGIN
    SELECT coalesce(jsonb_agg(jsonb_build_object('name', s.slot_name, 'active', s.active,
             'retained_bytes', pg_catalog.pg_wal_lsn_diff(pg_catalog.pg_current_wal_lsn(), s.restart_lsn)) ORDER BY s.slot_name), '[]')
      INTO slots FROM pg_catalog.pg_replication_slots s;
  EXCEPTION WHEN OTHERS THEN slots := to_jsonb('ERR ' || SQLSTATE);
  END;
  SELECT coalesce(jsonb_object_agg(r.rolname, to_jsonb(r.rolconfig)), '{{}}') INTO limits FROM pg_catalog.pg_roles r
   WHERE r.rolname IN ('anon', 'authenticated', 'authenticator', 'service_role');
  IF pg_catalog.to_regclass('public.cloud_off_purges') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.cloud_off_purges' INTO owed;
  END IF;
  SELECT jsonb_build_object(
    'owners', jsonb_build_object('f', {OWNER('f')} IS NOT NULL, 'g', {OWNER('g')} IS NOT NULL),
    'rows', jsonb_build_object('f', {ROWS_OF('f')}, 'g', {ROWS_OF('g')}),
    'links', jsonb_build_object('f', {LINKS_OF('f')}, 'g', {LINKS_OF('g')}),
    'deals', jsonb_build_object('f', {DEALS_OF('f')}, 'g', {DEALS_OF('g')}),
    'stored', jsonb_build_object('f', {BYTES_OF('f')}, 'g', {BYTES_OF('g')}),
    'sizes', {SIZES},
    'space', {SPACE},
    'wal_facts', wf,
    'archiver_counts', arch,
    'wal_refusal', pg_temp.wal_refusal(wf),
    'wal', (SELECT jsonb_object_agg(g.name, g.setting || coalesce(g.unit, '')) FROM pg_catalog.pg_settings g
             WHERE g.name IN ('max_wal_size', 'min_wal_size', 'wal_keep_size', 'checkpoint_timeout', 'full_page_writes',
                              'default_toast_compression', 'shared_buffers', 'server_version_num', 'max_slot_wal_keep_size')),
    'slots', slots,
    'limits', limits,
    'ledger', (SELECT jsonb_object_agg(x.v, EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = x.v))
                 FROM unnest(ARRAY['20261203100000', '20261203110000', '20261207100000', '20261209100000', '20261209110000']) x(v)),
    'owed_purges', owed,
    'one_computer', (SELECT w.one_computer FROM public.cloud_release_switches w WHERE w.id),
    'other_active', (SELECT count(*) FROM pg_catalog.pg_stat_activity a WHERE a.backend_type = 'client backend' AND a.pid <> pg_catalog.pg_backend_pid() AND a.state <> 'idle')
  ) INTO v;
  RAISE EXCEPTION 'VOL_STATE %', v::text;
END
$volstate$;
""")

# the user, organization, membership and plan: transcribed from backlog-4271-w/two-session/wbp-setup.sql (committed on
# the dry-run database, K5 W2); the add-on and Keepr Cloud on through their real producers, as there.
SETUP = (head('vol-setup', 'commits', 'volume setup: COMMITS owners F and G (made-up, @example.test, fixed ids), one organization, Keepr Cloud on, one made-up deal each; no messages')
         + HELPERS + f"""DO $volsetup$
DECLARE o uuid := {ORG_ID}; u uuid; k text; r text;
BEGIN
  IF NOT pg_catalog.pg_try_advisory_xact_lock(42710001) THEN RAISE EXCEPTION 'VOL_REFUSED another volume call is running'; END IF;   /*VOL:one_at_a_time*/
  IF EXISTS (SELECT 1 FROM auth.users x WHERE x.email LIKE 'fx4271vol-%@example.test') OR EXISTS (SELECT 1 FROM public.organizations x WHERE x.slug = 'fx4271vol') THEN   /*VOL:rerun*/
    RAISE EXCEPTION 'VOL_REFUSED the volume owners already exist (send vol-teardown.sql first)';
  END IF;
  IF pg_catalog.to_regclass('public.cloud_messages') IS NULL THEN
    RAISE EXCEPTION 'VOL_REFUSED cloud_messages is absent (the pre-sitting has not committed 20261203100000)';
  END IF;
  IF (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.assign_member_addon(uuid,uuid,text,boolean,timestamp with time zone)')) IS DISTINCT FROM 'bb7adef0e33e289adb26588ab2bacc73' THEN
    RAISE EXCEPTION 'VOL_REFUSED assign_member_addon is not at body bb7adef0e33e289adb26588ab2bacc73';
  END IF;
  SET LOCAL session_replication_role = replica;
  INSERT INTO public.organizations (id, name, slug) VALUES (o, 'Fixture volume 4271', 'fx4271vol');
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (o, (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1), '{{"cloud_autosave_assignable":{{"enabled":true}}}}');
  FOREACH k IN ARRAY ARRAY['f', 'g'] LOOP
    u := md5('fx4271vol-user-' || k)::uuid;
    INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
    VALUES (u, 'fx4271vol-' || k || '@example.test', 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000',
            '{{"provider":"email"}}', '{{}}', now(), now());
    INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
    VALUES (u, 'fx4271vol-' || k || '@example.test', 'email', u::text, 'Fixture volume ' || k) ON CONFLICT (id) DO NOTHING;
    INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status) VALUES (gen_random_uuid(), o, u, 'agent', 'active');
  END LOOP;
  SET LOCAL session_replication_role = origin;
  FOREACH k IN ARRAY ARRAY['f', 'g'] LOOP
    u := (SELECT x.id FROM auth.users x WHERE x.email = 'fx4271vol-' || k || '@example.test');
    PERFORM set_config('fx.o', o::text, true);
    PERFORM set_config('fx.u', u::text, true);
    r := pg_temp.call_as(NULL, 'SELECT public.assign_member_addon(current_setting(''fx.o'')::uuid, current_setting(''fx.u'')::uuid, ''cloud_autosave'', true, NULL::timestamptz)', 'service_role');
    IF pg_temp.j(r) ->> 'state' IS DISTINCT FROM 'assigned' THEN RAISE EXCEPTION 'VOL_FIXTURE add-on for %: %', k, left(r, 200); END IF;
    r := pg_temp.call_as(u, format('SELECT to_jsonb(public.set_my_cloud_autosave(%L::uuid, true, %s, NULL::uuid))', u, public._cloud_autosave_current_notice_version()), 'authenticated');
    IF pg_temp.j(r) ->> 'success' IS DISTINCT FROM 'true' THEN RAISE EXCEPTION 'VOL_FIXTURE Keepr Cloud on for %: %', k, left(r, 200); END IF;
    -- one made-up deal for this owner, through the real producer (as backlog-4271-w/two-session/wbp-setup.sql line 101 applies one); the volume's links point at it
    r := pg_temp.call_as(u, format('SELECT to_jsonb(public.cloud_upsert_deal(%L::uuid, jsonb_build_object(''source_install_id'', %L, ''local_id'', %L, ''content_hash'', encode(sha256(convert_to(%L, ''UTF8'')), ''hex''), ''property_address'', ''Fixture volume 4271'', ''status'', ''active'')))',
                                   u, md5('fx4271vol-install-' || k)::uuid::text, 'fx4271vol-deal-' || k, 'fx4271vol-deal-' || k), 'authenticated');
    IF pg_temp.j(r) -> 'results' -> 0 ->> 'status' IS DISTINCT FROM 'applied' THEN RAISE EXCEPTION 'VOL_FIXTURE deal for %: %', k, left(r, 200); END IF;   /*VOL:deal*/
  END LOOP;
  PERFORM set_config('fx.out', 'VOL_SETUP ' || jsonb_build_object('owners', (SELECT count(*) FROM auth.users x WHERE x.email LIKE 'fx4271vol-%@example.test'),
    'enabled', (SELECT count(*) FROM public.cloud_autosave_settings s WHERE s.enabled AND s.user_id IN ({OWNER('f')}, {OWNER('g')})),
    'deals', (SELECT count(*) FROM public.cloud_deals d WHERE d.owner_user_id IN ({OWNER('f')}, {OWNER('g')})),
    'rows', {ROWS_OF('f')} + {ROWS_OF('g')})::text, true);
END
$volsetup$;
SELECT current_setting('fx.out') AS result;
"""
         )

# one incompressible block per chunk: 2,400 SHA-256 digests in base64 (43 characters each, padding dropped), 103,200
# characters, from a seed that names the owner and the chunk's first row; every body is a different window of it.
BLOCK_SQL = ("(SELECT string_agg(rtrim(encode(sha256(convert_to('fx4271vol-' || {k!r} || '-' || v_n || '-' || g, 'UTF8')), 'base64'), '='), '' ORDER BY g) "
             "FROM generate_series(1, 2400) g)")
BLOCK_CHARS = 2400 * 43
OFFSET_SQL = '(1 + (s * 7919) % 30000)::integer'
assert 30000 + max(F_PATTERN) <= BLOCK_CHARS and max(F_PATTERN) <= 1000000


def grow(k, target, chunk, max_add, len_sql, what):
    name = f'vol-grow-{k}' + ('' if k == 'g' else f'-{[t for t, n in TIERS.items() if n == target][0]}')
    thread = "CASE WHEN s % 2 = 0 THEN NULL ELSE 'fx4271vol-thread-' || (s % 97) END"
    every = EVERY_G if k == 'g' else EVERY_F
    return name, (head(name, 'commits', what) + HELPERS + WAL_HELPERS + f"""DO $volgrow$
DECLARE v_owner uuid := {OWNER(k)}; v_inst uuid := {INST(k)}; t0 timestamptz := clock_timestamp(); w0 pg_lsn := pg_temp.wal();
        v_n bigint; v_max bigint; v_n0 bigint; v_k bigint; v_blk text; v_sb bigint; v_rb bigint; v_walwhy text; v_deal uuid; v_links bigint; v_owes boolean;
BEGIN
  IF NOT pg_catalog.pg_try_advisory_xact_lock(42710001) THEN RAISE EXCEPTION 'VOL_REFUSED another volume call is running'; END IF;   /*VOL:one_at_a_time*/
  IF v_owner IS NULL THEN RAISE EXCEPTION 'VOL_REFUSED no fixture owner {k} (send vol-setup.sql first)'; END IF;
  v_deal := (SELECT d.id FROM public.cloud_deals d WHERE d.owner_user_id = v_owner AND d.local_transaction_id = 'fx4271vol-deal-{k}');
  IF v_deal IS NULL THEN RAISE EXCEPTION 'VOL_REFUSED owner {k} has no fixture deal (send vol-setup.sql first)'; END IF;   /*VOL:deal*/
  -- cloud_off_purges exists only after 20261209100000, and this file runs before it: reached through EXECUTE, inside a branch
  -- decided first (a static reference is planned with the whole IF and fails when the table is absent: first real send, 2026-12-09)
  IF pg_catalog.to_regclass('public.cloud_off_purges') IS NOT NULL THEN   /*VOL:dyn_purges*/
    EXECUTE 'SELECT EXISTS (SELECT 1 FROM public.cloud_off_purges p WHERE p.owner_user_id = $1)' INTO v_owes USING v_owner;
    IF v_owes THEN RAISE EXCEPTION 'VOL_REFUSED owner {k} owes a purge'; END IF;
  END IF;
  SELECT count(*), coalesce(max(substr(m.local_message_id, 13)::bigint), 0) INTO v_n, v_max
    FROM public.cloud_messages m WHERE m.owner_user_id = v_owner;
  IF v_n <> v_max OR EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.owner_user_id = v_owner AND (m.source_install_id <> v_inst OR m.local_message_id NOT LIKE '{PREFIX(k)}%')) THEN
    RAISE EXCEPTION 'VOL_REFUSED owner {k} rows are not the contiguous fixture rows (% rows, highest %)', v_n, v_max;
  END IF;
  SELECT count(*) INTO v_links FROM public.cloud_message_links l WHERE l.owner_user_id = v_owner;
  IF v_links <> v_n / {every} THEN   /*VOL:links_match*/
    RAISE EXCEPTION 'VOL_REFUSED owner {k} links are not the fixture links (% links for % rows, one in {every})', v_links, v_n;
  END IF;
  IF v_n > {target} THEN RAISE EXCEPTION 'VOL_REFUSED owner {k} has % rows, above this file''s target {target} (send a shrink file)', v_n; END IF;
  IF v_n < {target} AND {TOTAL_SQL} > {KEEP_BYTES} THEN   /*VOL:disk_cap*/
    RAISE EXCEPTION 'VOL_REFUSED the fixture tables total % bytes, above the cap {KEEP_BYTES}', {TOTAL_SQL};
  END IF;
  v_walwhy := pg_temp.wal_refusal(pg_temp.wal_facts());
  IF v_n < {target} AND v_walwhy IS NOT NULL THEN   /*VOL:wal_refuse*/
    RAISE EXCEPTION 'VOL_REFUSED log files: %', v_walwhy;
  END IF;
  v_n0 := v_n;
  WHILE v_n < {target} AND clock_timestamp() - t0 < interval '{GROW_SECONDS} seconds' AND v_n - v_n0 < {max_add} AND {TOTAL_SQL} <= {KEEP_BYTES} LOOP   /*VOL:time_box*/ /*VOL:keep_cap*/
    v_k := least({chunk}, {target} - v_n);
    v_blk := {BLOCK_SQL.format(k=k)};
    WITH ins AS (
      INSERT INTO public.cloud_messages (owner_user_id, source_install_id, channel_kind, local_message_id, channel, direction, subject,
                                         body_text, thread_key, sent_at, scope_reason)
      SELECT v_owner, v_inst, CASE WHEN s % 2 = 0 THEN 'email' ELSE 'text' END, '{PREFIX(k)}' || lpad(s::text, 7, '0'),
             CASE WHEN s % 2 = 0 THEN 'email' ELSE 'imessage' END, 'inbound', 'Fixture volume ' || s,
             'fx4271vol ' || substr(v_blk, {OFFSET_SQL}, ({len_sql}) - 10), {thread},
             now() - make_interval(days => (s % 40)::int), 'all'
        FROM generate_series(v_n + 1, v_n + v_k) s
      RETURNING id, local_message_id)
    INSERT INTO public.cloud_message_links (owner_user_id, cloud_message_id, cloud_deal_id, content_hash, linked_at)
    SELECT v_owner, i.id, v_deal, encode(sha256(convert_to('fx4271vol-link-' || i.local_message_id, 'UTF8')), 'hex'), now()
      FROM ins i WHERE substr(i.local_message_id, 13)::bigint % {every} = 0;   /*VOL:links*/
    v_n := v_n + v_k;
  END LOOP;
  -- the rows of this call are stored at no less than 95 % of their characters (not compressed away)
  SELECT coalesce(sum(pg_catalog.pg_column_size(m.body_text)), 0), coalesce(sum(octet_length(m.body_text)), 0) INTO v_sb, v_rb
    FROM public.cloud_messages m WHERE m.owner_user_id = v_owner AND m.local_message_id > '{PREFIX(k)}' || lpad(v_n0::text, 7, '0');
  IF v_sb < 0.95 * v_rb THEN RAISE EXCEPTION 'VOL_FIXTURE_COMPRESSED stored % of % bytes', v_sb, v_rb; END IF;   /*VOL:incompressible*/
  PERFORM set_config('fx.out', 'VOL_GROW ' || jsonb_build_object('owner', '{k}', 'target', {target}, 'rows', v_n, 'added', v_n - v_n0,
    'links', (SELECT count(*) FROM public.cloud_message_links l WHERE l.owner_user_id = v_owner), 'links_expected', v_n / {every},
    'added_stored', v_sb, 'added_raw', v_rb, 'stored', {BYTES_OF(k)}, 'done', v_n >= {target},
    'ms', pg_temp.ms(t0, clock_timestamp()), 'wal_bytes', pg_catalog.pg_wal_lsn_diff(pg_temp.wal(), w0),
    'wal_dir_bytes', pg_temp.wal_facts() -> 'wal_dir_bytes', 'fixture_bytes', {TOTAL_SQL}, 'keep_cap', {KEEP_BYTES},
    'sizes', {SIZES})::text, true);
END
$volgrow$;
SELECT current_setting('fx.out') AS result;
""")


def shrink(tier):
    target = TIERS[tier]
    name = f'vol-shrink-f-{tier}'
    return name, (head(name, 'commits', f'volume shrink: COMMITS the removal of owner F rows above {target} (tier {tier}), time-boxed')
                  + HELPERS + f"""DO $volshrink$
DECLARE v_owner uuid := {OWNER('f')}; v_inst uuid := {INST('f')}; t0 timestamptz := clock_timestamp(); w0 pg_lsn := pg_temp.wal();
        v_del bigint := 0; d bigint; v_hi bigint; v_lo bigint; v_left bigint;
BEGIN
  IF NOT pg_catalog.pg_try_advisory_xact_lock(42710001) THEN RAISE EXCEPTION 'VOL_REFUSED another volume call is running'; END IF;   /*VOL:one_at_a_time*/
  IF v_owner IS NULL THEN RAISE EXCEPTION 'VOL_REFUSED no fixture owner f'; END IF;
  SELECT coalesce(max(substr(m.local_message_id, 13)::bigint), 0) INTO v_hi FROM public.cloud_messages m WHERE m.owner_user_id = v_owner;
  -- rows in descending ranges of their number (disjoint, so no range scans the rows an earlier one deleted)
  WHILE v_hi > {target} AND clock_timestamp() - t0 < interval '{DEL_SECONDS} seconds' LOOP   /*VOL:time_box*/
    v_lo := greatest(v_hi - {DEL_CHUNK}, {target});
    DELETE FROM public.cloud_messages m
     WHERE m.owner_user_id = v_owner AND m.source_install_id = v_inst AND m.channel_kind IN ('email', 'text')
       AND m.local_message_id > '{PREFIX('f')}' || lpad(v_lo::text, 7, '0') AND m.local_message_id <= '{PREFIX('f')}' || lpad(v_hi::text, 7, '0');
    GET DIAGNOSTICS d = ROW_COUNT;
    v_del := v_del + d;
    v_hi := v_lo;
  END LOOP;
  SELECT count(*) INTO v_left FROM public.cloud_messages m WHERE m.owner_user_id = v_owner AND m.local_message_id > '{PREFIX('f')}' || lpad('{target}', 7, '0');
  PERFORM set_config('fx.out', 'VOL_SHRINK ' || jsonb_build_object('target', {target}, 'deleted', v_del, 'above_target', v_left,
    'rows', {ROWS_OF('f')}, 'done', v_left = 0, 'ms', pg_temp.ms(t0, clock_timestamp()), 'wal_bytes', pg_catalog.pg_wal_lsn_diff(pg_temp.wal(), w0),
    'sizes', {SIZES})::text, true);
END
$volshrink$;
SELECT current_setting('fx.out') AS result;
""")


# teardown: rows first in time-boxed chunks; when none is left, the owners in the order of
# backlog-4271-w/two-session/wbp-teardown.sql (committed on the dry-run database, K5 W7), with its left-over sweep.
TEARDOWN = (head('vol-teardown', 'commits', 'volume teardown: COMMITS; rows first (time-boxed, re-send until phase 2), then the owners and the organization')
            + HELPERS + WAL_HELPERS + f"""DO $volteardown$
DECLARE t0 timestamptz := clock_timestamp(); w0 pg_lsn := pg_temp.wal(); v_users uuid[]; v_orgs uuid[];
        v_del bigint := 0; d bigint; v_left bigint; n bigint; v_deals bigint;
        k text; v_u uuid; v_hi bigint; v_lo bigint; v_done boolean := true;
BEGIN
  IF NOT pg_catalog.pg_try_advisory_xact_lock(42710001) THEN RAISE EXCEPTION 'VOL_REFUSED another volume call is running'; END IF;   /*VOL:one_at_a_time*/
  v_users := ARRAY(SELECT u.id FROM auth.users u WHERE u.email IN ('fx4271vol-f@example.test', 'fx4271vol-g@example.test') ORDER BY u.id);
  v_orgs := ARRAY(SELECT o.id FROM public.organizations o WHERE o.slug = 'fx4271vol' ORDER BY o.id);
  IF EXISTS (SELECT 1 FROM public.organization_members m WHERE m.organization_id = ANY (v_orgs) AND m.user_id <> ALL (v_users)) THEN
    RAISE EXCEPTION 'VOL_REFUSED the fixture organization has another member';
  END IF;
  -- rows in descending ranges of their number, owner F then G (disjoint ranges); then any other row of the two owners
  FOREACH k IN ARRAY ARRAY['f', 'g'] LOOP
    v_u := (SELECT u.id FROM auth.users u WHERE u.email = 'fx4271vol-' || k || '@example.test');
    CONTINUE WHEN v_u IS NULL;
    SELECT coalesce(max(substr(m.local_message_id, 13)::bigint), 0) INTO v_hi FROM public.cloud_messages m WHERE m.owner_user_id = v_u;
    WHILE v_hi > 0 AND clock_timestamp() - t0 < interval '{DEL_SECONDS} seconds' LOOP   /*VOL:time_box*/
      v_lo := greatest(v_hi - {DEL_CHUNK}, 0);
      DELETE FROM public.cloud_messages m
       WHERE m.owner_user_id = v_u AND m.source_install_id = md5('fx4271vol-install-' || k)::uuid AND m.channel_kind IN ('email', 'text')
         AND m.local_message_id > 'fx4271vol-' || k || '-' || lpad(v_lo::text, 7, '0') AND m.local_message_id <= 'fx4271vol-' || k || '-' || lpad(v_hi::text, 7, '0');
      GET DIAGNOSTICS d = ROW_COUNT;
      v_del := v_del + d;
      v_hi := v_lo;
    END LOOP;
    v_done := v_done AND v_hi = 0;
  END LOOP;
  IF v_done THEN
    DELETE FROM public.cloud_messages m WHERE m.owner_user_id = ANY (v_users);
    GET DIAGNOSTICS d = ROW_COUNT;
    v_del := v_del + d;
  END IF;
  SELECT count(*) INTO v_left FROM public.cloud_messages m WHERE m.owner_user_id = ANY (v_users);
  IF v_left > 0 THEN
    PERFORM set_config('fx.out', 'VOL_TEARDOWN ' || jsonb_build_object('phase', 1, 'deleted', v_del, 'rows_left', v_left,
      'ms', pg_temp.ms(t0, clock_timestamp()), 'wal_bytes', pg_catalog.pg_wal_lsn_diff(pg_temp.wal(), w0),
      'wal_dir_bytes', pg_temp.wal_facts() -> 'wal_dir_bytes', 'sizes', {SIZES})::text, true);
  ELSE
    DELETE FROM public.organizations WHERE id = ANY (v_orgs);
    DELETE FROM public.cloud_deals WHERE owner_user_id = ANY (v_users);
    GET DIAGNOSTICS d = ROW_COUNT;
    v_deals := d;
    DELETE FROM auth.users WHERE id = ANY (v_users);
    DELETE FROM public.users WHERE id = ANY (v_users);
    DELETE FROM public.billing_change_log WHERE organization_id = ANY (v_orgs);
    -- indexed checks only. The scan of EVERY uuid column is vol-census.sql, a read-only file of its own (SR review S3): it was
    -- inside this deleting transaction, where a 25 s cancel would have rolled the deletes back and every re-send repeated it.
    SELECT (SELECT count(*) FROM auth.users u WHERE u.email LIKE 'fx4271vol-%@example.test')
         + (SELECT count(*) FROM public.organizations o WHERE o.slug = 'fx4271vol')
         + (SELECT count(*) FROM public.cloud_deals x WHERE x.owner_user_id = ANY (v_users))
         + (SELECT count(*) FROM public.cloud_message_links x WHERE x.owner_user_id = ANY (v_users))
         + (SELECT count(*) FROM public.cloud_messages x WHERE x.owner_user_id = ANY (v_users)) INTO n;
    IF n > 0 THEN
      RAISE EXCEPTION 'VOL_TEARDOWN_INCOMPLETE % rows remain, nothing removed in phase 2', n;
    END IF;
    PERFORM set_config('fx.out', 'VOL_TEARDOWN ' || jsonb_build_object('phase', 2, 'deleted', v_del, 'deals_removed', v_deals, 'owners_removed', cardinality(v_users),
      'organizations_removed', cardinality(v_orgs), 'remaining', 0, 'ms', pg_temp.ms(t0, clock_timestamp()),
      'wal_dir_bytes', pg_temp.wal_facts() -> 'wal_dir_bytes', 'space', {SPACE}, 'sizes', {SIZES})::text, true);
  END IF;
END
$volteardown$;
SELECT current_setting('fx.out') AS result;
""")

# S3 (SR review): the scan of every uuid column, as a read-only file of its own. The fixture's users and organization have FIXED
# ids (USER_ID, ORG_ID), so the same file works before teardown (it finds the fixture: what teardown will touch, and how long the
# scan takes) and after (it finds nothing: the proof). A census that finds nothing proves something only if the before-run found
# the fixture: the reader (census_check) refuses an after-run without a before-run that found it.
CENSUS = (head('vol-census', 'rolled_back', 'volume census: every uuid column of public and auth counted for the fixture ids (read-only); before teardown and after it')
          + f"""DO $volcensus$
DECLARE v_users uuid[] := ARRAY[{USER_ID('f')}, {USER_ID('g')}]; v_orgs uuid[] := ARRAY[{ORG_ID}]; v_ids uuid[]; t record; n bigint;
        refs jsonb := '{{}}'; slow jsonb := '[]'; cols integer := 0; t0 timestamptz := clock_timestamp(); t1 timestamptz; ms bigint;
BEGIN
  v_ids := v_users || v_orgs;
  FOR t IN SELECT s.nspname AS sch, c.relname AS tab, a.attname AS col, a.atttypid = 'uuid'::regtype AS is_uuid
             FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class c ON c.oid = a.attrelid JOIN pg_catalog.pg_namespace s ON s.oid = c.relnamespace
            WHERE s.nspname IN ('public', 'auth') AND c.relkind IN ('r', 'p') AND a.attnum > 0 AND NOT a.attisdropped
              AND (a.atttypid = 'uuid'::regtype OR a.attname = 'organization_id')
            ORDER BY s.nspname COLLATE "C", c.relname COLLATE "C", a.attname COLLATE "C" LOOP
    cols := cols + 1;
    t1 := clock_timestamp();
    IF t.is_uuid THEN
      EXECUTE format('SELECT count(*) FROM %I.%I WHERE %I = ANY ($1)', t.sch, t.tab, t.col) INTO n USING v_ids;
    ELSE
      EXECUTE format('SELECT count(*) FROM %I.%I WHERE %I::text = ANY ($1::text[])', t.sch, t.tab, t.col) INTO n USING v_orgs;
    END IF;
    ms := (extract(epoch FROM clock_timestamp() - t1) * 1000)::bigint;
    IF n > 0 THEN refs := refs || jsonb_build_object(t.sch || '.' || t.tab || '.' || t.col, n); END IF;
    IF ms >= 200 THEN slow := slow || jsonb_build_array(jsonb_build_array(t.sch || '.' || t.tab || '.' || t.col, ms)); END IF;
  END LOOP;
  RAISE EXCEPTION 'VOL_CENSUS %', jsonb_build_object('ids', jsonb_build_object('users', to_jsonb(v_users), 'orgs', to_jsonb(v_orgs)),
    'columns', cols, 'refs', refs, 'slow', slow,
    'owners_by_email', (SELECT count(*) FROM auth.users u WHERE u.email LIKE 'fx4271vol-%@example.test'),
    'orgs_by_slug', (SELECT count(*) FROM public.organizations o WHERE o.slug = 'fx4271vol'),
    'ms', (extract(epoch FROM clock_timestamp() - t0) * 1000)::bigint)::text;
END
$volcensus$;
""")

V3A_ABSENT = """DO $volv3a$
BEGIN
  IF pg_catalog.to_regclass('public.cloud_off_purges') IS NOT NULL THEN
    RAISE EXCEPTION 'VOL_REFUSED 20261209100000 is committed here: send the measurements before it is applied or after its rollback';
  END IF;
END
$volv3a$;
"""

I64MAX = '9223372036854775807'


def stmt_body(stmt):
    """the text PostgreSQL stores as prosrc: what lies between the dollar quotes"""
    return stmt.split('AS $f$', 1)[1].rsplit('$f$;', 1)[0]


def override_block(bytes_value, rows_value, why):
    """Round 4: the migration has TWO threshold functions (bytes, rows). A measuring file overrides BOTH, so it forces exactly the path
    it measures, and checks both overrides by the md5 of the stored body (prosrc), not by a value that another body could also return.
    bytes_value / rows_value: a SQL literal, or None to leave that function to the caller (the byte cap of vol-m-purge is dynamic)."""
    sql, checks = '', []
    for fn, val in ((BYTES_FN, bytes_value), (ROWS_FN, rows_value)):
        if val is None:
            continue
        st = thr_stmt(f'{val}::bigint  /*VOL: {why}*/', fn)
        sql += st
        checks.append(f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.{fn}()')) IS DISTINCT FROM '{md5(stmt_body(st))}'")
    chk = ("DO $volthr$\nBEGIN\n  IF " + "\n     OR ".join(checks)
           + " THEN RAISE EXCEPTION 'VOL_FIXTURE threshold override not applied'; END IF;   /*VOL:thr_check*/\nEND\n$volthr$;\n")
    return sql + chk


THR_INCALL = override_block(I64MAX, I64MAX, 'in-call path in this call')


def m_off(k):
    name = f'vol-m-off-{k}'
    return name, (head(name, 'rolled_back', f'volume measure: PR-1 migration text, then one turn-off of owner {k.upper()} (in-call delete), timed; then undone')
                  + HELPERS + WAL_HELPERS + V3A_ABSENT + WAL_GUARD_DO + '-- ======== PR-1 migration text (20261209100000), unchanged\n' + MIGRATION
                  + '\n-- ======== FIXTURE: BOTH thresholds (bytes and rows) at their maximum in this call, so the turn-off deletes in the call\n' + THR_INCALL
                  + f"""DO $voloff$
DECLARE v_u uuid := {OWNER(k)}; t0 timestamptz; t1 timestamptz; a text; j jsonb; w0 pg_lsn; v_wal numeric; b0 jsonb; b1 jsonb;
        v_left bigint; v_rows bigint; v_bytes bigint; v_ok boolean; v_why text; v_links bigint; v_links_left bigint; v_deals bigint; v_deals_left bigint;
BEGIN
  IF v_u IS NULL THEN RAISE EXCEPTION 'VOL_REFUSED no fixture owner {k}'; END IF;
  BEGIN
    b0 := pg_temp.blocks();
    w0 := pg_temp.wal();
    t0 := clock_timestamp();
    a := pg_temp.call_as(v_u, format('SELECT to_jsonb(public.set_my_cloud_autosave(%L::uuid, false, NULL::integer, NULL::uuid))', v_u), 'authenticated');
    t1 := clock_timestamp();
    v_wal := pg_catalog.pg_wal_lsn_diff(pg_temp.wal(), w0);
    b1 := pg_temp.blocks();
    SELECT count(*) INTO v_left FROM public.cloud_messages m WHERE m.owner_user_id = v_u;
    SELECT count(*) INTO v_links_left FROM public.cloud_message_links l WHERE l.owner_user_id = v_u;
    SELECT count(*) INTO v_deals_left FROM public.cloud_deals d WHERE d.owner_user_id = v_u;
    RAISE SQLSTATE 'VL001';                                                       /*VOL:undo*/
  EXCEPTION WHEN SQLSTATE 'VL001' THEN NULL;
  END;
  -- undone: the owner's rows are back; count and size them now (after the timed call, so the timing is not warmed by it)
  SELECT count(*), coalesce(sum(pg_catalog.pg_column_size(m.body_text)), 0) INTO v_rows, v_bytes FROM public.cloud_messages m WHERE m.owner_user_id = v_u;
  SELECT count(*) INTO v_links FROM public.cloud_message_links l WHERE l.owner_user_id = v_u;
  SELECT count(*) INTO v_deals FROM public.cloud_deals d WHERE d.owner_user_id = v_u;
  j := pg_temp.j(a);
  v_ok := j ->> 'success' = 'true' AND (j -> 'deleted' ->> 'messages')::bigint = v_rows AND v_rows > 0 AND v_left = 0   /*VOL:did_work*/
          AND v_links = v_rows / {EVERY_G if k == 'g' else EVERY_F} AND v_links > 0 AND v_links_left = 0 AND v_deals > 0 AND v_deals_left = 0 AND (j -> 'deleted' ->> 'deals')::bigint = v_deals;   /*VOL:links_did_work*/
  v_why := CASE WHEN j ->> 'success' IS DISTINCT FROM 'true' THEN 'turn-off answered ' || left(a, 200)
                WHEN v_rows = 0 THEN 'the owner has no rows'
                WHEN (j -> 'deleted' ->> 'messages')::bigint IS DISTINCT FROM v_rows THEN 'deleted ' || coalesce(j -> 'deleted' ->> 'messages', 'null') || ' of ' || v_rows
                WHEN v_left <> 0 THEN v_left || ' rows left after the call'
                WHEN v_links <> v_rows / {EVERY_G if k == 'g' else EVERY_F} OR v_links = 0 THEN 'links ' || v_links || ' for ' || v_rows || ' rows: not the fixture links'
                WHEN v_links_left <> 0 OR v_deals_left <> 0 THEN 'links or deals left after the call: ' || v_links_left || ' / ' || v_deals_left
                WHEN (j -> 'deleted' ->> 'deals')::bigint IS DISTINCT FROM v_deals THEN 'deals deleted ' || coalesce(j -> 'deleted' ->> 'deals', 'null') || ' of ' || v_deals END;
  RAISE EXCEPTION 'VOL_M_OFF %', jsonb_build_object('owner', '{k}', 'measured', v_ok, 'why', v_why, 'ms', pg_temp.ms(t0, t1),
    'rows', v_rows, 'links', v_links, 'deals', v_deals, 'stored', v_bytes, 'wal_bytes', v_wal, 'blocks_before', b0, 'blocks_after', b1, 'sizes', {SIZES})::text;
END
$voloff$;
""")


SCAN = (head('vol-m-scan', 'rolled_back', 'volume measure: per-owner count and size scans (pg_column_size, then octet_length), timed')
        + HELPERS + f"""DO $volscan$
DECLARE t timestamptz; r jsonb := '{{}}'; k text; u uuid; n bigint; pcs bigint; oct bigint; m1 bigint; m2 bigint; m3 bigint; nl bigint;
BEGIN
  FOREACH k IN ARRAY ARRAY['f', 'g'] LOOP
    u := (SELECT x.id FROM auth.users x WHERE x.email = 'fx4271vol-' || k || '@example.test');
    IF u IS NULL THEN RAISE EXCEPTION 'VOL_REFUSED no fixture owner %', k; END IF;
    t := clock_timestamp();
    SELECT count(*) INTO n FROM public.cloud_messages m WHERE m.owner_user_id = u;
    m1 := pg_temp.ms(t, clock_timestamp()); t := clock_timestamp();
    SELECT coalesce(sum(pg_catalog.pg_column_size(m.body_text)), 0) INTO pcs FROM public.cloud_messages m WHERE m.owner_user_id = u;   /*VOL:scan_pcs*/
    m2 := pg_temp.ms(t, clock_timestamp()); t := clock_timestamp();
    SELECT coalesce(sum(octet_length(m.body_text)), 0) INTO oct FROM public.cloud_messages m WHERE m.owner_user_id = u;                /*VOL:scan_octet*/
    m3 := pg_temp.ms(t, clock_timestamp());
    SELECT count(*) INTO nl FROM public.cloud_message_links l WHERE l.owner_user_id = u;   /*VOL:scan_links*/
    r := r || jsonb_build_object(k, jsonb_build_object('rows', n, 'links', nl, 'stored', pcs, 'raw', oct, 'ms_count', m1, 'ms_pg_column_size', m2,
                                                    'ms_octet_length', m3, 'stored_over_raw', CASE WHEN oct > 0 THEN round(pcs::numeric / oct, 4) END));
  END LOOP;
  RAISE EXCEPTION 'VOL_M_SCAN %', jsonb_build_object('owners', r, 'blocks', pg_temp.blocks(), 'sizes', {SIZES})::text;
END
$volscan$;
""")

PURGE = (head('vol-m-purge', 'rolled_back', 'volume measure: PR-1 migration text, threshold = half of F stored bytes, batched turn-off of F, one cloud_off_purge, timed')
         + HELPERS + WAL_HELPERS + V3A_ABSENT + WAL_GUARD_DO + '-- ======== PR-1 migration text (20261209100000), unchanged\n' + MIGRATION
         + '\n-- ======== FIXTURE: the row threshold at its maximum (the byte threshold is set below, half of F)\n' + override_block(None, I64MAX, 'row term out of this measure') + f"""
DO $volpurge$
DECLARE v_u uuid := {OWNER('f')}; v_rows bigint; v_bytes bigint; v_cap bigint; v_run uuid; t0 timestamptz; t1 timestamptz; t2 timestamptz; t3 timestamptz;
        a text; j jsonb; p text; pj jsonb; v_rows2 bigint; v_bytes2 bigint; v_owed boolean; v_ok boolean; v_why text; w0 pg_lsn; v_wal numeric; v_links_left bigint;
BEGIN
  IF v_u IS NULL THEN RAISE EXCEPTION 'VOL_REFUSED no fixture owner f'; END IF;
  SELECT count(*), coalesce(sum(pg_catalog.pg_column_size(m.body_text)), 0) INTO v_rows, v_bytes FROM public.cloud_messages m WHERE m.owner_user_id = v_u;
  v_cap := v_bytes / 2;
  -- FIXTURE: the byte threshold = half of F's stored bytes (the value PR-0 recommends if this tier is the largest passing one)
  EXECUTE replace({'$thr$' + thr_stmt('@@CAP@@::bigint  /*VOL: half of the tier in this call*/') + '$thr$'}, '@@CAP@@', v_cap::text);
  IF public._cloud_off_inline_max_bytes() IS DISTINCT FROM v_cap THEN RAISE EXCEPTION 'VOL_FIXTURE threshold override not applied'; END IF;
  -- the row threshold stays out of this measure (the byte term alone sends F to the batched path)
  -- FIXTURE (DIRECT, as the erase job's claim and finish write it): one finished live run whose scope round started
  INSERT INTO public.cloud_blob_erase_runs (mode, outcome, started_at, ended_at, scope_step_at, counts)
  VALUES ('live', 'ok', now() - interval '11 minutes', now() - interval '10 minutes', now() - interval '10 minutes', '{{"fx4271vol": 1}}')
  RETURNING id INTO v_run;
  IF NOT public._cloud_erase_job_live() THEN RAISE EXCEPTION 'VOL_FIXTURE the live run is not seen'; END IF;
  t0 := clock_timestamp();
  a := pg_temp.call_as(v_u, format('SELECT to_jsonb(public.set_my_cloud_autosave(%L::uuid, false, NULL::integer, NULL::uuid))', v_u), 'authenticated');
  t1 := clock_timestamp();
  -- the batched turn-off deletes the owner's deals in THIS call, and the links go with them (cascade); the purge below deletes only messages
  SELECT count(*) INTO v_links_left FROM public.cloud_message_links l WHERE l.owner_user_id = v_u;
  j := pg_temp.j(a);
  v_owed := EXISTS (SELECT 1 FROM public.cloud_off_purges o WHERE o.owner_user_id = v_u);
  -- FIXTURE: F's owed purge first in line (another owner may owe one on this database)
  UPDATE public.cloud_off_purges SET requested_at = now() - interval '100 years' WHERE owner_user_id = v_u;
  w0 := pg_temp.wal();
  t2 := clock_timestamp();
  p := pg_temp.call_as(NULL, format('SELECT public.cloud_off_purge(%L::uuid, false, 5000)', v_run), 'service_role');
  t3 := clock_timestamp();
  v_wal := pg_catalog.pg_wal_lsn_diff(pg_temp.wal(), w0);
  pj := pg_temp.j(p);
  SELECT count(*), coalesce(sum(pg_catalog.pg_column_size(m.body_text)), 0) INTO v_rows2, v_bytes2 FROM public.cloud_messages m WHERE m.owner_user_id = v_u;
  v_ok := j ->> 'success' = 'true' AND v_owed AND (j -> 'deleted' ->> 'messages')::bigint = v_rows AND v_rows > 0
          AND pj ->> 'ok' = 'true' AND pj ->> 'state' IN ('more', 'purged') AND (pj ->> 'rows')::bigint = v_rows - v_rows2 AND v_rows - v_rows2 > 0   /*VOL:did_work*/
          AND v_links_left = 0;   /*VOL:links_did_work*/
  v_why := CASE WHEN j ->> 'success' IS DISTINCT FROM 'true' THEN 'turn-off answered ' || left(a, 200)
                WHEN NOT v_owed THEN 'the turn-off did not take the batched path'
                WHEN pj ->> 'ok' IS DISTINCT FROM 'true' THEN 'purge answered no ok (state ' || coalesce(pj ->> 'state', 'none') || ')'
                WHEN v_links_left <> 0 THEN v_links_left || ' links left after the batched turn-off (the deal delete did not cascade)'
                WHEN v_rows - v_rows2 <= 0 THEN 'the purge deleted none of F''s rows'
                WHEN (pj ->> 'rows')::bigint IS DISTINCT FROM v_rows - v_rows2 THEN 'purge rows ' || (pj ->> 'rows') || ' but F lost ' || (v_rows - v_rows2) END;
  RAISE EXCEPTION 'VOL_M_PURGE %', jsonb_build_object('measured', v_ok, 'why', v_why, 'rows', v_rows, 'stored', v_bytes, 'cap', v_cap,
    'off_batched_ms', pg_temp.ms(t0, t1), 'links_left_after_turn_off', v_links_left, 'purge_ms', pg_temp.ms(t2, t3), 'purge_state', pj ->> 'state', 'purge_rows', v_rows - v_rows2,
    'purge_bytes', v_bytes - v_bytes2, 'wal_bytes', v_wal, 'sizes', {SIZES})::text;
END
$volpurge$;
""")


# Round 4: owner G (100,000 rows, 100,000 links, one deal) on the BATCHED path: the row threshold at 0 and the byte threshold at its
# maximum, a finished live run with scope_step_at planted as vol-m-purge does. Records: (i) the byte/row scan alone, timed (the
# turn-off's own read: messages count + stored bytes, and the file rows it adds to the row count); (ii) the batched turn-off: its
# duration, the log (WAL) written around it, the block counters, and did-work checks (success, a purge owed, the links gone, the deal
# gone, every message still there); (iii) one cloud_off_purge(run, false, 5000) for G: duration, rows and bytes handled, log.
PURGE_G = (head('vol-m-purge-g', 'rolled_back', 'volume measure: PR-1 migration text, row threshold 0 and byte threshold at maximum, batched turn-off of G (links in the call), one cloud_off_purge, timed')
           + HELPERS + WAL_HELPERS + V3A_ABSENT + WAL_GUARD_DO + '-- ======== PR-1 migration text (20261209100000), unchanged\n' + MIGRATION
           + '\n-- ======== FIXTURE: the row threshold at 0 and the byte threshold at its maximum, so the batched path is taken by the row term\n'
           + override_block(I64MAX, '0', 'batched path by the row term in this call') + f"""
DO $volpurgeg$
DECLARE v_u uuid := {OWNER('g')}; v_run uuid; v_rows bigint; v_files bigint; v_bytes bigint; v_links bigint; v_deals bigint;
        s0 timestamptz; s1 timestamptz; t0 timestamptz; t1 timestamptz; t2 timestamptz; t3 timestamptz; a text; j jsonb; p text; pj jsonb;
        w0 pg_lsn; w1 pg_lsn; v_wal_off numeric; v_wal_purge numeric; b0 jsonb; b1 jsonb; v_links_left bigint; v_deals_left bigint; v_msgs_after bigint;
        v_owed boolean; v_rows2 bigint; v_bytes2 bigint; v_ok boolean; v_why text;
BEGIN
  IF v_u IS NULL THEN RAISE EXCEPTION 'VOL_REFUSED no fixture owner g'; END IF;
  -- (i) the scan alone, as the turn-off reads it: messages (count, stored bytes) and file rows (they count as rows)
  s0 := clock_timestamp();
  SELECT count(*), coalesce(sum(pg_catalog.pg_column_size(m.body_text)), 0) INTO v_rows, v_bytes FROM public.cloud_messages m WHERE m.owner_user_id = v_u;
  SELECT count(*) INTO v_files FROM public.cloud_message_files f WHERE f.owner_user_id = v_u;
  s1 := clock_timestamp();
  SELECT count(*) INTO v_links FROM public.cloud_message_links l WHERE l.owner_user_id = v_u;
  SELECT count(*) INTO v_deals FROM public.cloud_deals d WHERE d.owner_user_id = v_u;
  -- FIXTURE (DIRECT, as the erase job's claim and finish write it): one finished live run whose scope round started
  INSERT INTO public.cloud_blob_erase_runs (mode, outcome, started_at, ended_at, scope_step_at, counts)
  VALUES ('live', 'ok', now() - interval '11 minutes', now() - interval '10 minutes', now() - interval '10 minutes', '{{"fx4271vol": 1}}')
  RETURNING id INTO v_run;
  IF NOT public._cloud_erase_job_live() THEN RAISE EXCEPTION 'VOL_FIXTURE the live run is not seen'; END IF;
  -- (ii) the batched turn-off: the owner's deal (and with it the links) goes in this call; the messages stay for the purge
  b0 := pg_temp.blocks();
  w0 := pg_temp.wal();
  t0 := clock_timestamp();
  a := pg_temp.call_as(v_u, format('SELECT to_jsonb(public.set_my_cloud_autosave(%L::uuid, false, NULL::integer, NULL::uuid))', v_u), 'authenticated');
  t1 := clock_timestamp();
  w1 := pg_temp.wal();
  v_wal_off := pg_catalog.pg_wal_lsn_diff(w1, w0);
  b1 := pg_temp.blocks();
  SELECT count(*) INTO v_links_left FROM public.cloud_message_links l WHERE l.owner_user_id = v_u;
  SELECT count(*) INTO v_deals_left FROM public.cloud_deals d WHERE d.owner_user_id = v_u;
  SELECT count(*) INTO v_msgs_after FROM public.cloud_messages m WHERE m.owner_user_id = v_u;
  j := pg_temp.j(a);
  v_owed := EXISTS (SELECT 1 FROM public.cloud_off_purges o WHERE o.owner_user_id = v_u);
  -- FIXTURE: G's owed purge first in line (another owner may owe one on this database)
  UPDATE public.cloud_off_purges SET requested_at = now() - interval '100 years' WHERE owner_user_id = v_u;
  -- (iii) one purge call for G
  w0 := pg_temp.wal();
  t2 := clock_timestamp();
  p := pg_temp.call_as(NULL, format('SELECT public.cloud_off_purge(%L::uuid, false, 5000)', v_run), 'service_role');
  t3 := clock_timestamp();
  v_wal_purge := pg_catalog.pg_wal_lsn_diff(pg_temp.wal(), w0);
  pj := pg_temp.j(p);
  SELECT count(*), coalesce(sum(pg_catalog.pg_column_size(m.body_text)), 0) INTO v_rows2, v_bytes2 FROM public.cloud_messages m WHERE m.owner_user_id = v_u;
  v_ok := j ->> 'success' = 'true' AND v_owed AND v_rows > 0 AND v_msgs_after = v_rows AND (j -> 'deleted' ->> 'messages')::bigint = v_rows   /*VOL:did_work*/
          AND v_links > 0 AND v_links_left = 0 AND v_deals > 0 AND v_deals_left = 0 AND (j -> 'deleted' ->> 'deals')::bigint = v_deals   /*VOL:links_did_work*/
          AND pj ->> 'ok' = 'true' AND pj ->> 'state' IN ('more', 'purged') AND (pj ->> 'rows')::bigint = v_rows - v_rows2 AND v_rows - v_rows2 > 0;
  v_why := CASE WHEN j ->> 'success' IS DISTINCT FROM 'true' THEN 'turn-off answered ' || left(a, 200)
                WHEN NOT v_owed THEN 'the turn-off did not take the batched path'
                WHEN v_msgs_after <> v_rows THEN 'messages deleted in the batched turn-off: ' || v_rows || ' before, ' || v_msgs_after || ' after'
                WHEN v_links = 0 OR v_deals = 0 THEN 'owner G has no links or no deal: not the fixture'
                WHEN v_links_left <> 0 OR v_deals_left <> 0 THEN 'links or deals left after the batched turn-off: ' || v_links_left || ' / ' || v_deals_left
                WHEN (j -> 'deleted' ->> 'deals')::bigint IS DISTINCT FROM v_deals THEN 'deals counted ' || coalesce(j -> 'deleted' ->> 'deals', 'null') || ' of ' || v_deals
                WHEN pj ->> 'ok' IS DISTINCT FROM 'true' THEN 'purge answered no ok (state ' || coalesce(pj ->> 'state', 'none') || ')'
                WHEN v_rows - v_rows2 <= 0 THEN 'the purge deleted none of G''s rows'
                WHEN (pj ->> 'rows')::bigint IS DISTINCT FROM v_rows - v_rows2 THEN 'purge rows ' || (pj ->> 'rows') || ' but G lost ' || (v_rows - v_rows2) END;
  RAISE EXCEPTION 'VOL_M_PURGE_G %', jsonb_build_object('measured', v_ok, 'why', v_why, 'rows', v_rows, 'files', v_files, 'stored', v_bytes, 'links', v_links, 'deals', v_deals,
    'scan_ms', pg_temp.ms(s0, s1), 'off_batched_ms', pg_temp.ms(t0, t1), 'off_wal_bytes', v_wal_off, 'blocks_before', b0, 'blocks_after', b1,
    'links_left', v_links_left, 'deals_left', v_deals_left, 'messages_after_off', v_msgs_after, 'owed', v_owed,
    'purge_ms', pg_temp.ms(t2, t3), 'purge_state', pj ->> 'state', 'purge_rows', v_rows - v_rows2, 'purge_bytes', v_bytes - v_bytes2, 'purge_wal_bytes', v_wal_purge,
    'thr_rows', public._cloud_off_inline_max_rows(), 'thr_bytes', public._cloud_off_inline_max_bytes(), 'sizes', {SIZES})::text;
END
$volpurgeg$;
""")

GROW_FILES = dict([grow('g', G_ROWS, CHUNK_G, MAX_ADD_G, str(G_LEN),
                        f'volume grow: COMMITS owner G small rows ({G_LEN} characters) toward {G_ROWS}, time-boxed; re-send until done')]
                  + [grow('f', TIERS[t], CHUNK_F, MAX_ADD_F, LEN_F_SQL,
                          f'volume grow: COMMITS owner F mixed rows toward tier {t} ({TIERS[t]} rows, {f_bytes(TIERS[t])} raw bytes), time-boxed; re-send until done')
                     for t in UP])
SHRINK_FILES = dict(shrink(t) for t in DOWN)
VOL_FILES = {'vol-state': STATE, 'vol-census': CENSUS, 'vol-setup': SETUP, **GROW_FILES, **SHRINK_FILES, 'vol-teardown': TEARDOWN,
             'vol-m-scan': SCAN, 'vol-m-off-f': m_off('f')[1], 'vol-m-off-g': m_off('g')[1], 'vol-m-purge': PURGE, 'vol-m-purge-g': PURGE_G}
KIND = {n: ('commits' if n in ('vol-setup', 'vol-teardown') or n.startswith(('vol-grow-', 'vol-shrink-')) else 'rolled_back') for n in VOL_FILES}
KIND.update({'presit-read': 'rolled_back', 'presit-fp-pre': 'fragment', 'presit-fp-cols': 'fragment'})
MARKER = {'vol-state': 'VOL_STATE', 'vol-census': 'VOL_CENSUS', 'vol-setup': 'VOL_SETUP', 'vol-teardown': 'VOL_TEARDOWN', 'vol-m-scan': 'VOL_M_SCAN',
          'vol-m-off-f': 'VOL_M_OFF', 'vol-m-off-g': 'VOL_M_OFF', 'vol-m-purge': 'VOL_M_PURGE', 'vol-m-purge-g': 'VOL_M_PURGE_G', 'presit-read': 'PRESIT_STATE'}
MARKER.update({n: 'VOL_GROW' for n in GROW_FILES})
MARKER.update({n: 'VOL_SHRINK' for n in SHRINK_FILES})

# ================================================================================================ dry-run twins
# Round 3: the first real send found that grow could never run (a static reference to a table that exists only after
# 20261209100000). A committing file is now preceded by its DRY-RUN TWIN: the same text with one exact list of substitutions
# (below; each must match exactly once or the generator raises), ended by RAISE EXCEPTION so everything it did rolls back.
# A dry run proves the statements plan and run against the real layout and the checks decide as they should. It does NOT prove the
# commit itself (nothing is committed), nor the real duration (the bounded work is a handful of rows, so any time is small).
DRY = {   # real file -> (twin name, [(old, new)] bounds, what)
    'vol-setup': ('vol-dry-setup', [], 'setup run whole'),
    'vol-teardown': ('vol-dry-teardown', [(f'v_lo := greatest(v_hi - {DEL_CHUNK}, 0);', 'v_lo := greatest(v_hi - 5, 0);'),
                                           (f"clock_timestamp() - t0 < interval '{DEL_SECONDS} seconds'", "clock_timestamp() - t0 < interval '2 seconds'")], 'teardown with 5-row ranges'),
}
for _t in DOWN:
    DRY[f'vol-shrink-f-{_t}'] = (f'vol-dry-shrink-f-{_t}', [(f'v_lo := greatest(v_hi - {DEL_CHUNK}, {TIERS[_t]});', f'v_lo := greatest(v_hi - 5, {TIERS[_t]});'),
                                                             (f"clock_timestamp() - t0 < interval '{DEL_SECONDS} seconds'", "clock_timestamp() - t0 < interval '2 seconds'")], 'shrink with 5-row ranges')
for _n, _tgt, _chunk, _add in [('vol-grow-g', G_ROWS, CHUNK_G, MAX_ADD_G)] + [(f'vol-grow-f-{_t}', TIERS[_t], CHUNK_F, MAX_ADD_F) for _t in UP]:
    DRY[_n] = (_n.replace('vol-grow-', 'vol-dry-grow-'), [(f'v_k := least({_chunk}, {_tgt} - v_n);', f'v_k := least({DRY_ROWS}, {_tgt} - v_n);'),
                                                       (f'v_n - v_n0 < {_add} AND', f'v_n - v_n0 < {DRY_ROWS} AND')], f'grow of {DRY_ROWS} rows')


def dry_twin(name, real_text):
    twin_name, bounds, what = DRY[name]
    lines = real_text.split('\n', 4)
    assert lines[0].startswith(f'-- {name}.sql ') and lines[4].startswith('SET LOCAL lock_timeout')
    body = lines[4]
    for old, new in bounds:
        assert body.count(old) == 1, (name, old)
        body = body.replace(old, new)
    marks = []

    def _sub(m):
        marks.append(m.group(1))
        return f"v_dry := {m.group(2)}::text;"
    body, n = re.subn(r"PERFORM set_config\('fx\.out', '(VOL_[A-Z]+) ' \|\| (.*?)::text, true\);", _sub, body, flags=re.S)
    assert n >= 1, name
    tail = "SELECT current_setting('fx.out') AS result;\n"
    assert body.endswith(tail)
    body = body[:-len(tail)]
    # one unconditional final RAISE (the call-shape rule: the last statement of the DO body), fed by the branch results
    body, n1 = re.subn(r'(DO \$vol\w+\$\nDECLARE )', r'\1v_dry text; ', body, count=1)
    assert n1 == 1, name
    body, n2 = re.subn(r"\nEND\n(\$vol\w+\$;\n)$", lambda m: f"\n  RAISE EXCEPTION '{DRY_PREFIX}{marks[0][4:]} %', v_dry;   /*VOL:dry_raise*/\nEND\n{m.group(1)}", body)
    assert n2 == 1, name
    head4 = (f"-- {twin_name}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
             f"-- DRY-RUN DATABASE ONLY. DRY-RUN TWIN of {name}.sql ({what}): the same text, ended by RAISE EXCEPTION, so the transaction rolls back and nothing persists.\n"
             f"-- Read with: gen.py report <answer> {twin_name}\n"
             f"-- Send it BEFORE {name}.sql. It cannot prove the commit itself or the real duration.\n")
    return head4 + body, sorted(set(marks))


DRY_FILES, DRY_OF = {}, {}
for _n, (_tn, _b, _w) in DRY.items():
    _txt, _marks = dry_twin(_n, VOL_FILES[_n])
    DRY_FILES[_tn] = _txt
    DRY_OF[_tn] = _n
    VOL_FILES[_tn] = _txt
    KIND[_tn] = 'rolled_back'
    MARKER[_tn] = DRY_PREFIX + _marks[0][4:]

# ================================================================================================ the pre-sitting
FP_PRE_MD5, FP_COLS_MD5 = '62105f05a6fc536e62275199264dda9e', '459e20ec4176cba8023589fe5b342869'
PRESIT = [  # (step, commits?, file (repo-relative), pinned md5 or None for this folder's generated read, check)
    ('P1', False, f'{REL}/presit-fp-pre.sql', FP_PRE_MD5, 'fp-start'),
    ('P2', False, f'{REL}/presit-fp-cols.sql', FP_COLS_MD5, 'cols-start'),
    ('P3', True, 'supabase/tests/backlog-4263-pr11/rollback-20261119100000.sql', 'dafcf8bfa4637d0cc6b3e65247853cb6', 'tags:s2-119-rb'),
    ('P3v', False, f'{REL}/presit-fp-pre.sql', FP_PRE_MD5, 'fp-as-s2v'),
    ('P4', False, f'{REL}/presit-read.sql', None, 'state:p4'),
    ('P5', True, 'supabase/tests/backlog-4271-m1/apply-20261203100000.sql', '9851b5458859cf3d1081818b8f54d6a7', 'tags:s3a-m1'),
    ('P6', True, 'supabase/tests/backlog-4271-m2/apply-20261203110000.sql', 'cbc2ef465d1b032f5fce894aa8ce4e8c', 'tags:s3b-m2'),
    ('P7', True, 'supabase/tests/backlog-4263-pr11/apply-20261119100000.sql', '193e40717f1df1eec0459fe9a20a26eb', 'tags:s4a-119'),
    ('P8', False, 'supabase/tests/backlog-4263-prod/postcheck-final-m2.sql', 'a57eb4d59ec1b591e9e79f00b247188f', 'final:final-m2'),
    ('P9', False, f'{REL}/presit-fp-pre.sql', FP_PRE_MD5, 'fp-as-s4c'),
    ('P10', True, 'supabase/tests/backlog-4273-req/apply-20261207100000.sql', 'f184ec41075af008dd62c1ef58ea7fe7', 'tags:1207'),
    ('P11', False, f'{REL}/presit-read.sql', None, 'state:p11'),
    ('P12', False, 'supabase/tests/backlog-4263-prod/postcheck-20261207100000.sql', 'e72ec4bf0e4496c66a847f9f8cbf8a9b', 'pc-ok'),
    ('P13', False, 'supabase/tests/backlog-4263-prod/postcheck-final-4273r.sql', '56a66fc967dd610b9b32d32f069efddf', 'final:final-4273r'),
    ('P14', False, f'{REL}/presit-fp-pre.sql', FP_PRE_MD5, 'fp-baseline'),
    ('P15', False, f'{REL}/presit-fp-cols.sql', FP_COLS_MD5, 'cols-baseline'),
]
# the recovery files (section 1.2 of the review, in its order), pinned the same way
RECOVERY = [
    ('R1', 'vol-teardown.sql until phase 2, then vol-state.sql (owners false, rows 0)', f'{REL}/vol-teardown.sql', None),
    ('R2', 'any committed 20261209100000: its rollback', 'supabase/tests/backlog-4271-s3a/rollback-20261209100000.sql', None),
    ('R3', 'rollback of 20261207100000', 'supabase/tests/backlog-4273-req/rollback-20261207100000.sql', '9ccc05877a8531960b7e9752146dad82'),
    ('R4', 'rollback of 20261119100000', 'supabase/tests/backlog-4263-pr11/rollback-20261119100000.sql', 'dafcf8bfa4637d0cc6b3e65247853cb6'),
    ('R5', 'rollback of M2 (20261203110000)', 'supabase/tests/backlog-4271-m2/rollback-20261203110000.sql', 'bd78d571e9e1607d3981ea7860f2e522'),
    ('R6', 'rollback of M1 (20261203100000)', 'supabase/tests/backlog-4271-m1/rollback-20261203100000.sql', 'fddf64c3c4213ea20a298ae5db90bc6a'),
    ('R7', 'apply 20261119100000 again', 'supabase/tests/backlog-4263-pr11/apply-20261119100000.sql', '193e40717f1df1eec0459fe9a20a26eb'),
    ('R8', 'fp-pre and fp-cols; compare with P1/P2 by K5 rule (fpcmp rehearsal, colscmp)', f'{REL}/presit-fp-pre.sql', FP_PRE_MD5),
]

# the expected differences of a final post-check on the dry-run database (each with its reason and source):
# MUST HOLD: the four cron jobs exist but are inactive on the dry-run database by design (K5 sitting 1 step 4b, row
#   9c0dc300 on BACKLOG-4273; K1's s3-final of 2026-12-04 the same four);
# REPORT ONLY: service_role holds table grants on submission_checklist_items on the dry-run database (pre-lane; the
#   same line character for character since 2026-12-04, SR's read after K5 sitting 1).
EXPECTED_MUST = [
    'cron job cloud-blob-erase: want 23 * * * * | SELECT public.cloud_blob_erase_invoke() | postgres | active | this database, got 23 * * * * | SELECT public.cloud_blob_erase_invoke() | postgres | inactive | this database',
    'cron job cloud-todo-purge: want 37 4 * * * | SELECT public._cloud_todo_purge() | postgres | active | this database, got 37 4 * * * | SELECT public._cloud_todo_purge() | postgres | inactive | this database',
    'cron job mcp-message-reads-prune: want 41 3 * * * | SELECT public._mcp_prune_message_reads() | postgres | active | this database, got 41 3 * * * | SELECT public._mcp_prune_message_reads() | postgres | inactive | this database',
    'cron job mcp-unused-client-prune: want 53 3 * * * | SELECT public._mcp_prune_unused_clients() | postgres | active | this database, got 53 3 * * * | SELECT public._mcp_prune_unused_clients() | postgres | inactive | this database',
]
EXPECTED_REPORT = 'table submission_checklist_items grants service_role: want , got DELETE,INSERT,MAINTAIN,REFERENCES,SELECT,TRIGGER,TRUNCATE,UPDATE'
# the fp-pre answer at the end of K5's sitting 1 (same configuration as P9: M1, M2, 20261119100000 re-applied after them)
FP_KEYS = ['fn_md5', 'fn_n', 'tbl_md5', 'tbl_n', 'col_md5', 'con_md5', 'trg_md5', 'pol_md5', 'idx_md5', 'ledger_n', 'ledger_max', 'ledger_md5', 'view_md5']

# ================================================================================================ transcribed answers
# Real saved answers of the dry-run database (each the whole saved file; its md5 is checked by the selftest).
REAL = {
    # K5 sitting 1 step 4b: postcheck-final-m2 on M1+M2+20261119100000 (2026-12-06 23:23:44 UTC); md5 29fe26755e866dd2e4b73b7024de50cb
    's4b-final': ('{"message": "Failed to run sql query: ERROR:  22P02: invalid input syntax for type integer: \\"POSTCHECK final-m2 FAILED: cron job cloud-blob-erase: want 23 * * * * | SELECT public.cloud_blob_erase_invoke() | postgres | active | this database, got 23 * * * * | SELECT public.cloud_blob_erase_invoke() | postgres | inactive | this database | cron job cloud-todo-purge: want 37 4 * * * | SELECT public._cloud_todo_purge() | postgres | active | this database, got 37 4 * * * | SELECT public._cloud_todo_purge() | postgres | inactive | this database | cron job mcp-message-reads-prune: want 41 3 * * * | SELECT public._mcp_prune_message_reads() | postgres | active | this database, got 41 3 * * * | SELECT public._mcp_prune_message_reads() | postgres | inactive | this database | cron job mcp-unused-client-prune: want 53 3 * * * | SELECT public._mcp_prune_unused_clients() | postgres | active | this database, got 53 3 * * * | SELECT public._mcp_prune_unused_clients() | postgres | inactive | this database || REPORT ONLY: table submission_checklist_items grants service_role: want , got DELETE,INSERT,MAINTAIN,REFERENCES,SELECT,TRIGGER,TRUNCATE,UPDATE\\"\\n"}\nkt-sql: HTTP 400\n', '29fe26755e866dd2e4b73b7024de50cb'),
    # K5 sitting 1 step 4c: fp-pre after rollback 119, M1, M2, apply 119 (23:23:51); md5 d55793c644fbfd31d1495b4a8f459c44
    's4c-fp': ('[{"line": "fn_md5=7846be9ba3ea5c96e82a51af40fb869f fn_n=566 tbl_md5=4e96f5db4cf6cd54a5100a1a03b3203d tbl_n=142 col_md5=eaeb9f12aa1a0244668c9408f7d75f8c con_md5=57e2cd90d11ced1971caf9e6e810ea52 trg_md5=8c5b985c2c26e789446ed16cf1469365 pol_md5=cd131a2ae25ca1af1c2463f9ff14fd91 idx_md5=c028dfd4d2bc5ad5da1d91a45971ea2d ledger_n=230 ledger_max=20261203110000 ledger_md5=f6ccb6148d4b658148b6cc40ebed2b7d view_md5=c598c84e7f92a957710c0e36f3f67411"}]\nkt-sql: HTTP 200\n', 'd55793c644fbfd31d1495b4a8f459c44'),
    # K5 run C step 8: fp-pre at the end, the current start reference (2026-12-07 00:15:39); md5 3469ea243c86e6894595db397d68d923
    'c8-fp': ('[{"line": "fn_md5=e175a4dbf610d603ada19b41440aa6ae fn_n=561 tbl_md5=59ef5aa4510c778d02db5b0102000f1b tbl_n=138 col_md5=94b33dd914ecbde112badd2f0f1a62d1 con_md5=f07daa2a24106e72815e56ab26220c72 trg_md5=e23f886db91141255e530bb54c346d5d pol_md5=713b2e5f60d4cfe79a35e0a503afeb50 idx_md5=cdffd48136df921bf197501d94a48c7a ledger_n=228 ledger_max=20261123180000 ledger_md5=822ed666bcb6ab9d60ca5787369d184a view_md5=c598c84e7f92a957710c0e36f3f67411"}]\nkt-sql: HTTP 200\n', '3469ea243c86e6894595db397d68d923'),
    # K5 run C step 9: fp-cols at the end (00:15:43); md5 13f68f542496bd5a232ecab466ca3d64
    'c9-cols': ('[{"line": "SET"}, {"line": "SET"}, {"line": "colnp_md5=7e9154ac0b7d06fe5135254974caabeb colnp_n=1562 losing_cloud_deal_checklist_items=0 losing_submission_checklist_items=0 ts_checks=transaction_submissions_actual_rate_check:CHECK (((commission_actual_rate IS NULL) OR ((commission_actual_rate >= (0)::numeric) AND (commission_actual_rate <= (100)::numeric)))) ; transaction_submissions_adjustment_reason_check:CHECK (((commission_adjustment_reason IS NULL) OR ((char_length(btrim(commission_adjustment_reason)) >= 1) AND (char_length(btrim(commission_adjustment_reason)) <= 2000)))) ; transaction_submissions_gross_amount_check:CHECK (((commission_gross_amount IS NULL) OR (commission_gross_amount >= (0)::numeric))) ; transaction_submissions_offered_rate_check:CHECK (((commission_offered_rate IS NULL) OR ((commission_offered_rate >= (0)::numeric) AND (commission_offered_rate <= (100)::numeric)))) ; transaction_submissions_status_check:CHECK (((status)::text = ANY (ARRAY[\'uploading\'::text, \'submitted\'::text, \'under_review\'::text, \'needs_changes\'::text, \'resubmitted\'::text, \'approved\'::text, \'rejected\'::text]))) ; transaction_submissions_transaction_type_check:CHECK (((transaction_type)::text = ANY (ARRAY[(\'purchase\'::character varying)::text, (\'sale\'::character varying)::text, (\'other\'::character varying)::text]))) ts_status=none"}]\nkt-sql: HTTP 200\n', '13f68f542496bd5a232ecab466ca3d64'),
    # K5 sitting 1 step 2: rollback-20261119100000 committed (23:19:39); md5 e087f2f1706ecda8b6c7bfa9ade5e548
    's2-119-rb': ('[{"line": "DO"}, {"line": "DROP TRIGGER"}, {"line": "DROP FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "DELETE 1"}, {"line": "DO"}]\nkt-sql: HTTP 200\n', 'e087f2f1706ecda8b6c7bfa9ade5e548'),
    # K5 sitting 1 step 2v: fp-pre read right after the rollback of 20261119100000 and before M1 (2026-12-06 23:23:23); md5 ab7afd9e64ae41c81150fb1608ab2966
    's2v-fp': ('[{"line": "fn_md5=3e344f85306ff0c780a742ea179530e2 fn_n=560 tbl_md5=59ef5aa4510c778d02db5b0102000f1b tbl_n=138 col_md5=302f594e8cf0f4028caf3b164aa38a69 con_md5=5256380a8d6a7b8551d3e273abf62473 trg_md5=1baebfd7bedc462cacf2b7c226ee7c93 pol_md5=713b2e5f60d4cfe79a35e0a503afeb50 idx_md5=cdffd48136df921bf197501d94a48c7a ledger_n=227 ledger_max=20261123180000 ledger_md5=fb564d26115bec61fcb05282ea4b26aa view_md5=c598c84e7f92a957710c0e36f3f67411"}]\nkt-sql: HTTP 200\n', 'ab7afd9e64ae41c81150fb1608ab2966'),
    # K5 sitting 1 step 3a: apply-20261203100000 committed (23:23:28); md5 d2a956e67a8c5f5e6e8f96ab670e88da
    's3a-m1': ('[{"line": "SET"}, {"line": "DO"}, {"line": "CREATE TABLE"}, {"line": "CREATE INDEX"}, {"line": "CREATE INDEX"}, {"line": "CREATE TABLE"}, {"line": "CREATE INDEX"}, {"line": "CREATE INDEX"}, {"line": "CREATE INDEX"}, {"line": "CREATE TABLE"}, {"line": "CREATE INDEX"}, {"line": "CREATE INDEX"}, {"line": "CREATE INDEX"}, {"line": "CREATE TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "REVOKE"}, {"line": "REVOKE"}, {"line": "REVOKE"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "GRANT"}, {"line": "GRANT"}, {"line": "DROP POLICY"}, {"line": "CREATE POLICY"}, {"line": "DROP POLICY"}, {"line": "CREATE POLICY"}, {"line": "DROP POLICY"}, {"line": "CREATE POLICY"}, {"line": "DO"}, {"line": "ALTER TABLE"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "CREATE TRIGGER"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "CREATE TRIGGER"}, {"line": "CREATE TRIGGER"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "DO"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "DO"}, {"line": "INSERT 0 1"}]\nkt-sql: HTTP 200\n', 'd2a956e67a8c5f5e6e8f96ab670e88da'),
    # K5 sitting 1 step 3b: apply-20261203110000 committed (23:23:35); md5 2ee7cef6ac61894560757154190722a3
    's3b-m2': ('[{"line": "SET"}, {"line": "DO"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "CREATE TRIGGER"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "CREATE TRIGGER"}, {"line": "GRANT"}, {"line": "SET"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "RESET"}, {"line": "REVOKE"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "REVOKE"}, {"line": "DO"}, {"line": "INSERT 0 1"}]\nkt-sql: HTTP 200\n', '2ee7cef6ac61894560757154190722a3'),
    # K5 sitting 1 step 4a: apply-20261119100000 committed (23:23:41); md5 fc260bfd93d92c67fa9eeb05818df8a1
    's4a-119': ('[{"line": "SET"}, {"line": "DO"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "DROP TRIGGER"}, {"line": "CREATE TRIGGER"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "INSERT 0 1"}]\nkt-sql: HTTP 200\n', 'fc260bfd93d92c67fa9eeb05818df8a1'),
    # K5 run C step 6: rollback-20261203110000 committed (00:15:31); md5 6078bc8d063fc85621cb8fa0a2f0d5f0
    'c6-m2-rb': ('[{"line": "SET"}, {"line": "DO"}, {"line": "GRANT"}, {"line": "SET"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "RESET"}, {"line": "REVOKE"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "DROP TRIGGER"}, {"line": "DROP TRIGGER"}, {"line": "DROP FUNCTION"}, {"line": "DROP FUNCTION"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "ALTER TABLE"}, {"line": "GRANT"}, {"line": "DELETE 1"}, {"line": "DO"}]\nkt-sql: HTTP 200\n', '6078bc8d063fc85621cb8fa0a2f0d5f0'),
    # K5 run C step 7: rollback-20261203100000 committed (00:15:35); md5 64b3d07ff8bf3417e5876341c84a43e8
    'c7-m1-rb': ('[{"line": "SET"}, {"line": "DO"}, {"line": "DROP TRIGGER"}, {"line": "DROP TRIGGER"}, {"line": "DO"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "CREATE FUNCTION"}, {"line": "REVOKE"}, {"line": "GRANT"}, {"line": "DROP TRIGGER"}, {"line": "ALTER TABLE"}, {"line": "DROP TABLE"}, {"line": "DROP TABLE"}, {"line": "DROP TABLE"}, {"line": "DROP TABLE"}, {"line": "DROP FUNCTION"}, {"line": "DROP FUNCTION"}, {"line": "DROP FUNCTION"}, {"line": "DELETE 1"}, {"line": "DO"}]\nkt-sql: HTTP 200\n', '64b3d07ff8bf3417e5876341c84a43e8'),
    # K1 commit window step 2: a per-version post-check that held (2026-12-04); md5 48a372f96a66f64c5dc9722807c14701
    'pc-ok': ('[{"line": "ok|"}]\nkt-sql: HTTP 200\n', '48a372f96a66f64c5dc9722807c14701'),
    # 20261207100000 proof: postcheck-20261207100000 on a database without it (2026-12-07 14:30:56); md5 3b6181b0fa5ebce8659ee820871c4651
    'pc-fail': ('{"message": "Failed to run sql query: ERROR:  22P02: invalid input syntax for type integer: \\"POSTCHECK 20261207100000 FAILED: function _cloud_todo_apply_op(uuid,jsonb,text,uuid,jsonb,timestamp with time zone) md5: want 578937ce684aca20cc9c7d6d6c4bd71c, got 5b0df6658b9681c281bc64fd8fbc7846 | ledger row 20261207100000: want true, got false || REPORT ONLY: none\\"\\n"}\nkt-sql: HTTP 400\n', '3b6181b0fa5ebce8659ee820871c4651'),
    # 20261207100000 proof: a read that ends in RAISE (2026-12-07 14:28:45); md5 bfd1f914ffe1400ebaac86a9e52282fd
    'r0-envelope': ('{"message": "Failed to run sql query: ERROR:  P0001: R0-ANSWER {\\"pull\\": \\"e6145730d8039d222d49ab26500144fe\\", \\"push\\": \\"300de7ee13eeffb029773b1c41a900b7\\", \\"apply\\": \\"015f9e647e988e6c81791d9ee4e6750f\\", \\"ledger\\": [\\"20261118110000\\", \\"20261118120000\\", \\"20261118130000\\", \\"20261118140000\\", \\"20261118150000\\", \\"20261118160000\\", \\"20261118170000\\", \\"20261118180000\\", \\"20261118190000\\", \\"20261119100000\\", \\"20261123100000\\", \\"20261123110000\\", \\"20261123120000\\", \\"20261123130000\\", \\"20261123140000\\", \\"20261123150000\\", \\"20261123160000\\", \\"20261123170000\\", \\"20261123180000\\"], \\"apply_op\\": \\"5b0df6658b9681c281bc64fd8fbc7846\\", \\"switches\\": {\\"mcp_enabled\\": false, \\"one_computer\\": false, \\"writes_enabled\\": false, \\"portal_secret_prev_is_null\\": true}, \\"item_json\\": \\"b931d25ccca30e23f3098b35b8b9e1b3\\", \\"fixture_rows\\": {\\"ops\\": 0, \\"items\\": 0, \\"users\\": 0, \\"history\\": 0, \\"call_log\\": 0, \\"connections\\": 0}, \\"mcp_add_todo\\": \\"95e1d7688be6adbfdf2d15a2d65a46af\\", \\"apply_op_meta\\": {\\"proacl\\": [\\"postgres=X/postgres\\"], \\"proowner\\": \\"postgres\\", \\"proconfig\\": [\\"search_path=\\\\\\"\\\\\\"\\"], \\"prosecdef\\": false}, \\"mcp_todo_call\\": \\"4523f7f6e3520281c2826128fb1a79b7\\", \\"message_tables\\": null}\\nCONTEXT:  PL/pgSQL function inline_code_block line 31 at RAISE\\n"}\nkt-sql: HTTP 400\n', 'bfd1f914ffe1400ebaac86a9e52282fd'),
    # K1 bound probe: a statement cancelled by statement_timeout (57014); md5 ac96118df90085b5950f86ba9125c994
    'cancel': ('{"message": "Failed to run sql query: ERROR:  57014: canceling statement due to statement timeout\\nCONTEXT:  SQL statement \\"SELECT pg_sleep(15)\\"\\nPL/pgSQL function inline_code_block line 5 at PERFORM\\n"}\nkt-sql: HTTP 400\n', 'ac96118df90085b5950f86ba9125c994'),
    # K5 sitting 2 W2: a committing setup file (23:30:31); md5 2e2cb729fb0657b64e173dee2d3451fb
    'commit-envelope': ('[{"line": "SET"}, {"line": "SET"}, {"line": "DO"}, {"line": "SET"}, {"line": "DO"}, {"line": "WBP_SETUP item b2da9a2db14be5a4b51729343c7c9e2c hist 2 log 0"}]\nkt-sql: HTTP 200\n', '2e2cb729fb0657b64e173dee2d3451fb'),
    # window-nas-vol first real send 1: vol-state at 51720a62e (2026-12-09 03:00:49 UTC); scratchpad/4271/window-nas-vol/run/v01-state-start.out md5 9009db15e7bb025818e4bf3eb119fc2e
    'v01-state': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_STATE {\\"wal\\": {\\"max_wal_size\\": \\"1024MB\\", \\"min_wal_size\\": \\"80MB\\", \\"wal_keep_size\\": \\"0MB\\", \\"shared_buffers\\": \\"163848kB\\", \\"full_page_writes\\": \\"on\\", \\"checkpoint_timeout\\": \\"300s\\", \\"server_version_num\\": \\"170006\\", \\"max_slot_wal_keep_size\\": \\"4096MB\\", \\"default_toast_compression\\": \\"pglz\\"}, \\"rows\\": {\\"f\\": 0, \\"g\\": 0}, \\"deals\\": {\\"f\\": 0, \\"g\\": 0}, \\"links\\": {\\"f\\": 0, \\"g\\": 0}, \\"sizes\\": {\\"heap\\": 0, \\"toast\\": 0, \\"total\\": 139264, \\"indexes\\": 114688, \\"database\\": 140291219}, \\"slots\\": [], \\"space\\": {\\"tables\\": {\\"cloud_deals\\": {\\"total\\": 237568, \\"indexes\\": 204800}, \\"cloud_messages\\": {\\"total\\": 139264, \\"indexes\\": 114688}, \\"cloud_off_purges\\": null, \\"cloud_message_files\\": {\\"total\\": 49152, \\"indexes\\": 40960}, \\"cloud_message_links\\": {\\"total\\": 98304, \\"indexes\\": 73728}}, \\"database\\": 140291219}, \\"ledger\\": {\\"20261203100000\\": true, \\"20261203110000\\": true, \\"20261207100000\\": true, \\"20261209100000\\": false, \\"20261209110000\\": false}, \\"limits\\": {\\"anon\\": [\\"statement_timeout=3s\\"], \\"service_role\\": null, \\"authenticated\\": [\\"statement_timeout=8s\\"], \\"authenticator\\": [\\"session_preload_libraries=safeupdate\\", \\"statement_timeout=8s\\", \\"lock_timeout=8s\\"]}, \\"owners\\": {\\"f\\": false, \\"g\\": false}, \\"stored\\": {\\"f\\": 0, \\"g\\": 0}, \\"wal_facts\\": {\\"role\\": \\"postgres\\", \\"slots_n\\": 0, \\"archiver\\": {\\"failing\\": false, \\"failed_count\\": 0, \\"last_failed_time\\": null, \\"last_archived_time\\": \\"2026-12-09T02:52:17.706392+00:00\\"}, \\"archive_mode\\": \\"on\\", \\"is_superuser\\": \\"off\\", \\"can_ls_waldir\\": true, \\"wal_dir_bytes\\": 218103808, \\"max_wal_size_bytes\\": 1073741824, \\"archive_command_set\\": true, \\"archive_library_set\\": false, \\"wal_keep_size_bytes\\": 0, \\"slots_inactive_holding\\": 0}, \\"owed_purges\\": null, \\"wal_refusal\\": null, \\"one_computer\\": false, \\"other_active\\": 0}\\nCONTEXT:  PL/pgSQL function inline_code_block line 47 at RAISE\\n"}\nkt-sql: HTTP 400\n', '9009db15e7bb025818e4bf3eb119fc2e'),
    # first real send 2: vol-census, the zero baseline before setup (03:01:44); scratchpad/4271/window-nas-vol/run/v02-census-zero.out md5 9ad3caf7f565f5712b497a46acc65366
    'v02-census': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_CENSUS {\\"ms\\": 114, \\"ids\\": {\\"orgs\\": [\\"e0d6fcf1-eaff-38fe-b638-aec3e34c21bd\\"], \\"users\\": [\\"634d755b-efbc-7226-40f3-386527bada04\\", \\"10571983-4827-dfe9-38cb-897cde5cb7a2\\"]}, \\"refs\\": {}, \\"slow\\": [], \\"columns\\": 427, \\"orgs_by_slug\\": 0, \\"owners_by_email\\": 0}\\nCONTEXT:  PL/pgSQL function inline_code_block line 22 at RAISE\\n"}\nkt-sql: HTTP 400\n', '9ad3caf7f565f5712b497a46acc65366'),
    # first real send 3: vol-setup COMMITTED (03:01:45); scratchpad/4271/window-nas-vol/run/v03-setup.out md5 e4de7dc10c730303b3cc51dc4bd7b7b8
    'v03-setup': ('[{"line": "SET"}, {"line": "SET"}, {"line": "DO"}, {"line": "SET"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "DO"}, {"line": "VOL_SETUP {\\"rows\\": 0, \\"deals\\": 2, \\"owners\\": 2, \\"enabled\\": 2}"}]\nkt-sql: HTTP 200\n', 'e4de7dc10c730303b3cc51dc4bd7b7b8'),
    # first real send 4: vol-grow-g, the 42P01 refusal of the first real grow (03:01:55); nothing committed; scratchpad/4271/window-nas-vol/run/v04-grow-g-1.out md5 a1eb5446cef379b0a3acb01e0f978611
    'v04-grow-refused': ('{"message": "Failed to run sql query: ERROR:  42P01: relation \\"public.cloud_off_purges\\" does not exist\\nLINE 1: ...ff_purges\') IS NOT NULL AND EXISTS (SELECT 1 FROM public.clo...\\n                                                             ^\\nQUERY:  pg_catalog.to_regclass(\'public.cloud_off_purges\') IS NOT NULL AND EXISTS (SELECT 1 FROM public.cloud_off_purges p WHERE p.owner_user_id = v_owner)\\nCONTEXT:  PL/pgSQL function inline_code_block line 9 at IF\\n"}\nkt-sql: HTTP 400\n', 'a1eb5446cef379b0a3acb01e0f978611'),
    # REAL, window-nas-vol/run/t1-scan.out md5 8b86bd657f9d991834c168fd2e3c12ef
    'n-t1-scan': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_M_SCAN {\\"sizes\\": {\\"heap\\": 84869120, \\"toast\\": 196608000, \\"total\\": 312066048, \\"indexes\\": 28262400, \\"database\\": 495430803}, \\"blocks\\": {\\"heap_hit\\": 26787, \\"toast_hit\\": 0, \\"heap_fetched\\": 39081, \\"toast_fetched\\": 0}, \\"owners\\": {\\"f\\": {\\"raw\\": 204800000, \\"rows\\": 20000, \\"links\\": 6666, \\"stored\\": 204864000, \\"ms_count\\": 14, \\"ms_octet_length\\": 10, \\"stored_over_raw\\": 1.0003, \\"ms_pg_column_size\\": 11}, \\"g\\": {\\"raw\\": 40000000, \\"rows\\": 100000, \\"links\\": 100000, \\"stored\\": 40400000, \\"ms_count\\": 36, \\"ms_octet_length\\": 20, \\"stored_over_raw\\": 1.0100, \\"ms_pg_column_size\\": 22}}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 18 at RAISE\\n"}\nkt-sql: HTTP 400\n', '8b86bd657f9d991834c168fd2e3c12ef'),
    # REAL, window-nas-vol/run/t2-scan.out md5 e542eb8f44e913480ca35c9268a5a38f
    'n-t2-scan': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_M_SCAN {\\"sizes\\": {\\"heap\\": 106708992, \\"toast\\": 393216000, \\"total\\": 537149440, \\"indexes\\": 32636928, \\"database\\": 722988179}, \\"blocks\\": {\\"heap_hit\\": 32100, \\"toast_hit\\": 0, \\"heap_fetched\\": 55080, \\"toast_fetched\\": 0}, \\"owners\\": {\\"f\\": {\\"raw\\": 409600000, \\"rows\\": 40000, \\"links\\": 13333, \\"stored\\": 409728000, \\"ms_count\\": 28, \\"ms_octet_length\\": 29, \\"stored_over_raw\\": 1.0003, \\"ms_pg_column_size\\": 33}, \\"g\\": {\\"raw\\": 40000000, \\"rows\\": 100000, \\"links\\": 100000, \\"stored\\": 40400000, \\"ms_count\\": 50, \\"ms_octet_length\\": 60, \\"stored_over_raw\\": 1.0100, \\"ms_pg_column_size\\": 64}}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 18 at RAISE\\n"}\nkt-sql: HTTP 400\n', 'e542eb8f44e913480ca35c9268a5a38f'),
    # REAL, window-nas-vol/run/t3-scan.out md5 8723cfe0e48b1e304023845fe8866738
    'n-t3-scan': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_M_SCAN {\\"sizes\\": {\\"heap\\": 155860992, \\"toast\\": 835584000, \\"total\\": 1044914176, \\"indexes\\": 43810816, \\"database\\": 1236241555}, \\"blocks\\": {\\"heap_hit\\": 68100, \\"toast_hit\\": 0, \\"heap_fetched\\": 91080, \\"toast_fetched\\": 0}, \\"owners\\": {\\"f\\": {\\"raw\\": 870400000, \\"rows\\": 85000, \\"links\\": 28333, \\"stored\\": 870672000, \\"ms_count\\": 25, \\"ms_octet_length\\": 18, \\"stored_over_raw\\": 1.0003, \\"ms_pg_column_size\\": 20}, \\"g\\": {\\"raw\\": 40000000, \\"rows\\": 100000, \\"links\\": 100000, \\"stored\\": 40400000, \\"ms_count\\": 24, \\"ms_octet_length\\": 27, \\"stored_over_raw\\": 1.0100, \\"ms_pg_column_size\\": 27}}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 18 at RAISE\\n"}\nkt-sql: HTTP 400\n', '8723cfe0e48b1e304023845fe8866738'),
    # REAL, window-nas-vol/run/t1-off-f.out md5 ea7ac22839acfaaee574d8d9135fe996
    'n-t1-off-f': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_M_OFF {\\"ms\\": 679, \\"why\\": null, \\"rows\\": 20000, \\"deals\\": 1, \\"links\\": 6666, \\"owner\\": \\"f\\", \\"sizes\\": {\\"heap\\": 84869120, \\"toast\\": 196608000, \\"total\\": 312057856, \\"indexes\\": 28262400, \\"database\\": 495398035}, \\"stored\\": 204864000, \\"measured\\": true, \\"wal_bytes\\": 7747448, \\"blocks_after\\": {\\"heap_hit\\": 87880, \\"toast_hit\\": 97115, \\"heap_fetched\\": 88002, \\"toast_fetched\\": 120000}, \\"blocks_before\\": {\\"heap_hit\\": 0, \\"toast_hit\\": 0, \\"heap_fetched\\": 0, \\"toast_fetched\\": 0}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 34 at RAISE\\n"}\nkt-sql: HTTP 400\n', 'ea7ac22839acfaaee574d8d9135fe996'),
    # REAL, window-nas-vol/run/t2-off-f.out md5 baf4944895895502b97fd329a59c7532
    'n-t2-off-f': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_M_OFF {\\"ms\\": 2941, \\"why\\": null, \\"rows\\": 40000, \\"deals\\": 1, \\"links\\": 13333, \\"owner\\": \\"f\\", \\"sizes\\": {\\"heap\\": 106708992, \\"toast\\": 393216000, \\"total\\": 537149440, \\"indexes\\": 32636928, \\"database\\": 723029139}, \\"stored\\": 409728000, \\"measured\\": true, \\"wal_bytes\\": 207433920, \\"blocks_after\\": {\\"heap_hit\\": 168722, \\"toast_hit\\": 206999, \\"heap_fetched\\": 177335, \\"toast_fetched\\": 255000}, \\"blocks_before\\": {\\"heap_hit\\": 0, \\"toast_hit\\": 0, \\"heap_fetched\\": 0, \\"toast_fetched\\": 0}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 34 at RAISE\\n"}\nkt-sql: HTTP 400\n', 'baf4944895895502b97fd329a59c7532'),
    # REAL, window-nas-vol/run/t3-off-f.out md5 135c91a9e7e2864460426e91c3615710
    'n-t3-off-f': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_M_OFF {\\"ms\\": 9272, \\"why\\": null, \\"rows\\": 85000, \\"deals\\": 1, \\"links\\": 28333, \\"owner\\": \\"f\\", \\"sizes\\": {\\"heap\\": 155860992, \\"toast\\": 835584000, \\"total\\": 1044914176, \\"indexes\\": 43810816, \\"database\\": 1236274323}, \\"stored\\": 870672000, \\"measured\\": true, \\"wal_bytes\\": 949818328, \\"blocks_after\\": {\\"heap_hit\\": 351375, \\"toast_hit\\": 474297, \\"heap_fetched\\": 374002, \\"toast_fetched\\": 576300}, \\"blocks_before\\": {\\"heap_hit\\": 0, \\"toast_hit\\": 0, \\"heap_fetched\\": 0, \\"toast_fetched\\": 0}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 34 at RAISE\\n"}\nkt-sql: HTTP 400\n', '135c91a9e7e2864460426e91c3615710'),
    # REAL, window-nas-vol/run/t1-off-g.out md5 9d6e62ddd30a92b0c9b36fa651f3a356
    'n-t1-off-g': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_M_OFF {\\"ms\\": 3081, \\"why\\": null, \\"rows\\": 100000, \\"deals\\": 1, \\"links\\": 100000, \\"owner\\": \\"g\\", \\"sizes\\": {\\"heap\\": 84869120, \\"toast\\": 196608000, \\"total\\": 312066048, \\"indexes\\": 28262400, \\"database\\": 495305231}, \\"stored\\": 40400000, \\"measured\\": true, \\"wal_bytes\\": 18281992, \\"blocks_after\\": {\\"heap_hit\\": 411537, \\"toast_hit\\": 0, \\"heap_fetched\\": 434541, \\"toast_fetched\\": 0}, \\"blocks_before\\": {\\"heap_hit\\": 0, \\"toast_hit\\": 0, \\"heap_fetched\\": 0, \\"toast_fetched\\": 0}}\\nCONTEXT:  PL/pgSQL function inline_code_block line 34 at RAISE\\n"}\nkt-sql: HTTP 400\n', '9d6e62ddd30a92b0c9b36fa651f3a356'),
    # REAL, window-nas-vol/run/t1-purge.out md5 693caabf206f8ffd12eef1a47511a9dc
    'n-t1-purge': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_M_PURGE {\\"cap\\": 102432000, \\"why\\": null, \\"rows\\": 20000, \\"sizes\\": {\\"heap\\": 84869120, \\"toast\\": 196608000, \\"total\\": 312066048, \\"indexes\\": 28262400, \\"database\\": 495488147}, \\"stored\\": 204864000, \\"measured\\": true, \\"purge_ms\\": 825, \\"wal_bytes\\": 2625024, \\"purge_rows\\": 5000, \\"purge_bytes\\": 75792000, \\"purge_state\\": \\"more\\", \\"off_batched_ms\\": 49, \\"links_left_after_turn_off\\": 0}\\nCONTEXT:  PL/pgSQL function inline_code_block line 45 at RAISE\\n"}\nkt-sql: HTTP 400\n', '693caabf206f8ffd12eef1a47511a9dc'),
    # REAL, window-nas-vol/run/t2-purge.out md5 93a1dea973ae30d845f5b61ce558b764
    'n-t2-purge': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_M_PURGE {\\"cap\\": 204864000, \\"why\\": null, \\"rows\\": 40000, \\"sizes\\": {\\"heap\\": 106708992, \\"toast\\": 393216000, \\"total\\": 537149440, \\"indexes\\": 32636928, \\"database\\": 723045523}, \\"stored\\": 409728000, \\"measured\\": true, \\"purge_ms\\": 1258, \\"wal_bytes\\": 86529680, \\"purge_rows\\": 5000, \\"purge_bytes\\": 75792000, \\"purge_state\\": \\"more\\", \\"off_batched_ms\\": 91, \\"links_left_after_turn_off\\": 0}\\nCONTEXT:  PL/pgSQL function inline_code_block line 45 at RAISE\\n"}\nkt-sql: HTTP 400\n', '93a1dea973ae30d845f5b61ce558b764'),
    # REAL, window-nas-vol/run/t3-purge.out md5 c4e3619512f6ead0fb15b080d657bb50
    'n-t3-purge': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_M_PURGE {\\"cap\\": 435336000, \\"why\\": null, \\"rows\\": 85000, \\"sizes\\": {\\"heap\\": 155860992, \\"toast\\": 835584000, \\"total\\": 1044914176, \\"indexes\\": 43810816, \\"database\\": 1236298899}, \\"stored\\": 870672000, \\"measured\\": true, \\"purge_ms\\": 900, \\"wal_bytes\\": 86529680, \\"purge_rows\\": 5000, \\"purge_bytes\\": 75792000, \\"purge_state\\": \\"more\\", \\"off_batched_ms\\": 158, \\"links_left_after_turn_off\\": 0}\\nCONTEXT:  PL/pgSQL function inline_code_block line 45 at RAISE\\n"}\nkt-sql: HTTP 400\n', 'c4e3619512f6ead0fb15b080d657bb50'),
    # REAL, window-nas-vol/run/t1-grow-2.out md5 3a8ec29f4334fae11f67c45a6b59ec47
    'n-t1-grow-2': ('[{"line": "SET"}, {"line": "SET"}, {"line": "DO"}, {"line": "SET"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "DO"}, {"line": "VOL_GROW {\\"ms\\": 2685, \\"done\\": true, \\"rows\\": 20000, \\"added\\": 4750, \\"links\\": 6666, \\"owner\\": \\"f\\", \\"sizes\\": {\\"heap\\": 84860928, \\"toast\\": 196608000, \\"total\\": 312041472, \\"indexes\\": 28254208, \\"database\\": 495332499}, \\"stored\\": 204864000, \\"target\\": 20000, \\"keep_cap\\": 1300000000, \\"added_raw\\": 48640000, \\"wal_bytes\\": 56269992, \\"added_stored\\": 48655200, \\"fixture_bytes\\": 355459072, \\"wal_dir_bytes\\": 436207616, \\"links_expected\\": 6666}"}]\nkt-sql: HTTP 200\n', '3a8ec29f4334fae11f67c45a6b59ec47'),
    # REAL, window-nas-vol/run/t3-grow-1.out md5 47f1c6b0bb72eba49a9e3cdb479c6432
    'n-t3-grow-1': ('[{"line": "SET"}, {"line": "SET"}, {"line": "DO"}, {"line": "SET"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "DO"}, {"line": "VOL_GROW {\\"ms\\": 10389, \\"done\\": false, \\"rows\\": 55250, \\"added\\": 15250, \\"links\\": 18416, \\"owner\\": \\"f\\", \\"sizes\\": {\\"heap\\": 123363328, \\"toast\\": 543129600, \\"total\\": 709181440, \\"indexes\\": 36388864, \\"database\\": 897010835}, \\"stored\\": 565936800, \\"target\\": 85000, \\"keep_cap\\": 1300000000, \\"added_raw\\": 156160000, \\"wal_bytes\\": 200237248, \\"added_stored\\": 156208800, \\"fixture_bytes\\": 757063680, \\"wal_dir_bytes\\": 1073741824, \\"links_expected\\": 18416}"}]\nkt-sql: HTTP 200\n', '47f1c6b0bb72eba49a9e3cdb479c6432'),
    # REAL, window-nas-vol/run/t3-grow-4.out md5 7f310843cb1b563c3339a4ab8e092f3a
    'n-t3-grow-4': ('[{"line": "SET"}, {"line": "SET"}, {"line": "DO"}, {"line": "SET"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "DO"}, {"line": "VOL_GROW {\\"ms\\": 1218, \\"done\\": true, \\"rows\\": 85000, \\"added\\": 1000, \\"links\\": 28333, \\"owner\\": \\"f\\", \\"sizes\\": {\\"heap\\": 155860992, \\"toast\\": 835584000, \\"total\\": 1044914176, \\"indexes\\": 43810816, \\"database\\": 1236225171}, \\"stored\\": 870672000, \\"target\\": 85000, \\"keep_cap\\": 1300000000, \\"added_raw\\": 10240000, \\"wal_bytes\\": 11918096, \\"added_stored\\": 10243200, \\"fixture_bytes\\": 1096237056, \\"wal_dir_bytes\\": 1073741824, \\"links_expected\\": 28333}"}]\nkt-sql: HTTP 200\n', '7f310843cb1b563c3339a4ab8e092f3a'),
    # REAL, window-nas-vol/run/v05-grow-g-3.out md5 c2afdfc0002a86056375d9b4980b3dff
    'n-v05-grow-g-3': ('[{"line": "SET"}, {"line": "SET"}, {"line": "DO"}, {"line": "SET"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "CREATE FUNCTION"}, {"line": "DO"}, {"line": "VOL_GROW {\\"ms\\": 2584, \\"done\\": true, \\"rows\\": 100000, \\"added\\": 10000, \\"links\\": 100000, \\"owner\\": \\"g\\", \\"sizes\\": {\\"heap\\": 63021056, \\"toast\\": 0, \\"total\\": 86892544, \\"indexes\\": 23822336, \\"database\\": 267578515}, \\"stored\\": 40400000, \\"target\\": 100000, \\"keep_cap\\": 1300000000, \\"added_raw\\": 4000000, \\"wal_bytes\\": 18457888, \\"added_stored\\": 4040000, \\"fixture_bytes\\": 127705088, \\"wal_dir_bytes\\": 184549376, \\"links_expected\\": 100000}"}]\nkt-sql: HTTP 200\n', 'c2afdfc0002a86056375d9b4980b3dff'),
    # REAL, window-nas-vol/run/v07-state-built-t1.out md5 bcd08ae6c32a92b4959aafb43ba78f32
    'n-v07-state-built-t1': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_STATE {\\"wal\\": {\\"max_wal_size\\": \\"1024MB\\", \\"min_wal_size\\": \\"80MB\\", \\"wal_keep_size\\": \\"0MB\\", \\"shared_buffers\\": \\"163848kB\\", \\"full_page_writes\\": \\"on\\", \\"checkpoint_timeout\\": \\"300s\\", \\"server_version_num\\": \\"170006\\", \\"max_slot_wal_keep_size\\": \\"4096MB\\", \\"default_toast_compression\\": \\"pglz\\"}, \\"rows\\": {\\"f\\": 20000, \\"g\\": 100000}, \\"deals\\": {\\"f\\": 1, \\"g\\": 1}, \\"links\\": {\\"f\\": 6666, \\"g\\": 100000}, \\"sizes\\": {\\"heap\\": 84860928, \\"toast\\": 196608000, \\"total\\": 312041472, \\"indexes\\": 28254208, \\"database\\": 495332499}, \\"slots\\": [], \\"space\\": {\\"tables\\": {\\"cloud_deals\\": {\\"total\\": 253952, \\"indexes\\": 204800}, \\"cloud_messages\\": {\\"total\\": 312041472, \\"indexes\\": 28254208}, \\"cloud_off_purges\\": null, \\"cloud_message_files\\": {\\"total\\": 49152, \\"indexes\\": 40960}, \\"cloud_message_links\\": {\\"total\\": 43163648, \\"indexes\\": 19505152}}, \\"database\\": 495332499}, \\"ledger\\": {\\"20261203100000\\": true, \\"20261203110000\\": true, \\"20261207100000\\": true, \\"20261209100000\\": false, \\"20261209110000\\": false}, \\"limits\\": {\\"anon\\": [\\"statement_timeout=3s\\"], \\"service_role\\": null, \\"authenticated\\": [\\"statement_timeout=8s\\"], \\"authenticator\\": [\\"session_preload_libraries=safeupdate\\", \\"statement_timeout=8s\\", \\"lock_timeout=8s\\"]}, \\"owners\\": {\\"f\\": true, \\"g\\": true}, \\"stored\\": {\\"f\\": 204864000, \\"g\\": 40400000}, \\"wal_facts\\": {\\"role\\": \\"postgres\\", \\"slots_n\\": 0, \\"archiver\\": {\\"failing\\": false, \\"failed_count\\": 0, \\"last_failed_time\\": null, \\"last_archived_time\\": \\"2026-12-09T03:44:34.289107+00:00\\"}, \\"archive_mode\\": \\"on\\", \\"is_superuser\\": \\"off\\", \\"can_ls_waldir\\": true, \\"wal_dir_bytes\\": 436207616, \\"max_wal_size_bytes\\": 1073741824, \\"archive_command_set\\": true, \\"archive_library_set\\": false, \\"wal_keep_size_bytes\\": 0, \\"slots_inactive_holding\\": 0}, \\"owed_purges\\": null, \\"wal_refusal\\": null, \\"one_computer\\": false, \\"other_active\\": 0}\\nCONTEXT:  PL/pgSQL function inline_code_block line 47 at RAISE\\n"}\nkt-sql: HTTP 400\n', 'bcd08ae6c32a92b4959aafb43ba78f32'),
    # REAL, window-nas-vol/run/v-state-built-t3.out md5 fd9a0a27ee88a73442a84209c25b32ff
    'n-v-state-built-t3': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_STATE {\\"wal\\": {\\"max_wal_size\\": \\"1024MB\\", \\"min_wal_size\\": \\"80MB\\", \\"wal_keep_size\\": \\"0MB\\", \\"shared_buffers\\": \\"163848kB\\", \\"full_page_writes\\": \\"on\\", \\"checkpoint_timeout\\": \\"300s\\", \\"server_version_num\\": \\"170006\\", \\"max_slot_wal_keep_size\\": \\"4096MB\\", \\"default_toast_compression\\": \\"pglz\\"}, \\"rows\\": {\\"f\\": 85000, \\"g\\": 100000}, \\"deals\\": {\\"f\\": 1, \\"g\\": 1}, \\"links\\": {\\"f\\": 28333, \\"g\\": 100000}, \\"sizes\\": {\\"heap\\": 155860992, \\"toast\\": 835584000, \\"total\\": 1044914176, \\"indexes\\": 43810816, \\"database\\": 1236225171}, \\"slots\\": [], \\"space\\": {\\"tables\\": {\\"cloud_deals\\": {\\"total\\": 253952, \\"indexes\\": 204800}, \\"cloud_messages\\": {\\"total\\": 1044914176, \\"indexes\\": 43810816}, \\"cloud_off_purges\\": null, \\"cloud_message_files\\": {\\"total\\": 49152, \\"indexes\\": 40960}, \\"cloud_message_links\\": {\\"total\\": 51068928, \\"indexes\\": 22609920}}, \\"database\\": 1236225171}, \\"ledger\\": {\\"20261203100000\\": true, \\"20261203110000\\": true, \\"20261207100000\\": true, \\"20261209100000\\": false, \\"20261209110000\\": false}, \\"limits\\": {\\"anon\\": [\\"statement_timeout=3s\\"], \\"service_role\\": null, \\"authenticated\\": [\\"statement_timeout=8s\\"], \\"authenticator\\": [\\"session_preload_libraries=safeupdate\\", \\"statement_timeout=8s\\", \\"lock_timeout=8s\\"]}, \\"owners\\": {\\"f\\": true, \\"g\\": true}, \\"stored\\": {\\"f\\": 870672000, \\"g\\": 40400000}, \\"wal_facts\\": {\\"role\\": \\"postgres\\", \\"slots_n\\": 0, \\"archiver\\": {\\"failing\\": false, \\"failed_count\\": 0, \\"last_failed_time\\": null, \\"last_archived_time\\": \\"2026-12-09T03:46:18.836072+00:00\\"}, \\"archive_mode\\": \\"on\\", \\"is_superuser\\": \\"off\\", \\"can_ls_waldir\\": true, \\"wal_dir_bytes\\": 1073741824, \\"max_wal_size_bytes\\": 1073741824, \\"archive_command_set\\": true, \\"archive_library_set\\": false, \\"wal_keep_size_bytes\\": 0, \\"slots_inactive_holding\\": 0}, \\"owed_purges\\": null, \\"wal_refusal\\": null, \\"one_computer\\": false, \\"other_active\\": 0}\\nCONTEXT:  PL/pgSQL function inline_code_block line 47 at RAISE\\n"}\nkt-sql: HTTP 400\n', 'fd9a0a27ee88a73442a84209c25b32ff'),
    # REAL, window-nas-vol/run/v06-dry-teardown-g.out md5 21de88e879c64ab7beefec3a5ef55ca5
    'n-v06-dry-teardown-g': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_DRY_TEARDOWN {\\"ms\\": 2010, \\"phase\\": 1, \\"sizes\\": {\\"heap\\": 63021056, \\"toast\\": 0, \\"total\\": 86892544, \\"indexes\\": 23822336, \\"database\\": 267578515}, \\"deleted\\": 33450, \\"rows_left\\": 66550, \\"wal_bytes\\": 5904520, \\"wal_dir_bytes\\": 201326592}\\nCONTEXT:  PL/pgSQL function inline_code_block line 75 at RAISE\\n"}\nkt-sql: HTTP 400\n', '21de88e879c64ab7beefec3a5ef55ca5'),
    # REAL, window-nas-vol/run/v08-dry-shrink-th.out md5 3bc33edacea99b82f300c6891d5c0bf6
    'n-v08-dry-shrink-th': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_DRY_SHRINK {\\"ms\\": 2068, \\"done\\": false, \\"rows\\": 18775, \\"sizes\\": {\\"heap\\": 84860928, \\"toast\\": 196608000, \\"total\\": 312041472, \\"indexes\\": 28254208, \\"database\\": 495332499}, \\"target\\": 10000, \\"deleted\\": 1225, \\"wal_bytes\\": 475744, \\"above_target\\": 8775}\\nCONTEXT:  PL/pgSQL function inline_code_block line 27 at RAISE\\n"}\nkt-sql: HTTP 400\n', '3bc33edacea99b82f300c6891d5c0bf6'),
    # REAL, window-nas-vol/run/v09-dry-grow-t2.out md5 d4405da7d948c520b37b3d1115268013
    'n-v09-dry-grow-t2': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_DRY_GROW {\\"ms\\": 64, \\"done\\": false, \\"rows\\": 20005, \\"added\\": 5, \\"links\\": 6668, \\"owner\\": \\"f\\", \\"sizes\\": {\\"heap\\": 84869120, \\"toast\\": 196608000, \\"total\\": 312057856, \\"indexes\\": 28262400, \\"database\\": 495348883}, \\"stored\\": 204869140, \\"target\\": 40000, \\"keep_cap\\": 1300000000, \\"added_raw\\": 5120, \\"wal_bytes\\": 13488, \\"added_stored\\": 5140, \\"fixture_bytes\\": 355475456, \\"wal_dir_bytes\\": 436207616, \\"links_expected\\": 6668}\\nCONTEXT:  PL/pgSQL function inline_code_block line 65 at RAISE\\n"}\nkt-sql: HTTP 400\n', 'd4405da7d948c520b37b3d1115268013'),
    # REAL, window-nas-vol/run/v10-dry-teardown-fg.out md5 dfcbdd02034e4de48e0bba5f79dac0c6
    'n-v10-dry-teardown-fg': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_DRY_TEARDOWN {\\"ms\\": 2063, \\"phase\\": 1, \\"sizes\\": {\\"heap\\": 84869120, \\"toast\\": 196608000, \\"total\\": 312057856, \\"indexes\\": 28262400, \\"database\\": 495348883}, \\"deleted\\": 1345, \\"rows_left\\": 118655, \\"wal_bytes\\": 522200, \\"wal_dir_bytes\\": 436207616}\\nCONTEXT:  PL/pgSQL function inline_code_block line 75 at RAISE\\n"}\nkt-sql: HTTP 400\n', 'dfcbdd02034e4de48e0bba5f79dac0c6'),
    # REAL, window-nas-vol/run/v01b-archive-kind.out md5 7912fb57009664766486a8d2acbbef88
    'n-v01b-archive-kind': ('[{"line": "ARCHIVE_KIND noop len=9 archived_count=3 failed_count=0 last_wal=00000001000000040000009C"}]\nkt-sql: HTTP 200\n', '7912fb57009664766486a8d2acbbef88'),
    # REAL, window-nas-presit/run/p13-final-4273r.out md5 f1deedd3ea311667ae64ee97fac595db
    'n-p13-final-4273r': ('{"message": "Failed to run sql query: ERROR:  22P02: invalid input syntax for type integer: \\"POSTCHECK final-4273r FAILED: cron job cloud-blob-erase: want 23 * * * * | SELECT public.cloud_blob_erase_invoke() | postgres | active | this database, got 23 * * * * | SELECT public.cloud_blob_erase_invoke() | postgres | inactive | this database | cron job cloud-todo-purge: want 37 4 * * * | SELECT public._cloud_todo_purge() | postgres | active | this database, got 37 4 * * * | SELECT public._cloud_todo_purge() | postgres | inactive | this database | cron job mcp-message-reads-prune: want 41 3 * * * | SELECT public._mcp_prune_message_reads() | postgres | active | this database, got 41 3 * * * | SELECT public._mcp_prune_message_reads() | postgres | inactive | this database | cron job mcp-unused-client-prune: want 53 3 * * * | SELECT public._mcp_prune_unused_clients() | postgres | active | this database, got 53 3 * * * | SELECT public._mcp_prune_unused_clients() | postgres | inactive | this database || REPORT ONLY: table submission_checklist_items grants service_role: want , got DELETE,INSERT,MAINTAIN,REFERENCES,SELECT,TRIGGER,TRUNCATE,UPDATE\\"\\n"}\nkt-sql: HTTP 400\n', 'f1deedd3ea311667ae64ee97fac595db'),
    # REAL, window-nas-vol2/run/a02-census.out md5 fe2d4cf3024ad5ad428b7be77c6a65fe (round 4, sent from 66e24e730 against the built fixture)
    'n-a02-census': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_CENSUS {\\"ms\\": 345, \\"ids\\": {\\"orgs\\": [\\"e0d6fcf1-eaff-38fe-b638-aec3e34c21bd\\"], \\"users\\": [\\"634d755b-efbc-7226-40f3-386527bada04\\", \\"10571983-4827-dfe9-38cb-897cde5cb7a2\\"]}, \\"refs\\": {\\"auth.users.id\\": 2, \\"public.users.id\\": 2, \\"public.organizations.id\\": 1, \\"public.member_addons.user_id\\": 2, \\"public.cloud_deals.owner_user_id\\": 2, \\"public.cloud_messages.owner_user_id\\": 185000, \\"public.organization_members.user_id\\": 2, \\"public.member_addons.organization_id\\": 2, \\"public.cloud_autosave_settings.user_id\\": 2, \\"public.cloud_message_links.owner_user_id\\": 128333, \\"public.cloud_todo_feed_head.owner_user_id\\": 2, \\"public.organization_plans.organization_id\\": 1, \\"public.organization_members.organization_id\\": 2}, \\"slow\\": [], \\"columns\\": 427, \\"orgs_by_slug\\": 1, \\"owners_by_email\\": 2}\\nCONTEXT:  PL/pgSQL function inline_code_block line 22 at RAISE\\n"}\nkt-sql: HTTP 400\n', 'fe2d4cf3024ad5ad428b7be77c6a65fe'),
    # REAL, window-nas-vol2/run/a03-dry-grow-g.out md5 02f6bf7fc2545abad1e7ad83ed26c489 (round 4, sent from 66e24e730 against the built fixture)
    'n-a03-dry-grow-g': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_DRY_GROW {\\"ms\\": 173, \\"done\\": true, \\"rows\\": 100000, \\"added\\": 0, \\"links\\": 100000, \\"owner\\": \\"g\\", \\"sizes\\": {\\"heap\\": 157614080, \\"toast\\": 835584000, \\"total\\": 1047027712, \\"indexes\\": 44163072, \\"database\\": 1238510739}, \\"stored\\": 40400000, \\"target\\": 100000, \\"keep_cap\\": 1300000000, \\"added_raw\\": 0, \\"wal_bytes\\": 0, \\"added_stored\\": 0, \\"fixture_bytes\\": 1098350592, \\"wal_dir_bytes\\": 1056964608, \\"links_expected\\": 100000}\\nCONTEXT:  PL/pgSQL function inline_code_block line 65 at RAISE\\n"}\nkt-sql: HTTP 400\n', '02f6bf7fc2545abad1e7ad83ed26c489'),
    # REAL, window-nas-vol2/run/a06-dry-grow-f-t3.out md5 34ceb53a920ebae0987c1bac579836a2 (round 4, sent from 66e24e730 against the built fixture)
    'n-a06-dry-grow-f-t3': ('{"message": "Failed to run sql query: ERROR:  P0001: VOL_DRY_GROW {\\"ms\\": 350, \\"done\\": true, \\"rows\\": 85000, \\"added\\": 0, \\"links\\": 28333, \\"owner\\": \\"f\\", \\"sizes\\": {\\"heap\\": 157614080, \\"toast\\": 835584000, \\"total\\": 1047027712, \\"indexes\\": 44163072, \\"database\\": 1238510739}, \\"stored\\": 870672000, \\"target\\": 85000, \\"keep_cap\\": 1300000000, \\"added_raw\\": 0, \\"wal_bytes\\": 0, \\"added_stored\\": 0, \\"fixture_bytes\\": 1098350592, \\"wal_dir_bytes\\": 1056964608, \\"links_expected\\": 28333}\\nCONTEXT:  PL/pgSQL function inline_code_block line 65 at RAISE\\n"}\nkt-sql: HTTP 400\n', '34ceb53a920ebae0987c1bac579836a2'),
}


def real(k):
    return REAL[k][0]


# ================================================================================================ readers
def transport(raw):
    """-> ('ok', rows) | ('error', (sqlstate, message text)) | ('lost', why). The sender's answer: a first line (a JSON
    array of {"line": ...} rows on success, {"message": ...} on an error), then 'kt-sql: HTTP <code>'."""
    st = [l for l in raw.splitlines() if l.startswith('kt-sql: HTTP')]
    if not st:
        return 'lost', 'no kt-sql status line (a lost answer: read the state first, never assume it did not run)'
    first = raw[:raw.index('\nkt-sql:')] if '\nkt-sql:' in raw else ''
    if st[-1].strip() == 'kt-sql: HTTP 200':
        try:
            rows = json.loads(first)
        except ValueError:
            return 'lost', 'HTTP 200 without one JSON array of rows'
        if not isinstance(rows, list) or not all(isinstance(r, dict) and set(r) == {'line'} and isinstance(r['line'], str) for r in rows):
            return 'lost', 'HTTP 200 without {"line"} rows'
        return 'ok', [r['line'] for r in rows]
    if st[-1].strip() == 'kt-sql: HTTP 400':
        try:
            msg = json.loads(first)['message']
        except (ValueError, KeyError, TypeError):
            return 'lost', 'HTTP 400 without a JSON error envelope'
        m = re.match(r'Failed to run sql query: ERROR:  ([0-9A-Z]{5}): (.*?)(?:\nCONTEXT:|\n|$)', msg, re.S)
        if not m:
            return 'lost', 'unrecognised error envelope: ' + msg[:120]
        return 'error', (m.group(1), m.group(2))
    return 'lost', 'status ' + st[-1]


def fp_parse(raw):
    kind, rows = transport(raw)
    if kind != 'ok' or len(rows) != 1:
        return None
    toks = rows[0].split()
    d = dict(x.split('=', 1) for x in toks if '=' in x)
    return d if sorted(d) == sorted(FP_KEYS) and len(toks) == len(FP_KEYS) else None


def cols_parse(raw):
    kind, rows = transport(raw)
    if kind != 'ok' or rows[:-1] != ['SET'] * (len(rows) - 1) or not rows or not rows[-1].startswith('colnp_md5='):
        return None
    line = rows[-1]
    d = {}
    for key in ('colnp_md5', 'colnp_n', 'losing_cloud_deal_checklist_items', 'losing_submission_checklist_items'):
        m = re.search(r'(?:^| )' + key + r'=(\S+)', line)
        if not m:
            return None
        d[key] = m.group(1)
    return d


def split_items(must):
    """MUST HOLD items of a post-check failure; cron items carry ' | ' inside, so split only before '<id>: want '"""
    return re.split(r' \| (?=[^|]+?: want )', must)


def final_check(raw, name):
    kind, x = transport(raw)
    if kind == 'ok':
        if len(x) == 1 and x[0].partition('|')[0] == 'ok':
            return False, (f'RECORD AND ASK {name}: PASSED, every assertion held. On the dry-run database the four cron jobs are inactive by design, '
                           'so a PASS is not expected: record the answer and ask the lane before going on')
        return False, f'STOP {name}: HTTP 200 without one "ok" row: {x[:2]}'
    if kind == 'lost':
        return False, f'STOP {name}: {x}'
    st, text = x
    m = re.match(r'invalid input syntax for type integer: "POSTCHECK ' + re.escape(name) + r' FAILED: (.*) \|\| REPORT ONLY: (.*)"\s*$', text, re.S)
    if st != '22P02' or not m:
        return False, f'STOP {name}: not a POSTCHECK {name} FAILED answer: {st} {text[:160]}'
    items, rep = split_items(m.group(1)), m.group(2)
    extra, missing = sorted(set(items) - set(EXPECTED_MUST)), sorted(set(EXPECTED_MUST) - set(items))
    if extra or missing or len(items) != len(EXPECTED_MUST):
        return False, f'STOP {name}: MUST HOLD differs from the expected list: extra {[i[:90] for i in extra]} missing {[i[:40] for i in missing]}'
    if rep != EXPECTED_REPORT:
        return False, f'STOP {name}: REPORT ONLY differs: {rep[:160]}'
    return True, f'AS EXPECTED {name}: exactly the four inactive cron jobs and the one report-only grant line'


def tags_check(raw, ref_key):
    kind, x = transport(raw)
    want = transport(real(ref_key))[1]
    if kind != 'ok':
        return False, f'STOP: not a committed answer ({kind}: {str(x)[:160]})'
    return (x == want), ('PASS: HTTP 200, the same %d tags as the saved answer %s' % (len(x), ref_key) if x == want
                         else f'STOP: tags differ from {ref_key}: got {len(x)} tags ending {x[-3:]}, want {len(want)} ending {want[-3:]}')


TAGS_1207 = ['SET', 'DO', 'CREATE FUNCTION', 'REVOKE', 'DO', 'INSERT 0 1']   # derived from the apply file's statements (FIRST READ)


def state_of(raw, marker='PRESIT_STATE'):
    kind, x = transport(raw)
    if kind != 'error' or x[0] != 'P0001' or not x[1].startswith(marker + ' {'):
        return None
    try:
        return json.loads(x[1][len(marker) + 1:])
    except ValueError:
        return None


# The state a presit-read answer must show after each committing send, and before it. (119, M1, M2, 1207, 1209a, 1209b, ledger_n,
# ledger_max). TRACED: 227 + 20261123180000 (K5 s2v-fp), 230 + 20261203110000 (K5 s4c-fp), 228 + 20261123180000 at the start (K5
# c8-fp), 231 + 20261207100000 (P11's rule). DERIVED (+1 row per applied version; the max is the largest applied version):
# 228 + 20261203100000 after M1, 229 + 20261203110000 after M2.
S_START = (True, False, False, False, False, False, 228, '20261123180000')
S_P3 = (False, False, False, False, False, False, 227, '20261123180000')
S_P5 = (False, True, False, False, False, False, 228, '20261203100000')
S_P6 = (False, True, True, False, False, False, 229, '20261203110000')
S_P7 = (True, True, True, False, False, False, 230, '20261203110000')
S_P10 = (True, True, True, True, False, False, 231, '20261207100000')
LOST_VERSIONS = ['20261119100000', '20261203100000', '20261203110000', '20261207100000', '20261209100000', '20261209110000']
LOST = {   # step: (state before it, state after it, where to go on, what to do when it did not commit)
    'P3': (S_START, S_P3, 'P3v, then P4', 'nothing committed (one transaction): STOP; the lane decides (K5 skipped path is not taken automatically)'),
    'P5': (S_P3, S_P5, 'P6', 'M1 did not commit: re-apply 20261119100000 (apply-20261119100000.sql, 193e4071), fp-pre, fpcmp P1 x rehearsal PASS, then STOP'),
    'P6': (S_P5, S_P6, 'P7', 'M2 did not commit, M1 did: M1 rollback (fddf64c3), apply 20261119100000 (193e4071), fp compare (rehearsal), then STOP'),
    'P7': (S_P6, S_P7, 'P8', '119 did not re-apply, M1 + M2 did: M2 rollback (bd78d571), M1 rollback (fddf64c3), apply 20261119100000 (193e4071), fp compare, then STOP'),
    'P10': (S_P7, S_P10, 'P11', '20261207100000 did not commit (the layout before it is valid): STOP; the lane decides; re-send only on its word, after this read'),
}


def lost_state(s):
    return tuple([s.get('ledger', {}).get(v) for v in LOST_VERSIONS] + [s.get('ledger_n'), s.get('ledger_max')])


def presit_lost(step, raw):
    """the presit-read answer that follows a committing send whose answer never arrived (SR review S4): which state means it
    committed (exit 0, go on), which means it did not (exit 1, with what to do), which means stop and ask (exit 1).
    Unproven until the first send: the payload (the envelope is real, r0-envelope); the states are TRACED or DERIVED as above."""
    send = step[len('lost-'):]
    if send not in LOST:
        return False, f'unknown step {step}'
    s = state_of(raw)
    if s is None:
        return False, f'ASK {step}: not a PRESIT_STATE answer: read the state again with a new label (never re-send the committing file)'
    if s.get('other_active', 1) != 0:
        return False, (f'ASK {step}: {s.get("other_active")} other session(s) active: the lost send may still be running. '
                       'Read again once after 30 s with a new label; still active: STOP and ask')
    before, after, go, undo = LOST[send]
    st = lost_state(s)
    if st == after:
        return True, f'COMMITTED {step}: the state is the one after {send}; go on at {go}'
    if st == before:
        return False, f'NOT COMMITTED {step}: the state is the one before {send}: {undo}'
    return False, f'ASK {step}: the state is neither before nor after {send}: {st}; do not send anything; report'


def presit(step, raw):
    if step.startswith('lost-'):
        return presit_lost(step, raw)
    spec = {s[0]: s for s in PRESIT}.get(step)
    if not spec:
        return False, f'unknown step {step}'
    chk = spec[4]
    if chk == 'fp-start':
        ok = raw == real('c8-fp')
        return ok, ('PASS P1: byte-equal to the start reference (fingerprint 3469ea24...)' if ok else 'STOP P1: not byte-equal to the start reference')
    if chk in ('cols-start', 'cols-baseline'):
        d = cols_parse(raw)
        if d is None:
            return False, f'STOP {step}: not an fp-cols answer'
        if d['losing_cloud_deal_checklist_items'] != '0' or d['losing_submission_checklist_items'] != '0':
            return False, f'STOP {step}: rows would lose a value at the 20261119100000 rollback: {d}'
        if chk == 'cols-start':
            ref = cols_parse(real('c9-cols'))
            ok = d['colnp_md5'] == ref['colnp_md5'] and d['colnp_n'] == ref['colnp_n']
            return ok, (f'PASS P2: position-free columns equal to the start reference ({ref["colnp_md5"][:8]}..., {ref["colnp_n"]})' if ok
                        else f'STOP P2: position-free columns differ from the start reference: {d}')
        return True, f'RECORD P15 (baseline): colnp_md5={d["colnp_md5"]} colnp_n={d["colnp_n"]}'
    if chk.startswith('tags:'):
        if chk == 'tags:1207':
            kind, x = transport(raw)
            if kind == 'ok':
                return True, ('PASS P10: HTTP 200, the six tags derived from the apply file (FIRST READ; P11 proves the commit)' if x == TAGS_1207
                              else f'RECORD P10: HTTP 200 (committed) with tags other than the derived six: {x}; classify offline, go on to P11 (never re-send)')
            return False, f'STOP P10: {kind} {str(x)[:160]}'
        ok, line = tags_check(raw, chk[5:])
        return ok, f'{line.split(":")[0]} {step}:{line.split(":", 1)[1]}'
    if chk.startswith('state:'):
        s = state_of(raw)
        if s is None:
            return False, f'STOP {step}: not a PRESIT_STATE answer'
        want = ({'20261119100000': False, '20261203100000': False, '20261203110000': False, '20261207100000': False,
                 '20261209100000': False, '20261209110000': False} if chk == 'state:p4' else
                {'20261119100000': True, '20261203100000': True, '20261203110000': True, '20261207100000': True,
                 '20261209100000': False, '20261209110000': False})
        bad = [k for k, v in want.items() if s.get('ledger', {}).get(k) is not v]
        n, mx = (227, '20261123180000') if chk == 'state:p4' else (231, '20261207100000')
        if s.get('ledger_n') != n or s.get('ledger_max') != mx:
            bad.append(f'ledger_n {s.get("ledger_n")} max {s.get("ledger_max")} (want {n}, {mx})')
        if chk == 'state:p11':
            if s.get('apply_op') != '578937ce684aca20cc9c7d6d6c4bd71c':
                bad.append('apply_op ' + str(s.get('apply_op')))
            if s.get('tables', {}).get('cloud_messages') is not True or s.get('message_files') != 0:
                bad.append('message tables ' + json.dumps(s.get('tables')) + ' files ' + str(s.get('message_files')))
        if s.get('other_active', 1) != 0:
            bad.append(f'other_active {s.get("other_active")}')
        return (not bad), (f'PASS {step}: state as expected' if not bad else f'STOP {step}: {bad}')
    if chk.startswith('final:'):
        ok, line = final_check(raw, chk[6:])
        return ok, f'{step} {line}'
    if chk == 'fp-as-s4c':
        d, ref = fp_parse(raw), fp_parse(real('s4c-fp'))
        if d is None:
            return False, 'STOP P9: not an fp-pre answer'
        diff = [k for k in FP_KEYS if d[k] != ref[k]]
        ok = set(diff) <= {'col_md5'}
        return ok, (f'PASS P9: every component but col_md5 equal to K5 sitting 1 step 4c (col_md5 {"differs, as traced" if diff else "equal"})'
                    if ok else f'STOP P9: components differ from K5 step 4c: {diff}')
    if chk == 'fp-as-s2v':
        d, ref = fp_parse(raw), fp_parse(real('s2v-fp'))
        if d is None:
            return False, 'STOP P3v: not an fp-pre answer'
        diff = [k for k in FP_KEYS if d[k] != ref[k]]
        ok = set(diff) <= {'col_md5'}
        return ok, (f'PASS P3v: every component but col_md5 equal to K5 sitting 1 step 2v, the same point (after the rollback, before M1) '
                    f'(col_md5 {"differs: the start of this run differs from K5 sitting 1 in col_md5 too; record it" if diff else "equal"})'
                    if ok else f'STOP P3v: the database after the 20261119100000 rollback differs from K5 step 2v: {diff}')
    if chk == 'fp-baseline':
        d, ref = fp_parse(raw), fp_parse(real('s4c-fp'))
        if d is None:
            return False, 'STOP P14: not an fp-pre answer'
        same = ['tbl_md5', 'tbl_n', 'con_md5', 'trg_md5', 'pol_md5', 'idx_md5', 'view_md5', 'fn_n']
        bad = [k for k in same if d[k] != ref[k]]
        if d['ledger_n'] != '231' or d['ledger_max'] != '20261207100000':
            bad.append(f'ledger {d["ledger_n"]} {d["ledger_max"]}')
        if d['fn_md5'] == ref['fn_md5']:
            bad.append('fn_md5 equal to before 20261207100000 (its body change is missing)')
        return (not bad), (f'BASELINE P14: as predicted; record md5 {md5(raw)} (fn_md5, col_md5, ledger_md5 are first reads)' if not bad
                           else f'STOP P14: {bad}')
    if chk == 'pc-ok':
        kind, x = transport(raw)
        ok = kind == 'ok' and x == ['ok|']
        return ok, ('PASS P12: postcheck-20261207100000 ok' if ok else f'STOP P12: {kind} {str(x)[:200]}')
    return False, 'unknown check'


def fpcmp(ref_raw, end_raw, path):
    a, b = fp_parse(ref_raw), fp_parse(end_raw)
    if a is None or b is None:
        return False, 'STOP: not two fp-pre answers'
    diff = [k for k in FP_KEYS if a[k] != b[k]]
    if path == 'skipped':
        return (ref_raw == end_raw), ('PASS: byte-equal' if ref_raw == end_raw else f'STOP: not byte-equal: {diff}')
    ok = set(diff) <= {'col_md5'}
    return ok, ('PASS: every component but col_md5 equal' if ok else f'STOP: components other than col_md5 differ: {diff}')


def colscmp(ref_raw, end_raw):
    a, b = cols_parse(ref_raw), cols_parse(end_raw)
    if a is None or b is None:
        return False, 'STOP: not two fp-cols answers'
    ok = (a['colnp_md5'], a['colnp_n']) == (b['colnp_md5'], b['colnp_n'])
    return ok, ('PASS: the columns are equal without positions' if ok else f'STOP: {a["colnp_md5"]} -> {b["colnp_md5"]}')


def report(raw, name):
    """volume answers -> (verdict, line, payload). verdict: OK | OVER | NOT_MEASURED | REFUSED | LOST | NOT_OK"""
    if name not in VOL_FILES and name != 'presit-read':
        return 'NOT_OK', f'unknown file {name}', None
    kind, x = transport(raw)
    mk = MARKER[name]
    if kind == 'lost':
        return 'LOST', f'LOST {name}: {x}', None
    if KIND[name] == 'commits':
        if kind == 'error':
            st, text = x
            verdict = 'REFUSED' if text.startswith('VOL_REFUSED') else 'NOT_OK'
            return verdict, f'{verdict} {name}: nothing committed: {st} {text[:200]}', None
        if not x or not x[-1].startswith(mk + ' {'):
            return 'NOT_OK', f'NOT_OK {name}: committed (HTTP 200) but the last row is not {mk}: {x[-1:]}', None
        try:
            p = json.loads(x[-1][len(mk) + 1:])
        except ValueError:
            return 'NOT_OK', f'NOT_OK {name}: committed, the {mk} row is not complete JSON', None
        if name == 'vol-setup' and p != {'owners': 2, 'enabled': 2, 'deals': 2, 'rows': 0}:
            return 'NOT_OK', f'NOT_OK {name}: committed, but not as planned (owners 2, enabled 2, deals 2, rows 0): {p}', p
        ms = p.get('ms')
        if isinstance(ms, int) and ms > TIME_BOX_MS:
            return 'OVER', f'OVER {name}: committed in {ms} ms, above the {TIME_BOX_MS} ms time budget: stop the run', p
        done = p.get('done', p.get('phase') == 2 or None)
        return 'OK', f'OK {name}: committed; {json.dumps({k: p[k] for k in p if k not in ("sizes",)})[:240]}' + ('' if done in (True, None) else ' (not done: send again)'), p
    # rolled back
    if kind == 'ok':
        return 'NOT_OK', f'NOT_OK {name}: HTTP 200 — a rolled-back file answered success: it COMMITTED; stop and report', None
    st, text = x
    if st == '57014':
        return 'OVER', f'OVER {name}: cancelled at the {STAGE_TIMEOUT_MS} ms statement bound (over every budget)', None
    if st != 'P0001' or not text.startswith(mk + ' {'):
        verdict = 'REFUSED' if text.startswith('VOL_REFUSED') else 'NOT_OK'
        return verdict, f'{verdict} {name}: {st} {text[:200]}', None
    try:
        p = json.loads(text[len(mk) + 1:])
    except ValueError:
        return 'NOT_OK', f'NOT_OK {name}: the {mk} answer is not complete JSON', None
    if name in DRY_OF:
        ok, why = dry_check(name, p)
        if not ok:
            return 'NOT_OK', f'NOT_OK {name}: the dry run answered, but not as the real file would need: {why}', p
        return 'OK', f'OK {name}: dry run ok, rolled back ({why}); it does not prove the commit or the real duration', p
    if name.startswith('vol-m-off') or name in ('vol-m-purge', 'vol-m-purge-g'):
        if p.get('measured') is not True:
            return 'NOT_MEASURED', f'NOT_MEASURED {name}: {p.get("why")} (the timed call did not do its work: no timing counts)', p
    if name == 'vol-state':
        ok, line = state_check(p, 'built')
        if not ok:
            return 'REFUSED', f'REFUSED {name}: {line}', p
        return 'OK', f'OK {name}: {line}', p
    return 'OK', f'OK {name}: {json.dumps({k: p[k] for k in p if k not in ("sizes", "blocks_before", "blocks_after", "blocks", "space", "wal_facts", "ids")})[:300]}', p


# ================================================================================================ log files (V1), state, census, space
# SHAPES NOW REAL (round 4): the vol-state fields (pg_stat_archiver, pg_ls_waldir, slots, sizes, role) are in the answers of the first real sends
# (REAL 'v01-state', 'n-v07-state-built-t1', 'n-v-state-built-t3'). Still ASSUMED: the real answers of teardown phase 1 and 2 (only dry runs exist) and of vol-m-purge-g (unsent).
# Older note: no saved answer of the new vol-state fields existed (pg_stat_archiver,
# pg_ls_waldir, pg_replication_slots have never been read on the dry-run database). The envelope is real (r0-envelope).
def parse_ts(x):
    """a jsonb timestamptz text -> datetime (fractional digits padded to six: PostgreSQL strips trailing zeros)"""
    import datetime
    m = re.match(r'^(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d:\d\d)(?:\.(\d{1,6}))?(Z|[+-]\d\d(?::?\d\d)?)?$', x or '')
    if not m:
        return None
    off = m.group(4) or '+00:00'
    off = '+00:00' if off == 'Z' else (off if ':' in off else (off + ':00' if len(off) == 3 else off[:3] + ':' + off[3:]))
    return datetime.datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}.{(m.group(3) or '').ljust(6, '0')}{off}")


def archiver_failing(a):
    """True / False / None (unknown). The most recent attempt failed: a failure that is newer than the last success (or no success)."""
    if not isinstance(a, dict) or not isinstance(a.get('failed_count'), int):
        return None
    if a['failed_count'] <= 0 or a.get('last_failed_time') is None:
        return False
    lf = parse_ts(a['last_failed_time'])
    if lf is None:
        return None
    if a.get('last_archived_time') is None:
        return True
    la = parse_ts(a['last_archived_time'])
    return None if la is None else lf >= la


def wal_refusal(f):
    """the reasons a grow or a measurement must refuse (empty = none), from the facts vol-state reads; every unknown refuses"""
    if not isinstance(f, dict):
        return ['log-file facts missing']
    r = []
    am = f.get('archive_mode')
    if am not in ('off', 'on', 'always'):
        r.append('archive_mode unknown')
    elif am != 'off':
        if f.get('archive_command_set') is None or f.get('archive_library_set') is None:
            r.append('archive command / library setting unknown (not readable by this role)')
        elif not f.get('archive_command_set') and not f.get('archive_library_set'):
            r.append('archiving is on with no archive command or library (every log file is kept)')
        elif not isinstance(f.get('archiver'), dict):
            r.append('archiver state unknown')
        elif archiver_failing(f['archiver']) is not False:
            r.append('archiving is on and failing')
    ih = f.get('slots_inactive_holding')
    if not isinstance(ih, int):
        r.append('replication slots unknown')
    elif ih > 0:
        r.append('an inactive replication slot holds back log files')
    wd = f.get('wal_dir_bytes')
    if not isinstance(wd, (int, float)):
        r.append('log directory size unknown (not readable by this role)')
    elif wd > WAL_CAP:
        r.append(f'log directory {wd} bytes is above the cap {WAL_CAP}')
    return r


def wal_settings_stop(f):
    """the owner's sentence: 'I check the log settings first and stop if they would keep more' (than the cap)"""
    mw, wk = f.get('max_wal_size_bytes'), f.get('wal_keep_size_bytes')
    if not isinstance(mw, int) or not isinstance(wk, int):
        return 'log settings unknown (max_wal_size, wal_keep_size)'
    if mw + wk > WAL_CAP:
        return f'log settings would keep more than the cap: max_wal_size {mw} + wal_keep_size {wk} > {WAL_CAP}'
    return None


def state_check(p, mode):
    """one vol-state payload -> (ok, line). mode: start (before setup) | built (any) | empty (after teardown)"""
    bad = []
    f = p.get('wal_facts')
    why = wal_refusal(f)
    if why:
        bad.append('a grow would refuse: ' + '; '.join(why))
    if isinstance(f, dict):
        st = wal_settings_stop(f)
        if st:
            bad.append(st)
        if (p.get('wal_refusal') is None) != (not why):
            bad.append('the kit and this reader disagree about the refusal (kit: %r; reader: %r)' % (p.get('wal_refusal'), why))
    if p.get('other_active', 1) != 0:
        bad.append(f'other_active {p.get("other_active")}')
    if mode in ('start', 'empty'):
        for key in ('rows', 'links', 'deals'):
            if p.get(key) != {'f': 0, 'g': 0}:
                bad.append(f'{key} {p.get(key)} (want 0 and 0)')
        if p.get('owners') != {'f': False, 'g': False}:
            bad.append(f'owners {p.get("owners")} (want both false)')
    if mode == 'start':
        want = {'20261203100000': True, '20261203110000': True, '20261207100000': True, '20261209100000': False, '20261209110000': False}
        if p.get('ledger') != want:
            bad.append(f'ledger {p.get("ledger")} (want {want})')
    if not bad:
        return True, f'OK state ({mode}): log files fine (directory {f.get("wal_dir_bytes")} of cap {WAL_CAP}), archive_mode {f.get("archive_mode")}'
    return False, f'STOP state ({mode}): ' + ' | '.join(bad)


def census_check(before_raw, after_raw):
    """the proof of empty (S3). Needs the BEFORE census (it found the fixture: the fixed ids work) and the AFTER (it found nothing)."""
    pb, pa = [], []
    for raw, out in ((before_raw, pb), (after_raw, pa)):
        v, line, p = report(raw, 'vol-census')
        if v != 'OK':
            return False, f'STOP census: {line}'
        out.append(p)
    b, a = pb[0], pa[0]
    bad = []
    if b.get('refs', {}).get('auth.users.id') != 2 or b.get('refs', {}).get('public.organizations.id') != 1:
        bad.append(f'the before census did not find the fixture (refs {b.get("refs")}): a zero after it proves nothing')
    if not isinstance(b.get('columns'), int) or b['columns'] <= 0 or a.get('columns') != b.get('columns'):
        bad.append(f'columns scanned {b.get("columns")} before, {a.get("columns")} after (want the same, above zero)')
    if a.get('refs') != {} or a.get('owners_by_email') != 0 or a.get('orgs_by_slug') != 0:
        bad.append(f'the fixture is still referenced: {a.get("refs")} owners {a.get("owners_by_email")} orgs {a.get("orgs_by_slug")}')
    if b.get('ids') != a.get('ids'):
        bad.append('the census looked for different ids before and after')
    if bad:
        return False, 'STOP census: ' + ' | '.join(bad)
    return True, (f'PROVEN EMPTY: {a["columns"]} uuid columns scanned in {a["ms"]} ms after teardown, none references the fixture '
                  f'(before: {b["ms"]} ms, {sum(b["refs"].values())} references in {len(b["refs"])} columns)')


def space_report(before_raw, peak_raw, after_raw):
    """V2: database and table sizes before the build, at peak and after teardown, and the after-minus-before difference"""
    ps = []
    for name, raw in (('before', before_raw), ('peak', peak_raw), ('after', after_raw)):
        v, line, p = report(raw, 'vol-state')
        if p is None or not isinstance(p.get('space'), dict):
            return False, [f'STOP: {name} is not a vol-state answer with sizes: {line}']
        ps.append(p)
    sp = [p['space'] for p in ps]
    lines = ['bytes          before    peak    after   after-before']

    def row(label, g):
        b, k, a = g(sp[0]), g(sp[1]), g(sp[2])
        lines.append(f'{label} {b} {k} {a} {a - b if None not in (a, b) else None}')
    row('database', lambda x: x['database'])
    for t in sorted(set().union(*[x['tables'] for x in sp])):
        row(f'{t} total', lambda x, t=t: (x['tables'].get(t) or {}).get('total'))
        row(f'{t} indexes', lambda x, t=t: (x['tables'].get(t) or {}).get('indexes'))
    ok = ps[0].get('rows') == {'f': 0, 'g': 0} and ps[2].get('rows') == {'f': 0, 'g': 0} and ps[2].get('owners') == {'f': False, 'g': False}
    if not ok:
        lines.append('NOT A CLEAN COMPARISON: before and after must both show owners false and rows 0')
    ab = [(p.get('archiver_counts') or {}).get('archived_count') for p in (ps[0], ps[2])]
    if all(isinstance(x, int) for x in ab):
        lines.append(f'archived log files between before and after: {ab[1] - ab[0]} (archived_count {ab[0]} -> {ab[1]}) x 16 MB = {(ab[1] - ab[0]) * 16} MB that passed through the archiver')
    else:
        lines.append(f'archived_count: not in these state answers ({ab[0]!r} before, {ab[1]!r} after); only a vol-state at or after the round 4 text reads it')
    lines.append('the archive command is a no-op (the lane\'s read, window-nas-vol/run/v01b-archive-kind.out, 2026-12-09 03:01 UTC: ARCHIVE_KIND noop len=9 archived_count=3): '
                 'archived log files are not kept anywhere, so count x 16 MB is log that went through the archiver, not disk the NAS keeps. The state answers cannot show the '
                 'command\'s kind (they carry only set / empty), so this line is the lane\'s read, not a fact read from them')
    d = sp[2]['database'] - sp[0]['database']
    lines.append(f'the database kept {d} bytes after teardown ({"more" if d > 0 else "less or equal"} than before); at peak it held {sp[1]["database"] - sp[0]["database"]} bytes more than before')
    return ok, lines


def dry_check(name, p):
    """a dry-run twin's payload -> (ok, why). Shapes REAL for grow (with rows present), shrink, teardown phase 1 and the refusal of setup (REAL 'n-v06'..'n-v10'); a teardown PHASE 2 payload is real only as a dry run."""
    real = DRY_OF[name]
    if real.startswith('vol-grow-'):
        every = EVERY_G if real == 'vol-grow-g' else EVERY_F
        rows = p.get('rows')
        at_target = p.get('done') is True and p.get('added') == 0 and isinstance(rows, int) and isinstance(p.get('target'), int) and rows >= p['target']
        ok = ((p.get('added') == DRY_ROWS or at_target) and isinstance(rows, int) and p.get('links_expected') == rows // every and p.get('links') == p.get('links_expected'))
        return ok, (f'at its target ({rows} rows): nothing to add, ' if at_target else f'added {p.get("added")} rows, ') + f'links {p.get("links")} of {p.get("links_expected")} expected'
    if real == 'vol-setup':
        ok = (p.get('owners'), p.get('enabled'), p.get('deals'), p.get('rows')) == (2, 2, 2, 0)
        return ok, f'owners {p.get("owners")} enabled {p.get("enabled")} deals {p.get("deals")} rows {p.get("rows")}'
    if real == 'vol-teardown':
        if p.get('phase') == 2:
            ok = (p.get('remaining'), p.get('owners_removed'), p.get('organizations_removed'), p.get('deals_removed')) == (0, 2, 1, 2)
            return ok, f'phase 2: owners {p.get("owners_removed")} organizations {p.get("organizations_removed")} deals {p.get("deals_removed")}'
        return p.get('phase') == 1 and isinstance(p.get('rows_left'), int), f'phase {p.get("phase")}: rows left {p.get("rows_left")}'
    ok = 'done' in p and isinstance(p.get('above_target'), int)
    return ok, f'done {p.get("done")} above target {p.get("above_target")}'


def tier_of(rows):
    for t, n in TIERS.items():
        if n == rows:
            return t
    return None


LADDER = ['tq', 'th', 't1', 't2', 't3']   # ascending
ROW_REMEASURE_LIMIT_MS = 4500   # SR delta 4: if G's re-measured in-call turn-off exceeds about this, the row threshold is lowered proportionally in PR-1
LINKS_IN_CALL_LIMIT_MS = 1500   # SR delta 4: a batched turn-off at or under half the budget keeps the links in the call (rule a); more defers them (rule b)
FULL_PAGE_RATIO = 0.2           # ESTIMATE, a rule of thumb: log written / stored bytes under this means few full-page images (measured right after the build)


def ladder(answers, limit_ms=L_MS):
    """answers: {(tier, stage): raw}; stage in scan, off-f, off-g, purge, grow-<n> (committed grow/shrink answers, counted)
    -> (lines, threshold or None, rc). The THRESHOLD line (rc 0) only when the ladder is finished and nothing is open:
    every measured tier complete and of its own row count, monotone, owner G measured within budget, and the tier above the
    largest passing one measured and over budget (or the largest passing one is t3). Otherwise PROVISIONAL, rc 1."""
    b = budget_ms(limit_ms)
    lines = [f'budget on the dry-run database: {b} ms (L {limit_ms} ms / 2 x 0.75); every timing is warm-cache (cold UNMEASURED)',
             f'the {b} ms bar is a TIMING COMPARISON measured under each file\'s own {STAGE_TIMEOUT_MS // 1000}-second statement limit, NOT under the '
             f'authenticated role\'s {limit_ms // 1000}-second limit: SET LOCAL ROLE does not apply a role\'s own settings, so a call over {limit_ms} ms '
             'that finishes under 25 s is not a call the API would have let finish',
             f'links are in the number: owner F has a link on every {EVERY_F}rd row, owner G one per row; the turn-off deletes the owner\'s deals and the links go with them', '',
             'tier | F rows | F links | F stored bytes | off ms | off WAL MB | purge ms (rows, bytes per call) | purge WAL MB | scan ms pcs / octet | heap / toast / indexes / total bytes | commits | verdict']
    res, problems, gms, commits, unbuildable = {}, [], None, {}, set()
    gfirst, gre, gpurge = [], [], []   # owner G: the first in-call measure, re-measures, the batched measure
    for (t, stage), raw in sorted(answers.items()):
        if stage.startswith('grow-'):
            v, line, _p = report(raw, 'vol-grow-f-' + t if t in UP else 'vol-shrink-f-' + t)
            if v == 'OK':
                commits[t] = commits.get(t, 0) + 1
                # a grow that stopped because the fixture tables reached the cap: the tier cannot be built under the owner's figure
                if t in UP and _p.get('done') is False and isinstance(_p.get('fixture_bytes'), int) and _p['fixture_bytes'] > _p.get('keep_cap', KEEP_BYTES):
                    unbuildable.add(t)
            elif v == 'REFUSED' and t in UP and f'above the cap {KEEP_BYTES}' in line:
                unbuildable.add(t)   # refused by the 1.3 GB cap (the pre-send check): the tier cannot be built
            else:
                problems.append(f'{t} {stage}: {line}')
            continue
        name = {'scan': 'vol-m-scan', 'off-f': 'vol-m-off-f', 'off-g': 'vol-m-off-g', 'purge': 'vol-m-purge', 'purge-g': 'vol-m-purge-g'}.get(stage)
        if name is None and re.match(r'^off-g-re[0-9]*$', stage):
            name = 'vol-m-off-g'   # a second G measure, labelled as a re-measure
        if name is None:
            problems.append(f'{t} {stage}: unknown stage')
            continue
        v, line, p = report(raw, name)
        r = res.setdefault(t, {})
        if stage == 'purge-g':
            if v == 'OK' and (p.get('rows'), p.get('links')) != (G_ROWS, links_of('g', G_ROWS)):
                problems.append(f'{t} purge-g: G has {p.get("rows")} rows and {p.get("links")} links (want {G_ROWS} and {links_of("g", G_ROWS)}): not used')
            elif v == 'OK':
                gpurge.append((t, p))
            elif v == 'OVER':
                problems.append(f'{t} purge-g: cancelled at the {STAGE_TIMEOUT_MS} ms statement bound (over every budget): the links cannot stay in the call')
            else:
                problems.append(f'{t} purge-g: {line}')
            continue
        if stage.startswith('off-g'):
            if v == 'OK' and (p.get('rows'), p.get('links')) != (G_ROWS, links_of('g', G_ROWS)):
                problems.append(f'{t} {stage}: G has {p.get("rows")} rows and {p.get("links")} links (want {G_ROWS} and {links_of("g", G_ROWS)}): not used')
            elif v == 'OK':
                gms = max(gms or 0, p['ms']) if stage == 'off-g' else gms
                (gfirst if stage == 'off-g' else gre).append((t, stage, p))
            elif v == 'OVER':
                gms = STAGE_TIMEOUT_MS if stage == 'off-g' else gms
                (gfirst if stage == 'off-g' else gre).append((t, stage, {'ms': STAGE_TIMEOUT_MS, 'wal_bytes': None, 'over': True}))
            else:
                problems.append(f'{t} {stage}: {line}')
            continue
        if v == 'OVER':
            r[stage] = 'OVER'
        elif v == 'OK':
            rows = p['owners']['f']['rows'] if stage == 'scan' else p['rows']
            if tier_of(rows) != t:
                problems.append(f'{t} {stage}: F has {rows} rows, not tier {t} ({TIERS.get(t)}): not used')
                continue
            if stage == 'purge':
                if p.get('links_left_after_turn_off') != 0:
                    problems.append(f'{t} purge: {p.get("links_left_after_turn_off")} links left after the batched turn-off: not used')
                    continue
            else:
                nl = p['owners']['f'].get('links') if stage == 'scan' else p.get('links')
                if nl != links_of('f', rows):
                    problems.append(f'{t} {stage}: F has {nl} links for {rows} rows (want {links_of("f", rows)}): not the planned fixture, not used')
                    continue
            r[stage] = p
        else:
            problems.append(f'{t} {stage}: {line}')
    measured = []
    for t in LADDER:
        r = res.get(t)
        if not r:
            continue
        off, pg, sc = r.get('off-f'), r.get('purge'), r.get('scan')
        if off is None or pg is None or sc is None:
            lines.append(f'{t} | incomplete: needs scan, off-f and purge')
            problems.append(f'{t} incomplete')
            continue
        off_ms = STAGE_TIMEOUT_MS if off == 'OVER' else off['ms']
        pg_ms = STAGE_TIMEOUT_MS if pg == 'OVER' else pg['purge_ms']
        ok = off_ms <= b and pg_ms <= b
        z = sc.get('sizes', {})
        mb = lambda x: '-' if not isinstance(x, (int, float)) else f'{x / 1048576:.1f}'
        lines.append(f"{t} | {sc['owners']['f']['rows']} | {sc['owners']['f']['links']} | {sc['owners']['f']['stored']} | {'>=' if off == 'OVER' else ''}{off_ms} | {mb(None if off == 'OVER' else off.get('wal_bytes'))} | "
                     f"{'>=' if pg == 'OVER' else ''}{pg_ms} ({'-' if pg == 'OVER' else pg['purge_rows']}, {'-' if pg == 'OVER' else pg['purge_bytes']}) | {mb(None if pg == 'OVER' else pg.get('wal_bytes'))} | "
                     f"{sc['owners']['f']['ms_pg_column_size']} / {sc['owners']['f']['ms_octet_length']} | "
                     f"{z.get('heap')} / {z.get('toast')} / {z.get('indexes')} / {z.get('total')} | {commits.get(t, 0)} | {'PASS' if ok else 'OVER BUDGET'}")
        r['_ok'], r['_stored'] = ok, sc['owners']['f']['stored']
        measured.append(t)
    for i, t in enumerate(measured):
        if res[t]['_ok'] and any(not res[u]['_ok'] for u in measured[:i]):
            problems.append(f'{t} passes while a smaller tier is over budget: not monotone, re-measure')
    usable = []
    for t in measured:
        if not res[t]['_ok']:
            break
        usable.append(t)
    lines.append('')
    mbs = lambda x: '-' if not isinstance(x, (int, float)) else f'{x / 1048576:.1f}'
    if gms is None:
        lines.append('rows: owner G not measured (send vol-m-off-g.sql)')
        problems.append('owner G not measured')
    else:
        t0_, _st, p0 = gfirst[0]
        lines.append(f'rows: owner G ({G_ROWS} rows, {links_of("g", G_ROWS)} links), in-call turn-off, FIRST measure at {t0_}: {">=" if gms >= STAGE_TIMEOUT_MS else ""}{gms} ms (log {mbs(p0.get("wal_bytes"))} MB)')
        if gms > b:
            lines.append(f'  above the {b} ms budget: the migration\'s row threshold {THRESHOLD_ROWS_PR1} caps an owner (in-call time at the threshold about {gms * THRESHOLD_ROWS_PR1 // G_ROWS} ms: '
                         f'EXTRAPOLATION, linear, from this one point)')
        if gre:
            for t1_, st1, p1 in gre:
                lines.append(f'  RE-MEASURE ({st1}, tier {t1_}): {p1["ms"]} ms (log {mbs(p1.get("wal_bytes"))} MB)')
            last = gre[-1][2]['ms']
            if last > ROW_REMEASURE_LIMIT_MS:
                lines.append(f'  the re-measure is over {ROW_REMEASURE_LIMIT_MS} ms: lower the row threshold in PR-1 proportionally BEFORE merge: '
                             f'{THRESHOLD_ROWS_PR1} x {ROW_REMEASURE_LIMIT_MS} / {last} = {THRESHOLD_ROWS_PR1 * ROW_REMEASURE_LIMIT_MS // last}')
                problems.append(f'G re-measure {last} ms > {ROW_REMEASURE_LIMIT_MS}: the row threshold must be lowered in PR-1')
            else:
                lines.append(f'  the re-measure is within about {ROW_REMEASURE_LIMIT_MS} ms: the row threshold {THRESHOLD_ROWS_PR1} stands')
        else:
            lines.append('  no re-measure of G yet (G\'s pages were new at the first measure: it is the optimistic case; send vol-m-off-g again, label -re)')
    for tg, pg_ in gpurge:
        off = pg_['off_batched_ms']
        lines.append(f'links in the batched turn-off (owner G, tier {tg}): scan alone {pg_.get("scan_ms")} ms ({pg_.get("rows")} rows + {pg_.get("files")} file rows); '
                     f'turn-off {off} ms with {pg_["links"]} links and {pg_["deals"]} deal, log {mbs(pg_.get("off_wal_bytes"))} MB; purge call {pg_.get("purge_ms")} ms '
                     f'({pg_.get("purge_rows")} rows, {pg_.get("purge_bytes")} bytes, log {mbs(pg_.get("purge_wal_bytes"))} MB)')
        per = off * 1000.0 / pg_['links']
        fits = int(8000 * pg_['links'] / off) if off else None
        pts = [f'G: {per:.1f} us a link, about {fits} links fit {L_MS} ms (EXTRAPOLATION from one point)']
        for t, r in res.items():
            if r.get('purge') not in (None, 'OVER'):
                fl = links_of('f', r['purge']['rows'])
                if fl and r['purge'].get('off_batched_ms') is not None:
                    pts.append(f'F at {t}: {r["purge"]["off_batched_ms"]} ms with {fl} links = at most {r["purge"]["off_batched_ms"] * 1000.0 / fl:.1f} us a link (includes the scan)')
        lines.append('  ' + '; '.join(pts))
        if off <= LINKS_IN_CALL_LIMIT_MS:
            lines.append(f'  RULE (a): {off} ms <= {LINKS_IN_CALL_LIMIT_MS} ms (half of the {b} ms budget): the links may stay in the call for V_3a; record the per-link rate and a link bound; '
                         'a link term (or deferral) is owed before PR-3 deploys anywhere')
        else:
            lines.append(f'  RULE (b): {off} ms > {LINKS_IN_CALL_LIMIT_MS} ms: the link deletes must be deferred (batched before the deals go) before PR-3 deploys; a design change for PR-2/PR-3')
    fresh = []
    for t in LADDER:
        r = res.get(t, {})
        if r.get('off-f') not in (None, 'OVER') and r.get('scan') and isinstance(r['off-f'].get('wal_bytes'), (int, float)):
            ratio = r['off-f']['wal_bytes'] / max(r['scan']['owners']['f']['stored'], 1)
            fresh.append(f'{t} {ratio:.2f}' + (' (few full-page images: measured in the cycle of its build, the OPTIMISTIC case)' if ratio < FULL_PAGE_RATIO else ' (paid full-page images)'))
    if fresh:
        lines.append(f'log written by the whole-tier turn-off / stored bytes (ESTIMATE rule of thumb, under {FULL_PAGE_RATIO} = few full-page images): ' + '; '.join(fresh))
    thr, nxt = None, None
    if usable:
        top = usable[-1]
        thr = res[top]['_stored'] // 2
        above = LADDER[LADDER.index(top) + 1] if top != LADDER[-1] else None
        if above is not None and above not in measured and above in unbuildable:
            lines.append(f'{above} is not buildable: the fixture tables reach the {KEEP_BYTES} byte cap before {TIERS[above]} rows; the ladder is final at {top}')
        elif above is not None and above not in measured:
            nxt = f'next: {"grow to" if above in UP else "measure"} {above}' + (f' (vol-grow-f-{above}.sql)' if above in UP else '') + ' and measure'
        lines.append(f'largest passing tier {top}: {res[top]["_stored"]} stored bytes -> {thr} (half: margin for the unmeasured hosted disk ratio)')
    elif measured:
        lowest = measured[0]
        below = LADDER[LADDER.index(lowest) - 1] if LADDER.index(lowest) > 0 else None
        nxt = (f'next: shrink to {below} (vol-shrink-f-{below}.sql) and measure' if below in DOWN else 'no tier passes: no THRESHOLD (report to the lane)')
    else:
        nxt = 'nothing measured'
    if nxt:
        lines.append(nxt)
        problems.append('ladder not finished')
    if problems:
        lines.append('problems: ' + '; '.join(problems))
    final = thr is not None and not problems
    if thr is not None:
        lines.append(f'THRESHOLD = {thr}' if final else f'PROVISIONAL (not for PR-1): threshold would be {thr}')
    return lines, (thr if final else None), (0 if final else 1)


def ladder_dir(d, limit_ms):
    ans = {}
    for f in sorted(os.listdir(d)):
        m = re.match(r'^(tq|th|t1|t2|t3)-(scan|off-f|off-g-re[0-9]*|off-g|purge-g|purge|grow-[0-9]+)\.out$', f)
        if m:
            ans[(m.group(1), m.group(2))] = open(os.path.join(d, f), encoding='utf-8').read()
    return ladder(ans, limit_ms)


# ================================================================================================ incompressibility
def body_python(k, n_seed, s, length):
    """the body the grow file writes for row s of a chunk starting after n_seed rows (Python copy of BLOCK_SQL)"""
    blk = ''.join(__import__('base64').b64encode(hashlib.sha256(f'fx4271vol-{k}-{n_seed}-{g}'.encode()).digest()).decode().rstrip('=')
                  for g in range(1, 2401))
    off = 1 + (s * 7919) % 30000
    return 'fx4271vol ' + blk[off - 1: off - 1 + length - 10]


def lz_ratio(data, window=4095, min_match=3, max_match=273):
    """ESTIMATE of an LZ-only coder with pglz's window and match limits (no entropy coding): output bytes / input bytes.
    pglz stores a value compressed only when it saves at least 25 % (its default strategy); lz4 has no entropy coding
    either. A ratio near 1 means stored ~ raw."""
    b = data.encode()
    pos, out, i, n = {}, 0.0, 0, len(b)
    while i < n:
        best = 0
        key = b[i:i + min_match]
        if len(key) == min_match:
            for j in reversed(pos.get(key, [])[-16:]):
                if i - j > window:
                    break
                L = 0
                while i + L < n and L < max_match and b[j + L] == b[i + L]:
                    L += 1
                best = max(best, L)
        step = best if best >= min_match else 1
        out += (2 if best <= 17 else 3) + 0.125 if best >= min_match else 1.125
        for q in range(i, min(i + step, n - min_match + 1)):
            pos.setdefault(b[q:q + min_match], []).append(q)
        i += step
    return out / max(n, 1)


# ================================================================================================ outputs, README, static rules
def readme():
    est = {t: disk_estimate(TIERS[t]) for t in TIERS}
    lines = [f'# {FOLDER} (generated by gen.py; do not hand-edit)', '',
             'BACKLOG-4271 step 3, S3-A: the pre-sitting kit (MF-2) and PR-0, the volume measurement (MF-1). Dry-run database only.',
             'No file here is a migration. No file here has been sent to any database.', '',
             'Historical kit. The vol-*grow* files insert message links without sort_at: on a database that has 20261220130000',
             '(BACKLOG-4271 X3: cloud_message_links.sort_at NOT NULL) they fail with 23502.', '',
             '## Pre-sitting sends (in order)', '', '| Step | Commits | File | md5 | Check (`gen.py presit <step> <answer>`) |', '|---|---|---|---|---|']
    for step, commits, f, pin, chk in PRESIT:
        lines.append(f'| {step} | {"COMMITS" if commits else "read"} | `{f}` | `{pin or md5(OUTS[f])}` | {chk} |')
    lines += ['', 'Expected differences of a final post-check on the dry-run database: the four cron jobs (present, inactive on this',
              'database by design) and one REPORT ONLY line (service_role table grants on submission_checklist_items, pre-lane).',
              'Anything else stops the sitting.', '', '## Recovery order (review section 1.2)', '']
    for r, what, f, pin in RECOVERY:
        lines.append(f'- {r}: {what} — `{f}`' + (f' (`{pin}`)' if pin else ''))
    lines += ['', '## Volume tiers (owner F, mixed rows; owner G, small rows)', '',
              '| Tier | F rows | F raw bytes | fixture disk (ESTIMATE, with G) |', '|---|---|---|---|']
    for t in DOWN[::-1] + UP:
        f, g = est[t]
        lines.append(f'| {t} | {TIERS[t]} | {f_bytes(TIERS[t])} | {f + g} |')
    lines += ['', f'Owner G: {G_ROWS} rows of {G_LEN} characters. Budget per measured call on the dry-run database: {budget_ms(L_MS)} ms.',
              f'Grow and the measuring files refuse above {WAL_CAP} bytes of log directory (= {WAL_BASE_BYTES} allowance + {WAL_ADD_BYTES} the kit may add),',
              f'while archiving is on and failing, or while an inactive replication slot holds log files; grow also stops at {KEEP_BYTES} bytes of fixture tables.', '',
              '## Log files and space', '',
              f'- One log-directory cap, `WAL_CAP` = {WAL_CAP} bytes = {WAL_BASE_BYTES} (allowance for log files already kept; the default max_wal_size) + {WAL_ADD_BYTES} (the {LOG_GB} GB the kit may add).',
              '- `vol-state` reads archive_mode (and whether archive_command / archive_library are set, never their values), pg_stat_archiver, the log directory',
              '  size (`pg_ls_waldir()`), max_wal_size, wal_keep_size and the replication slots. Grow and the measuring files refuse (nothing committed) while',
              '  archiving is on and failing or has nothing configured, while an inactive slot holds log files, while the directory size is unknown, or above the cap.',
              '- The refusal and its reader (`gen.py state`) are separate texts that must agree; the first send checks them against each other.',
              f'- Peak disk with every limit reached: {KEEP_BYTES} (fixture tables) + {WAL_CAP} (log cap) + about 1300000000 (one measured whole-tier delete) = {PEAK_BYTES} bytes, under {FREE_GB} GB.',
              '- Space: `vol-state` carries database and table sizes (`space`); `gen.py space <before> <peak> <after>` prints the after-minus-before figure.',
              '- `vol-census.sql` (read-only) counts every uuid column for the fixture ids: before teardown (what it touches, how long the scan takes) and after (proof).',
              '', '## Volume run order', '',
              '1. `vol-state` (`gen.py state start`), `vol-census` (the zero baseline before setup). 2. Each committing file is preceded by its dry-run twin: `vol-dry-setup`',
              '   before `vol-setup`, `vol-dry-grow-g` before `vol-grow-g`, `vol-dry-grow-f-t1|t2|t3`, `vol-dry-shrink-f-th|tq`, `vol-dry-teardown` before `vol-teardown`.',
              '   A twin is the real text ended by RAISE (everything rolls back) over a handful of rows; it proves the statements plan and the checks decide on the real',
              '   layout; it does NOT prove the commit itself or the real duration. A twin that answers anything but OK is fixed and committed before it is sent again.',
              '3. The ladder (`gen.py ladder`): a top tier the 1.3 GB cap refuses or stops is "not buildable" and the ladder is final at the last passing tier.', '',
              '## Files', '', '| File | Kind | md5 |', '|---|---|---|']
    for n in sorted(KIND):
        lines.append(f'| `{n}.sql` | {KIND[n]} | `{md5(OUTS[f"{REL}/{n}.sql"]) if f"{REL}/{n}.sql" in OUTS else md5(rd(f"{REL}/{n}.sql"))}` |')
    return '\n'.join(lines) + '\n'


OUTS = {f'{REL}/{n}.sql': t for n, t in VOL_FILES.items()}
OUTS[f'{REL}/presit-read.sql'] = PRESIT_READ
OUTS[f'{REL}/README.md'] = None   # filled below



# ================================================================================================ the "exists only after 20261209100000" class
# A file that runs BEFORE 20261209100000 must not reference, statically, an object that migration creates: PL/pgSQL plans a whole
# statement or IF expression when it runs it, so `to_regclass(x) IS NOT NULL AND EXISTS (SELECT .. FROM x)` fails when x is absent
# (first real send, 2026-12-09, vol-grow-g: 42P01). The list of objects is DERIVED from the migration's own DDL, not typed.
EARLIER = None


def earlier_migrations():
    global EARLIER
    if EARLIER is None:
        d = os.path.join(REPO, 'supabase', 'migrations')
        EARLIER = {f: open(os.path.join(d, f), encoding='utf-8', errors='replace').read() for f in sorted(os.listdir(d))
                   if f.endswith('.sql') and f[:14] < '20261209100000'}
    return EARLIER


def derive_new_objects():
    """(tables, columns, functions) the migration creates that exist nowhere in the earlier migrations"""
    tables = set(re.findall(r'(?im)^CREATE TABLE IF NOT EXISTS public\.(\w+)', MIGRATION))
    cols = set(re.findall(r'(?im)^ALTER TABLE public\.\w+ ADD COLUMN IF NOT EXISTS (\w+)', MIGRATION))
    funcs = set(re.findall(r'(?im)^CREATE OR REPLACE FUNCTION public\.(\w+)\(', MIGRATION))
    old = '\n'.join(earlier_migrations().values())
    funcs = {f for f in funcs if not re.search(r'FUNCTION\s+public\.' + re.escape(f) + r'\b', old)}
    tables = {t for t in tables if not re.search(r'CREATE TABLE (IF NOT EXISTS )?public\.' + re.escape(t) + r'\b', old)}
    cols = {c for c in cols if not re.search(r'(?m)^\s+' + re.escape(c) + r'\s+(uuid|text|integer|bigint|boolean|timestamptz)\b', old)}
    return tables, cols, funcs


NEW_TABLES, NEW_COLS, NEW_FUNCS = derive_new_objects()
NEW_OBJECTS = sorted(NEW_TABLES | NEW_COLS | NEW_FUNCS)
assert 'cloud_off_purges' in NEW_TABLES and 'scope_step_at' in NEW_COLS and 'cloud_off_purge' in NEW_FUNCS, 'derivation lost its anchors'


def strip_sql(text):
    """code only: comments and single-quoted literals removed (a name inside a literal is reached only at run time)"""
    t = re.sub(r'--[^\n]*', '', text)
    return re.sub(r"'(?:[^']|'')*'", "''", t)


def static_new_refs(text):
    code = strip_sql(text)
    return sorted(n for n in NEW_OBJECTS if re.search(r'(?<![A-Za-z0-9_])' + re.escape(n) + r'(?![A-Za-z0-9_])', code))


def table_columns(tab):
    """the columns the earlier migrations give a table they CREATE; empty for a base-schema table they do not create"""
    cols = set()
    created = False
    for f, t in earlier_migrations().items():
        for m in re.finditer(r'(?ims)^CREATE TABLE (?:IF NOT EXISTS )?public\.' + re.escape(tab) + r'\s*\((.*?)^\);', t):
            created = True
            for line in m.group(1).split('\n'):
                mm = re.match(r'\s+"?(\w+)"?\s+(?!KEY\b)\w', line)
                if mm and mm.group(1).upper() not in ('CONSTRAINT', 'PRIMARY', 'UNIQUE', 'CHECK', 'FOREIGN', 'REFERENCES', 'EXCLUDE'):
                    cols.add(mm.group(1))
        for m in re.finditer(r'(?ims)ALTER TABLE (?:ONLY )?(?:IF EXISTS )?public\.' + re.escape(tab) + r'\b(.*?);', t):
            cols |= set(re.findall(r'ADD COLUMN (?:IF NOT EXISTS )?"?(\w+)"?', m.group(1)))
    return cols if created else set()


def audit_file(name, text):
    """-> dict: the static references of one generated file and whether each exists on the hosted layout WITHOUT 20261209100000"""
    code = strip_sql(text)
    old = '\n'.join(earlier_migrations().values())
    rels = sorted(set(re.findall(r'\b(?:public|auth)\.(\w+)\b(?!\s*\()', code)))
    rel_rows = []
    for r in rels:
        if re.search(r'\bauth\.' + r + r'\b', code) and not re.search(r'\bpublic\.' + r + r'\b', code):
            rel_rows.append((f'auth.{r}', 'platform'))
        elif r in NEW_TABLES:
            rel_rows.append((f'public.{r}', 'NEW after 20261209100000'))
        elif re.search(r'CREATE (TABLE|VIEW|MATERIALIZED VIEW)( IF NOT EXISTS)? public\.' + re.escape(r) + r'\b', old):
            rel_rows.append((f'public.{r}', 'exists'))
        else:
            rel_rows.append((f'public.{r}', 'not created in any migration (base schema; proven by a real run if this file has run)'))
    fn_rows = []
    fnames = {m.group(2) for m in re.finditer(r'(?i)(\b\w+\s+)?\bpublic\.(\w+)\s*\(', code)
              if not (m.group(1) and m.group(1).strip().upper() in ('INTO', 'TABLE', 'FROM', 'UPDATE', 'JOIN', 'ONLY', 'EXISTS'))}
    for f in sorted(fnames):
        if f in NEW_FUNCS:
            fn_rows.append((f'public.{f}', 'NEW after 20261209100000'))
        elif re.search(r'FUNCTION\s+public\.' + re.escape(f) + r'\b', old):
            fn_rows.append((f'public.{f}', 'exists'))
        else:
            fn_rows.append((f'public.{f}', 'not created in any migration'))
    # columns: alias.col and INSERT column lists, for tables whose columns the migrations define
    alias = {}
    for m in re.finditer(r'(?i)\b(?:FROM|JOIN|UPDATE|INTO)\s+(?:ONLY\s+)?public\.(\w+)\s+(?:AS\s+)?(\w+)\b', code):
        if m.group(2).upper() not in ('WHERE', 'SET', 'VALUES', 'ON', 'USING', 'LEFT', 'RIGHT', 'INNER', 'JOIN', 'AND', 'OR', 'CROSS', 'FULL', 'ORDER', 'GROUP', 'LIMIT', 'FOR', 'SELECT', 'RETURNING', 'AS', 'IN', 'IS', 'NOT'):
            alias.setdefault(m.group(2), set()).add(m.group(1))
    other = {m.group(1) for m in re.finditer(r'(?i)\b(?:FROM|JOIN)\s+(?:pg_catalog|auth|information_schema|supabase_migrations)\.\w+\s+(?:AS\s+)?(\w+)\b', code)}
    col_rows, cache = [], {}

    def cols_of(t):
        if t not in cache:
            cache[t] = table_columns(t)
        return cache[t]
    refs = set()
    for a, tabs in alias.items():
        for m in re.finditer(r'(?<![A-Za-z0-9_.])' + re.escape(a) + r'\.(\w+)\b', code):
            refs.add((a, m.group(1)))
    for a, c in sorted(refs):
        tabs = alias[a]
        known = [t for t in tabs if cols_of(t)]
        if a in other:
            col_rows.append((f'{a}.{c} ({"/".join(sorted(tabs))})', 'table not parsed'))
        elif not known:
            col_rows.append((f'{a}.{c} ({"/".join(sorted(tabs))})', 'table not parsed'))
        elif c in NEW_COLS and any(c not in cols_of(t) for t in known):
            col_rows.append((f'{a}.{c} ({"/".join(sorted(known))})', 'NEW after 20261209100000'))
        elif any(c in cols_of(t) for t in known):
            col_rows.append((f'{a}.{c} ({"/".join(sorted(known))})', 'exists'))
        elif len(known) < len(tabs):
            col_rows.append((f'{a}.{c} ({"/".join(sorted(tabs))})', 'table not parsed'))
        else:
            col_rows.append((f'{a}.{c} ({"/".join(sorted(known))})', 'NOT FOUND in the earlier migrations'))
    for m in re.finditer(r'(?is)INSERT INTO public\.(\w+)\s*\(([^)]*)\)', code):
        t = m.group(1)
        for c in [x.strip() for x in m.group(2).split(',') if x.strip()]:
            if not cols_of(t):
                col_rows.append((f'{t}.{c}', 'table not parsed'))
            elif c in cols_of(t):
                col_rows.append((f'{t}.{c}', 'exists'))
            elif c in NEW_COLS:
                col_rows.append((f'{t}.{c}', 'NEW after 20261209100000'))
            else:
                col_rows.append((f'{t}.{c}', 'NOT FOUND in the earlier migrations'))
    return {'relations': rel_rows, 'functions': fn_rows, 'columns': sorted(set(col_rows))}


def audit_report(outs):
    lines, bad_total = [], 0
    for path in sorted(outs):
        if not path.endswith('.sql'):
            continue
        n = os.path.basename(path)[:-4]
        if n.startswith('presit-fp'):
            continue
        applies = MIGRATION in outs[path]
        a = audit_file(n, outs[path].replace(MIGRATION, ''))
        flag = lambda rows, w: [r for r in rows if r[1].startswith(w)]
        new = flag(a['relations'], 'NEW') + flag(a['functions'], 'NEW') + flag(a['columns'], 'NEW')
        nf = flag(a['columns'], 'NOT FOUND')
        unp = flag(a['columns'], 'table not parsed')
        lines.append(f'{n}: relations {len(a["relations"])} (exist {len(flag(a["relations"], "exists"))}, platform {len(flag(a["relations"], "platform"))}, '
                     f'base {len(flag(a["relations"], "not created"))}), functions {len(a["functions"])} (exist {len(flag(a["functions"], "exists"))}, base {len(flag(a["functions"], "not created"))}), '
                     f'columns {len(a["columns"])} (exist {len(flag(a["columns"], "exists"))}, table not parsed {len(unp)}, NOT FOUND {len(nf)}), '
                     f'NEW-after-20261209100000 static refs: {len(new)}' + (' (applies the migration in its own call: exempt)' if applies else ''))
        for r in nf:
            lines.append(f'    NOT FOUND: {r[0]}')
        if not applies:
            for r in new:
                lines.append(f'    VIOLATION: {r[0]}  {r[1]}')
                bad_total += 1
    return lines, bad_total


# literal pins, typed here and NOT built from the templates' own constants, so a changed comparison in a template is caught
WAL_FILES = ['vol-state', 'vol-grow-g', 'vol-grow-f-t1', 'vol-grow-f-t2', 'vol-grow-f-t3', 'vol-teardown', 'vol-m-off-f', 'vol-m-off-g', 'vol-m-purge']
WAL_FILES += [DRY[x][0] for x in WAL_FILES if x in DRY]
WAL_PINS = [
    "ELSIF (f ->> 'wal_dir_bytes')::numeric > 3221225472 THEN   /*VOL:wal_cap*/",                       # the cap, and its direction
    "IF f ->> 'wal_dir_bytes' IS NULL THEN   /*VOL:wal_unknown*/",                                       # unknown refuses, it is not read as 0
    "ELSIF (f -> 'archiver' ->> 'failing')::boolean IS NOT FALSE THEN   /*VOL:wal_archiver*/",            # failing (or unknown) refuses
    "'failing', (a.failed_count > 0 AND a.last_failed_time IS NOT NULL AND (a.last_archived_time IS NULL OR a.last_failed_time >= a.last_archived_time))",
    "IF f ->> 'slots_inactive_holding' IS NULL THEN   /*VOL:wal_slots_unknown*/",
    "ELSIF (f ->> 'slots_inactive_holding')::bigint > 0 THEN   /*VOL:wal_slots*/",
    "SELECT sum(f.size) INTO wd FROM pg_catalog.pg_ls_waldir() f;",
    "count(*) FILTER (WHERE NOT s.active AND s.restart_lsn IS NOT NULL)",
    "r := array_append(r, 'archiving is on with no archive command or library (every log file is kept)');",
    "IF f ->> 'archive_command_set' IS NULL OR f ->> 'archive_library_set' IS NULL THEN   /*VOL:wal_cfg_unknown*/",
    "EXCEPTION WHEN OTHERS THEN ac := NULL; al := NULL; cfg_ok := false;",
]


def static_problems(outs):
    bad = []
    for path, text in outs.items():
        if not path.endswith('.sql'):
            continue
        n = os.path.basename(path)[:-4]
        if n in ('presit-fp-pre', 'presit-fp-cols'):
            continue
        if not text.split('\n', 4)[4].startswith("SET LOCAL lock_timeout = '3s';\nSET LOCAL statement_timeout = '3s';\nDO $guard4271vol$"):
            bad.append(f'{n}: the guard is not the first statement')
        if 'fx4271s3a' in text.replace("LIKE 'fx4271s3a%@example.test'", ''):
            bad.append(f'{n}: names a PR-1 fixture address')
        if re.search(r'INSERT INTO public\.cloud_message_files', text):
            bad.append(f'{n}: writes cloud_message_files (the M1 rollback refuses on them)')
        if re.search(r'\brepeat\s*\(', text.replace(MIGRATION, '')):
            bad.append(f'{n}: uses repeat() (compressible fixture text)')
        if re.search(r'\bCOMMIT\b|\bROLLBACK\b(?! of)', re.sub(r'--[^\n]*', '', text.replace(MIGRATION, ''))):
            bad.append(f'{n}: transaction control')
        if KIND.get(n) == 'commits':
            if '/*VOL:one_at_a_time*/' not in text:
                bad.append(f'{n}: no one-at-a-time lock')
            if n != 'vol-setup' and '/*VOL:time_box*/' not in text:
                bad.append(f'{n}: not time-boxed')
            if not text.rstrip().endswith("SELECT current_setting('fx.out') AS result;"):
                bad.append(f'{n}: does not end in its result row')
        if MIGRATION in text:
            before = static_new_refs(text.split(MIGRATION)[0])
            if before:
                bad.append(f'{n}: references what 20261209100000 creates BEFORE it applies it in its own call: {before}')
        if MIGRATION not in text:
            refs = static_new_refs(text)
            if refs:
                bad.append(f'{n}: a static reference to what only 20261209100000 creates (it must be reached with EXECUTE, after to_regclass in its own statement): {refs}')
        if n in WAL_FILES:
            for pin in WAL_PINS:
                if pin not in text:
                    bad.append(f'{n}: log-file rule changed: {pin[:70]}')
        if n.startswith('vol-grow-'):
            for tag in ('/*VOL:incompressible*/', '/*VOL:disk_cap*/', '/*VOL:keep_cap*/', '/*VOL:links*/', '/*VOL:links_match*/', '/*VOL:deal*/', 'sha256(convert_to('):
                if tag not in text:
                    bad.append(f'{n}: missing {tag}')
            if 'IF v_sb < 0.95 * v_rb THEN' not in text:
                bad.append(f'{n}: the 95 % stored check is not the rule')
            tgt = G_ROWS if n == 'vol-grow-g' else TIERS[n[len('vol-grow-f-'):]]
            if f"IF v_n < {tgt} AND v_walwhy IS NOT NULL THEN   /*VOL:wal_refuse*/\n    RAISE EXCEPTION 'VOL_REFUSED log files: %', v_walwhy;" not in text:
                bad.append(f'{n}: the log-file refusal is not the rule')
            if "> 1300000000 THEN   /*VOL:disk_cap*/" not in text or "<= 1300000000 LOOP   /*VOL:time_box*/ /*VOL:keep_cap*/" not in text:
                bad.append(f'{n}: the 1.3 GB cap (before and in the loop) is not the rule')
            if "INSERT INTO public.cloud_message_links (owner_user_id, cloud_message_id, cloud_deal_id, content_hash, linked_at)" not in text:
                bad.append(f'{n}: the links are not written')
            if f"v_links <> v_n / {EVERY_G if n == 'vol-grow-g' else EVERY_F} THEN   /*VOL:links_match*/" not in text:
                bad.append(f'{n}: the links-match rule is not intact')
            if re.search(r"slot_cap|v_slot", text):
                bad.append(f'{n}: the old slot cap is back')
        if n in ('vol-m-off-f', 'vol-m-off-g', 'vol-m-purge', 'vol-m-purge-g'):
            if MIGRATION not in text:
                bad.append(f'{n}: PR-1 migration text not embedded unchanged')
            if "IF w IS NOT NULL THEN RAISE EXCEPTION 'VOL_REFUSED log files: %', w; END IF;   /*VOL:wal_refuse*/" not in text:
                bad.append(f'{n}: the log-file refusal is not the rule')
            if n in ('vol-m-off-f', 'vol-m-off-g') and "AND v_links > 0 AND v_links_left = 0 AND v_deals > 0 AND v_deals_left = 0 AND (j -> 'deleted' ->> 'deals')::bigint = v_deals;   /*VOL:links_did_work*/" not in text:
                bad.append(f'{n}: the links / deals did-work rule is not intact')
            if n == 'vol-m-purge' and "AND v_links_left = 0;   /*VOL:links_did_work*/" not in text:
                bad.append(f'{n}: the links did-work rule is not intact')
            if '/*VOL:did_work*/' not in text or "'measured', v_ok" not in text:
                bad.append(f'{n}: does not assert that the timed call did its work')
            if n in ('vol-m-off-f', 'vol-m-off-g') and ("(j -> 'deleted' ->> 'messages')::bigint = v_rows AND v_rows > 0 AND v_left = 0" not in text or 'RAISE SQLSTATE \'VL001\'' not in text):
                bad.append(f'{n}: the deleted-count / rows-left / undo rule is not intact')
            if n in ('vol-m-purge', 'vol-m-purge-g') and "pj ->> 'state' IN ('more', 'purged') AND (pj ->> 'rows')::bigint = v_rows - v_rows2 AND v_rows - v_rows2 > 0" not in text:
                bad.append(f'{n}: the purge did-work rule is not intact')
            if n == 'vol-m-purge-g' and ("AND v_links > 0 AND v_links_left = 0 AND v_deals > 0 AND v_deals_left = 0 AND (j -> 'deleted' ->> 'deals')::bigint = v_deals   /*VOL:links_did_work*/" not in text
                                         or 'v_msgs_after = v_rows' not in text or "(j -> 'deleted' ->> 'messages')::bigint = v_rows" not in text):
                bad.append(f'{n}: the batched did-work rule (links gone, deal gone, messages still there) is not intact')
            # round 4: BOTH threshold functions are overridden, each file forcing exactly the path it measures; typed here, not built from the templates
            for fn in ('_cloud_off_inline_max_bytes', '_cloud_off_inline_max_rows'):
                if text.count(f'CREATE OR REPLACE FUNCTION public.{fn}()') != 2:
                    bad.append(f'{n}: {fn} is not overridden once after the migration text')
            if '/*VOL:thr_check*/' not in text or text.count('IS DISTINCT FROM \'') < 1:
                bad.append(f'{n}: the md5 check of the threshold override is missing')
            want_inc = {'vol-m-off-f': 2, 'vol-m-off-g': 2}.get(n, 0)
            if text.count('SELECT 9223372036854775807::bigint  /*VOL: in-call path in this call*/') != want_inc:
                bad.append(f'{n}: the in-call threshold override (both at maximum) is not the rule')
            if n == 'vol-m-purge-g' and (text.count('SELECT 0::bigint  /*VOL: batched path by the row term in this call*/') != 1
                                         or text.count('SELECT 9223372036854775807::bigint  /*VOL: batched path by the row term in this call*/') != 1):
                bad.append(f'{n}: row threshold 0 and byte threshold at maximum is not the rule')
            if n == 'vol-m-purge' and text.count('SELECT 9223372036854775807::bigint  /*VOL: row term out of this measure*/') != 1:
                bad.append(f'{n}: the row threshold is not out of this measure')
        if n == 'vol-m-scan' and ('/*VOL:scan_pcs*/' not in text or '/*VOL:scan_octet*/' not in text or '/*VOL:scan_links*/' not in text):
            bad.append(f'{n}: the scans are not all there')
        if n in ('vol-setup', 'vol-dry-setup') and ('/*VOL:deal*/' not in text or 'public.cloud_upsert_deal(%L::uuid' not in text or "md5('fx4271vol-user-' || k)::uuid" not in text or "md5('fx4271vol-org')::uuid" not in text):
            bad.append(f'{n}: the fixed ids or the deal are not there')
        if n in ('vol-teardown', 'vol-dry-teardown') and ('ANY ($1)' in text or 'FROM pg_catalog.pg_attribute' in text):
            bad.append(f'{n}: the all-columns scan is back inside the deleting transaction')
        if n == 'vol-census':
            if re.search(r'\b(INSERT|UPDATE|DELETE|TRUNCATE)\b', re.sub(r'--[^\n]*', '', text.split('$guard4271vol$;', 1)[1])):
                bad.append(f'{n}: writes')
            if "md5('fx4271vol-user-f')::uuid" not in text or "md5('fx4271vol-user-g')::uuid" not in text or "md5('fx4271vol-org')::uuid" not in text:
                bad.append(f'{n}: does not look for the fixed ids')
        if KIND.get(n) == 'rolled_back':
            last = text.rstrip().rsplit('\nEND\n', 1)
            if len(last) != 2 or not re.search(r"RAISE EXCEPTION '" + MARKER[n] + r" %'", last[0][-(3500 if n in DRY_OF else 1200):]):
                bad.append(f'{n}: does not end in its {MARKER[n]} RAISE')
        if n in DRY_OF:
            if "set_config('fx.out'" in text or 'SELECT current_setting' in text:
                bad.append(f'{n}: a dry-run twin still writes its result row (it must end in RAISE)')
            real = outs.get(f'{REL}/{DRY_OF[n]}.sql')
            try:
                same = real is None or dry_twin(DRY_OF[n], real)[0] == text
            except AssertionError:
                same = False
            if not same:
                bad.append(f'{n}: is not the real file with the listed substitutions only')
            if n.startswith('vol-dry-grow-') and (f'v_k := least({DRY_ROWS}, ' not in text or f'v_n - v_n0 < {DRY_ROWS} AND' not in text):
                bad.append(f'{n}: the dry-run bound (a handful of rows) is not intact')
    for k, v in (('max body', max(F_PATTERN + [G_LEN])),):
        if v > 1000000:
            bad.append(f'{k} {v} above the 1,000,000-character CHECK')
    for t, n in TIERS.items():
        if f_bytes(n) > 1_100_000_000:
            bad.append(f'tier {t} above ~1 GB without the owner\'s go')
    return bad


OUTS[f'{REL}/README.md'] = readme()


def write():
    for p, t in OUTS.items():
        with open(os.path.join(REPO, p), 'w', encoding='utf-8') as f:
            f.write(t)


def check():
    bad = []
    for p, t in OUTS.items():
        full = os.path.join(REPO, p)
        if not os.path.exists(full) or open(full, encoding='utf-8').read() != t:
            bad.append(f'differs: {p}')
    for step, _c, f, pin, _k in PRESIT:
        if pin and md5(rd(f)) != pin:
            bad.append(f'{step}: {f} md5 {md5(rd(f))} is not the pinned {pin}')
    for r, _w, f, pin in RECOVERY:
        if pin and md5(rd(f)) != pin:
            bad.append(f'{r}: {f} md5 {md5(rd(f))} is not the pinned {pin}')
    listed = sorted(os.path.basename(p) for p in OUTS) + ['gen.py', 'presit-fp-cols.sql', 'presit-fp-pre.sql']
    present = sorted(os.listdir(HERE))
    extra = [f for f in present if f not in listed and f != '__pycache__']
    if extra:
        bad.append(f'files not generated or declared: {extra}')
    bad += static_problems(OUTS)
    return bad


# ================================================================================================ selftest
def selftest_new(expect, fails, env, commit_env):
    """the cases of the fix-up round after the offline review (V1, V2, S1-S4, item 7). Answer SHAPES for the new vol-state fields,
    the census WITH the fixture present and the lost-answer states are ASSUMED (the first real answers are the zero baseline v02 and the dry runs): unproven until the first send. Every text mutation
    here is applied to the generated SQL and must turn a static rule red."""
    # ---- V2: the constants agree with the approved sentence's figures
    expect('figures: 1.3 GB kept', f'{KEEP_GB} GB' == SENTENCE_FIGURES['kept'] and KEEP_BYTES == 1_300_000_000, True)
    expect('figures: 7 days', f'{KEEP_DAYS} days' == SENTENCE_FIGURES['days'], True)
    expect('figures: about 2 GB of log', f'{LOG_GB} GB' == SENTENCE_FIGURES['log'] and WAL_ADD_BYTES == 2 * 1024 ** 3, True)
    expect('figures: at least 6 GB free, and the peak with every limit reached stays under it', f'{FREE_GB} GB' == SENTENCE_FIGURES['free'] and PEAK_BYTES < 6_000_000_000, True)
    expect('log cap = allowance + 2 GB = 3221225472', WAL_CAP == WAL_BASE_BYTES + WAL_ADD_BYTES == 3221225472, True)
    # ---- V1: the refusal rule on facts. Sweep: the cap boundary, every unknown, the archiver cases.
    healthy = {'archive_mode': 'off', 'archive_command_set': False, 'archive_library_set': False, 'archiver': {'failed_count': 0, 'last_failed_time': None, 'last_archived_time': None, 'failing': False},
               'wal_dir_bytes': 900_000_000, 'slots_n': 0, 'slots_inactive_holding': 0, 'max_wal_size_bytes': 1024 ** 3, 'wal_keep_size_bytes': 0}
    T0, T1 = '2026-12-09T01:00:00.5+00:00', '2026-12-09T02:00:00+00:00'

    def arch(fc, lf, la):
        return {'failed_count': fc, 'last_failed_time': lf, 'last_archived_time': la, 'failing': None}
    on = {**healthy, 'archive_mode': 'on', 'archive_command_set': True}
    cases = [
        ('healthy, archiving off', healthy, False),
        ('archiving on and healthy (no failure ever)', {**on, 'archiver': arch(0, None, T1)}, False),
        ('archiving on, failed once and recovered since', {**on, 'archiver': arch(3, T0, T1)}, False),
        ('archiving on and failing now', {**on, 'archiver': arch(3, T1, T0)}, True),
        ('archiving on, failing, never archived', {**on, 'archiver': arch(3, T1, None)}, True),
        ('archiving on, failed and archived at the same instant (read as failing)', {**on, 'archiver': arch(3, T1, T1)}, True),
        ('archiving on, archiver state unknown', {**on, 'archiver': None}, True),
        ('archiving on, no command and no library (log files kept, failed_count stays 0)', {**on, 'archive_command_set': False, 'archiver': arch(0, None, None)}, True),
        ('archiving always, healthy', {**on, 'archive_mode': 'always', 'archiver': arch(0, None, T1)}, False),
        ('archive_mode unknown', {**healthy, 'archive_mode': None}, True),
        ('an inactive slot holds log files', {**healthy, 'slots_n': 1, 'slots_inactive_holding': 1}, True),
        ('an active slot only', {**healthy, 'slots_n': 1, 'slots_inactive_holding': 0}, False),
        ('slots unknown', {**healthy, 'slots_n': None, 'slots_inactive_holding': None}, True),
        ('log directory size unknown (not readable): refuse, not 0', {**healthy, 'wal_dir_bytes': None}, True),
        ('log directory one byte under the cap', {**healthy, 'wal_dir_bytes': WAL_CAP - 1}, False),
        ('log directory exactly at the cap', {**healthy, 'wal_dir_bytes': WAL_CAP}, False),
        ('log directory one byte above the cap', {**healthy, 'wal_dir_bytes': WAL_CAP + 1}, True),
        ('log directory far above the cap', {**healthy, 'wal_dir_bytes': 10 * WAL_CAP}, True),
        ('facts missing', None, True),
    ]
    for name, f, refuses in cases:
        expect(f'log rule: {name}', bool(wal_refusal(f)) == refuses, True)
    expect('archiver_failing: unknown on a non-count', archiver_failing({'failed_count': None}) is None, True)
    expect('timestamps: six, five and no fractional digits parse', all(parse_ts(x) for x in ('2026-12-09T01:00:00.12345+00:00', '2026-12-09 01:00:00.123456+00', '2026-12-09T01:00:00Z', '2026-12-09T01:00:00+0000')), True)
    expect('timestamps: order kept across fractional lengths', parse_ts('2026-12-09T01:00:00.5+00:00') < parse_ts('2026-12-09T01:00:00.50001+00:00'), True)
    expect('settings stop: default 1 GB passes', wal_settings_stop(healthy) is None, True)
    expect('settings stop: max_wal_size 4 GB stops', wal_settings_stop({**healthy, 'max_wal_size_bytes': 4 * 1024 ** 3}) is not None, True)
    expect('settings stop: wal_keep_size 3 GB with 1 GB stops', wal_settings_stop({**healthy, 'wal_keep_size_bytes': 3 * 1024 ** 3}) is not None, True)
    expect('settings stop: unknown stops', wal_settings_stop({**healthy, 'max_wal_size_bytes': None}) is not None, True)

    # ---- vol-state answers (synthetic payloads; the REAL shape is tested in selftest_round3/4)
    st = {'owners': {'f': False, 'g': False}, 'rows': {'f': 0, 'g': 0}, 'links': {'f': 0, 'g': 0}, 'deals': {'f': 0, 'g': 0}, 'stored': {'f': 0, 'g': 0},
          'ledger': {'20261203100000': True, '20261203110000': True, '20261207100000': True, '20261209100000': False, '20261209110000': False},
          'wal_facts': healthy, 'wal_refusal': None, 'other_active': 0,
          'space': {'database': 100, 'tables': {'cloud_messages': {'total': 10, 'indexes': 4}, 'cloud_message_links': {'total': 5, 'indexes': 3}, 'cloud_deals': {'total': 8, 'indexes': 2}, 'cloud_message_files': {'total': 0, 'indexes': 0}, 'cloud_off_purges': None}}}
    expect('state start OK', state_check(st, 'start')[0], True)
    expect('state start: rows present STOP', state_check({**st, 'rows': {'f': 5, 'g': 0}}, 'start')[0], False)
    expect('state start: links present STOP', state_check({**st, 'links': {'f': 0, 'g': 1}}, 'start')[0], False)
    expect('state start: owner present STOP', state_check({**st, 'owners': {'f': True, 'g': False}}, 'start')[0], False)
    expect('state start: M1 missing STOP', state_check({**st, 'ledger': {**st['ledger'], '20261203100000': False}}, 'start')[0], False)
    expect('state start: 20261209100000 committed STOP', state_check({**st, 'ledger': {**st['ledger'], '20261209100000': True}}, 'start')[0], False)
    expect('state empty OK', state_check(st, 'empty')[0], True)
    expect('state empty: a deal left STOP', state_check({**st, 'deals': {'f': 1, 'g': 0}}, 'empty')[0], False)
    expect('state built: any rows OK', state_check({**st, 'rows': {'f': 9, 'g': 9}}, 'built')[0], True)
    fa = {**on, 'archiver': arch(3, T1, T0)}
    expect('state: a failing-archiver answer is NOT fine', state_check({**st, 'wal_facts': fa, 'wal_refusal': 'archiving is on and failing'}, 'built')[0], False)
    expect('state: the kit says fine but the facts say failing: disagreement STOP', state_check({**st, 'wal_facts': fa, 'wal_refusal': None}, 'built')[0], False)
    expect('state: the kit refuses but the facts are fine: disagreement STOP', state_check({**st, 'wal_refusal': 'x'}, 'built')[0], False)
    expect('state: directory unknown STOP', state_check({**st, 'wal_facts': {**healthy, 'wal_dir_bytes': None}, 'wal_refusal': 'x'}, 'built')[0], False)
    expect('state: other session active STOP', state_check({**st, 'other_active': 1}, 'built')[0], False)
    expect('report vol-state OK', report(env('VOL_STATE', st), 'vol-state')[0] == 'OK', True)
    expect('report vol-state with a failing archiver is REFUSED (never OK)', report(env('VOL_STATE', {**st, 'wal_facts': fa, 'wal_refusal': 'archiving is on and failing'}), 'vol-state')[0] == 'REFUSED', True)
    expect('report grow refused for log files is REFUSED', report(env('VOL_REFUSED', {}).replace('VOL_REFUSED {}', 'VOL_REFUSED log files: log directory size unknown (not readable by this role)'), 'vol-grow-g')[0] == 'REFUSED', True)

    # ---- V2: space before / peak / after
    pk = {**st, 'rows': {'f': 100000, 'g': 100000}, 'space': {'database': 1_400_000_100, 'tables': {'cloud_messages': {'total': 1_200_000_000, 'indexes': 20_000_000}, 'cloud_message_links': {'total': 55_000_000, 'indexes': 30_000_000}, 'cloud_deals': {'total': 80, 'indexes': 40}, 'cloud_message_files': {'total': 0, 'indexes': 0}, 'cloud_off_purges': None}}}
    af = {**st, 'space': {'database': 1_300_000_000, 'tables': {'cloud_messages': {'total': 1_200_000_000, 'indexes': 5_000_000}, 'cloud_message_links': {'total': 40_000_000, 'indexes': 5_000_000}, 'cloud_deals': {'total': 8, 'indexes': 2}, 'cloud_message_files': {'total': 0, 'indexes': 0}, 'cloud_off_purges': None}}}
    ok, lines = space_report(env('VOL_STATE', st), env('VOL_STATE', pk), env('VOL_STATE', af))
    expect('space: clean comparison, the difference is after minus before', ok and any('kept 1299999900 bytes' in x for x in lines), True)
    ok, lines = space_report(env('VOL_STATE', st), env('VOL_STATE', pk), env('VOL_STATE', {**af, 'rows': {'f': 3, 'g': 0}}))
    expect('space: rows left after teardown: not a clean comparison', not ok, True)
    expect('space: an answer without sizes STOP', not space_report(env('VOL_STATE', st), env('VOL_STATE', pk), env('VOL_STATE', {k: v for k, v in af.items() if k != 'space'}))[0], True)

    # ---- S3: the census with the fixture present (shape ASSUMED; the REAL zero baseline is tested in round 3)
    cb = {'ids': {'users': ['a', 'b'], 'orgs': ['c']}, 'columns': 312, 'refs': {'auth.users.id': 2, 'public.organizations.id': 1, 'public.cloud_messages.owner_user_id': 200000}, 'slow': [], 'owners_by_email': 2, 'orgs_by_slug': 1, 'ms': 4100}
    ca = {**cb, 'refs': {}, 'owners_by_email': 0, 'orgs_by_slug': 0, 'ms': 3900}
    expect('census: found before, nothing after: PROVEN EMPTY', census_check(env('VOL_CENSUS', cb), env('VOL_CENSUS', ca))[0], True)
    expect('census: the before run found nothing: a zero after it proves nothing', not census_check(env('VOL_CENSUS', ca), env('VOL_CENSUS', ca))[0], True)
    expect('census: a reference left after teardown STOP', not census_check(env('VOL_CENSUS', cb), env('VOL_CENSUS', {**ca, 'refs': {'public.billing_change_log.organization_id': 1}}))[0], True)
    expect('census: a different number of columns scanned STOP', not census_check(env('VOL_CENSUS', cb), env('VOL_CENSUS', {**ca, 'columns': 311}))[0], True)
    expect('census: zero columns scanned STOP', not census_check(env('VOL_CENSUS', {**cb, 'columns': 0}), env('VOL_CENSUS', {**ca, 'columns': 0}))[0], True)
    expect('census: an owner by e-mail left STOP', not census_check(env('VOL_CENSUS', cb), env('VOL_CENSUS', {**ca, 'owners_by_email': 1}))[0], True)
    expect('census: other ids after STOP', not census_check(env('VOL_CENSUS', cb), env('VOL_CENSUS', {**ca, 'ids': {'users': ['x', 'b'], 'orgs': ['c']}}))[0], True)
    expect('census: cancelled at 25 s is OVER, not proof', not census_check(env('VOL_CENSUS', cb), real('cancel'))[0], True)

    # ---- S1: P3v on K5's answer of the same point (step 2v)
    expect('P3v real K5 step 2v answer PASS', presit('P3v', real('s2v-fp'))[0], True)
    expect('P3v col_md5 differs only: PASS (recorded)', presit('P3v', real('s2v-fp').replace('col_md5=302f594e', 'col_md5=002f594e'))[0], True)
    expect('P3v fn_md5 differs STOP', presit('P3v', real('s2v-fp').replace('fn_md5=3e344f85', 'fn_md5=0e344f85'))[0], False)
    expect('P3v the start state (rollback did not commit) STOP', presit('P3v', real('c8-fp'))[0], False)
    expect('P3v the state after M1+M2+119 STOP', presit('P3v', real('s4c-fp'))[0], False)
    expect('P3v ledger_n 228 STOP', presit('P3v', real('s2v-fp').replace('ledger_n=227', 'ledger_n=228'))[0], False)
    expect('P3v is a pre-sitting step after P3 and before P4', [x[0] for x in PRESIT][2:5] == ['P3', 'P3v', 'P4'], True)

    # ---- S4: the lost-answer readers (payload REAL for presit-read per the SR delta read of the sitting; ledger_n/max 227 and 230 TRACED in s2v-fp / s4c-fp, 228, 229 DERIVED)
    def pstate(st_tuple, **over):
        led = dict(zip(LOST_VERSIONS, st_tuple[:6]))
        return env('PRESIT_STATE', {'ledger': led, 'ledger_n': st_tuple[6], 'ledger_max': st_tuple[7], 'other_active': 0, **over})
    expect('S_P3 matches the TRACED K5 2v answer', (227, '20261123180000') == (int(fp_parse(real('s2v-fp'))['ledger_n']), fp_parse(real('s2v-fp'))['ledger_max']), True)
    expect('S_P7 matches the TRACED K5 4c answer', (230, '20261203110000') == (int(fp_parse(real('s4c-fp'))['ledger_n']), fp_parse(real('s4c-fp'))['ledger_max']), True)
    expect('S_START matches the TRACED K5 run C start answer', (228, '20261123180000') == (int(fp_parse(real('c8-fp'))['ledger_n']), fp_parse(real('c8-fp'))['ledger_max']), True)
    for send, (before, after, go, undo) in LOST.items():
        step = 'lost-' + send
        ok, line = presit(step, pstate(after))
        expect(f'{step}: the state after the send means COMMITTED (exit 0)', ok and line.startswith('COMMITTED') and go in line, True)
        ok, line = presit(step, pstate(before))
        expect(f'{step}: the state before the send means NOT COMMITTED (exit 1, with the recovery)', (not ok) and line.startswith('NOT COMMITTED'), True)
        ok, line = presit(step, pstate(after, other_active=1))
        expect(f'{step}: another session active means ASK (the lost send may still run)', (not ok) and line.startswith('ASK'), True)
        odd = list(after)
        odd[6] += 1
        ok, line = presit(step, pstate(tuple(odd)))
        expect(f'{step}: ledger_n off by one means ASK', (not ok) and line.startswith('ASK'), True)
        odd = list(after)
        odd[7] = '20991231000000'
        expect(f'{step}: ledger_max different means ASK', presit(step, pstate(tuple(odd)))[1].startswith('ASK'), True)
        odd = list(after)
        odd[2] = not odd[2]
        expect(f'{step}: M2 flipped means ASK', presit(step, pstate(tuple(odd)))[1].startswith('ASK'), True)
        expect(f'{step}: not a state answer means ASK', presit(step, real('pc-ok'))[1].startswith('ASK'), True)
        expect(f'{step}: the answer lost again means ASK', presit(step, pstate(after).replace('kt-sql: HTTP 400\n', ''))[1].startswith('ASK'), True)
    expect('lost: a state belonging to another send is ASK', presit('lost-P6', pstate(S_P10))[1].startswith('ASK'), True)
    expect('lost: unknown step', presit('lost-P4', pstate(S_P3))[0], False)
    expect('lost: P3 not committed says STOP, the lane decides', 'the lane decides' in presit('lost-P3', pstate(S_START))[1], True)
    expect('lost: P5 not committed names the 119 re-apply', '193e4071' in presit('lost-P5', pstate(S_P3))[1], True)
    # the reviewer's note: a PASSED final answer on the NAS is record and ask, never go on
    ok_row = '[{"line": "ok|"}]\nkt-sql: HTTP 200\n'
    for step, name in (('P8', 'final-m2'), ('P13', 'final-4273r')):
        ok, line = presit(step, ok_row)
        expect(f'{step}: a PASSED answer is record-and-ask (exit 1)', (not ok) and line.startswith(f'{step} RECORD AND ASK'), True)
    expect('P8 the real expected answer still goes on', presit('P8', real('s4b-final'))[0], True)

    # ---- item 7 and S2 in the ladder output
    lines, _t, _r = ladder({})
    expect('ladder says the bar is a timing comparison under the file\'s own 25 s limit, not the role\'s 8 s', any('TIMING COMPARISON' in x and '25-second' in x and "NOT under the authenticated role's 8-second limit" in x for x in lines), True)
    expect('ladder says links are in the number', any('links are in the number' in x for x in lines), True)
    expect('links_of: F one third, G all', (links_of('f', 100000), links_of('g', 100000), links_of('f', 20000)) == (33333, 100000, 6666), True)

    # ---- text mutations of the generated SQL (each must turn a static rule red)
    tm = {
        'V1 grow: log-file refusal removed': ('vol-grow-f-t1', 'IF v_n < 20000 AND v_walwhy IS NOT NULL THEN', 'IF false THEN'),
        'V1 grow: log-file refusal removed (G)': ('vol-grow-g', 'IF v_n < 100000 AND v_walwhy IS NOT NULL THEN', 'IF false THEN'),
        'V1 cap comparison inverted': ('vol-grow-f-t2', "(f ->> 'wal_dir_bytes')::numeric > 3221225472", "(f ->> 'wal_dir_bytes')::numeric < 3221225472"),
        'V1 cap moved': ('vol-grow-f-t3', '> 3221225472 THEN', '> 9221225472 THEN'),
        'V1 unknown directory size read as 0 (no refusal on null)': ('vol-grow-g', "IF f ->> 'wal_dir_bytes' IS NULL THEN", "IF false THEN"),
        'V1 failing archiver read as fine': ('vol-state', "ELSIF (f -> 'archiver' ->> 'failing')::boolean IS NOT FALSE THEN", "ELSIF false THEN"),
        'V1 failing archiver: the fact computed as never failing': ('vol-grow-g', "'failing', (a.failed_count > 0 AND", "'failing', (false AND"),
        'V1 inactive slot ignored': ('vol-m-purge', "ELSIF (f ->> 'slots_inactive_holding')::bigint > 0 THEN", "ELSIF false THEN"),
        'V1 slots unknown read as fine': ('vol-m-off-g', "IF f ->> 'slots_inactive_holding' IS NULL THEN", "IF false THEN"),
        'V1 measuring files: refusal removed': ('vol-m-off-f', 'IF w IS NOT NULL THEN RAISE', 'IF false THEN RAISE'),
        'V1 measuring files: purge refusal removed': ('vol-m-purge', 'IF w IS NOT NULL THEN RAISE', 'IF false THEN RAISE'),
        'V1 state: directory read removed': ('vol-state', 'SELECT sum(f.size) INTO wd FROM pg_catalog.pg_ls_waldir() f;', 'SELECT 0 INTO wd;'),
        'V1 archiving on with nothing configured read as fine': ('vol-teardown', "r := array_append(r, 'archiving is on with no archive command or library (every log file is kept)');", "NULL;"),
        'S2 grow: links not written': ('vol-grow-g', 'INSERT INTO public.cloud_message_links (owner_user_id, cloud_message_id, cloud_deal_id, content_hash, linked_at)', 'INSERT INTO public.cloud_message_links_x (owner_user_id, cloud_message_id, cloud_deal_id, content_hash, linked_at)'),
        'S2 grow: links-match rule weakened': ('vol-grow-f-t1', 'IF v_links <> v_n / 3 THEN', 'IF false THEN'),
        'S2 off: links did-work rule weakened': ('vol-m-off-f', 'AND v_links > 0 AND v_links_left = 0', 'AND true'),
        'S2 purge: links did-work rule weakened': ('vol-m-purge', 'AND v_links_left = 0;', 'AND true;'),
        'S2 scan: links count removed': ('vol-m-scan', '/*VOL:scan_links*/', ''),
        'S2 setup: deal removed': ('vol-setup', '/*VOL:deal*/', ''),
        'S2 setup: random ids back': ('vol-setup', "u := md5('fx4271vol-user-' || k)::uuid;", "u := gen_random_uuid();"),
        'S3 teardown: the all-columns scan back in the deleting transaction': ('vol-teardown', '-- indexed checks only.', '-- x = ANY ($1) indexed checks only.'),
        'S3 census: writes': ('vol-census', "RAISE EXCEPTION 'VOL_CENSUS %'", "DELETE FROM public.cloud_deals; RAISE EXCEPTION 'VOL_CENSUS %'"),
        'S3 census: fixed id replaced': ('vol-census', "md5('fx4271vol-org')::uuid", "gen_random_uuid()"),
        'V2 grow: the 1.3 GB cap in the loop removed': ('vol-grow-f-t1', ' <= 1300000000 LOOP', ' <= 13000000000 LOOP'),
        'V2 grow: the 1.3 GB cap before the send moved': ('vol-grow-f-t1', '> 1300000000 THEN', '> 1600000000 THEN'),
    }
    for k, (n, old, new) in tm.items():
        path = f'{REL}/{n}.sql'
        src = OUTS[path]
        if src.count(old) < 1:
            fails.append(f'text mutation anchor absent: {k}')
            continue
        mutated = dict(OUTS)
        mutated[path] = src.replace(old, new, 1)
        expect(f'text mutation red: {k}', bool([b for b in static_problems(mutated) if b.startswith(n)]), True)


def selftest_round3(expect, fails, env, commit_env, tier_set, gok, off):
    """round 3: the real first-send answers, the class rule, dry-run twins, the unbuildable top tier"""

    # ================================================================ round 3 (after the first real sends)
    # ---- REAL shapes (window-nas-vol/run, 2026-12-09, sent from 51720a62e): vol-state, vol-census, vol-setup, and the real 42P01 refusal
    v1 = state_of(real('v01-state'), 'VOL_STATE')
    expect('REAL vol-state: the envelope reads', v1 is not None and v1['wal_facts']['can_ls_waldir'] is True and v1['wal_facts']['is_superuser'] == 'off', True)
    expect('REAL vol-state: state start passes (log files fine, owners false, rows 0, ledger as the hosted layout)', state_check(v1, 'start')[0], True)
    expect('REAL vol-state: report OK', report(real('v01-state'), 'vol-state')[0] == 'OK', True)
    expect('REAL vol-state: the kit refusal is null and the reader finds none', v1['wal_refusal'] is None and wal_refusal(v1['wal_facts']) == [], True)
    expect('REAL vol-state: the log directory 218103808 is under the cap', v1['wal_facts']['wal_dir_bytes'] == 218103808 < WAL_CAP, True)
    expect('REAL vol-state: archive on, command set, healthy: not a refusal', v1['wal_facts']['archive_mode'] == 'on' and v1['wal_facts']['archive_command_set'] is True and archiver_failing(v1['wal_facts']['archiver']) is False, True)
    expect('REAL vol-state mutated: directory unknown refuses', not state_check({**v1, 'wal_facts': {**v1['wal_facts'], 'wal_dir_bytes': None}, 'wal_refusal': 'x'}, 'start')[0], True)
    expect('REAL vol-state mutated: failing archiver refuses', bool(wal_refusal({**v1['wal_facts'], 'archiver': {'failed_count': 2, 'last_failed_time': '2026-12-09T03:00:00+00:00', 'last_archived_time': '2026-12-09T02:00:00+00:00'}})), True)
    expect('REAL vol-state mutated: archive command unreadable refuses, as UNKNOWN (not as "nothing configured")', any('unknown' in x for x in wal_refusal({**v1['wal_facts'], 'archive_command_set': None})), True)
    expect('REAL vol-state mutated: archive library unreadable (command set) refuses', bool(wal_refusal({**v1['wal_facts'], 'archive_library_set': None})), True)
    c1 = state_of(real('v02-census'), 'VOL_CENSUS')
    expect('REAL vol-census: 427 columns, nothing found, the fixed ids as computed here', c1 is not None and c1['columns'] == 427 and c1['refs'] == {} and
           c1['ids'] == {'users': [str(__import__('uuid').UUID(md5('fx4271vol-user-f'))), str(__import__('uuid').UUID(md5('fx4271vol-user-g')))], 'orgs': [str(__import__('uuid').UUID(md5('fx4271vol-org')))]}, True)
    expect('REAL vol-census: report OK', report(real('v02-census'), 'vol-census')[0] == 'OK', True)
    expect('REAL vol-census: a zero baseline is not a before-run that found the fixture', not census_check(real('v02-census'), real('v02-census'))[0], True)
    expect('REAL vol-setup: committed, owners 2 enabled 2 deals 2 rows 0: OK', report(real('v03-setup'), 'vol-setup')[0] == 'OK', True)
    expect('REAL vol-setup mutated: one deal NOT_OK', report(real('v03-setup').replace('\\"deals\\": 2', '\\"deals\\": 1'), 'vol-setup')[0] == 'NOT_OK', True)
    v4 = report(real('v04-grow-refused'), 'vol-grow-g')
    expect('REAL 42P01 grow answer: NOT_OK (not a VOL_REFUSED), nothing committed', v4[0] == 'NOT_OK' and '42P01' in v4[1], True)
    # ---- the class: a static reference to what only 20261209100000 creates, derived from its DDL
    expect('class: the derived list holds the table, a column and a function of the migration', {'cloud_off_purges', 'scope_step_at', 'cloud_off_purge', 'cloud_account_notices'} <= set(NEW_OBJECTS), True)
    expect('class: set_my_cloud_autosave (replaced, not new) is not in the list', 'set_my_cloud_autosave' not in NEW_OBJECTS and 'get_my_cloud_autosave_state' not in NEW_OBJECTS, True)
    old_style = "IF pg_catalog.to_regclass('public.cloud_off_purges') IS NOT NULL AND EXISTS (SELECT 1 FROM public.cloud_off_purges p WHERE p.owner_user_id = v_owner) THEN"
    expect('class: the shape of the first real failure is found', static_new_refs(old_style) == ['cloud_off_purges'], True)
    expect('class: the same name inside a literal (EXECUTE) is not a static reference', static_new_refs("EXECUTE 'SELECT 1 FROM public.cloud_off_purges' INTO n;") == [], True)
    expect('class: a comment is not a static reference', static_new_refs('-- cloud_off_purges exists only later\nSELECT 1;') == [], True)
    expect('class: no file that runs before the migration references it statically',
           all(not static_new_refs(t) for pth, t in OUTS.items() if pth.endswith('.sql') and MIGRATION not in t), True)
    expect('audit: no violation anywhere', audit_report(OUTS)[1] == 0, True)
    # ---- archive settings unreadable (SR delta should-fix)
    expect('archive settings read in an error block (unknown, not a failed file)', "EXCEPTION WHEN OTHERS THEN ac := NULL; al := NULL; cfg_ok := false;" in OUTS[f'{REL}/vol-state.sql'], True)
    # ---- t3 = 85,000 (SR delta ruling a)
    expect('t3 is 85000 rows, 870400000 raw bytes, estimate at least 10 % under the 1.3 GB', TIERS['t3'] == 85000 and f_bytes(85000) == 870_400_000 and sum(disk_estimate(85000)) < 0.9 * KEEP_BYTES, True)
    # ---- dry-run twins: readers (synthetic payloads here; the REAL twin answers are tested in round 4)
    for tn, real_n in DRY_OF.items():
        expect(f'twin {tn}: is a rolled-back file with its own marker', KIND[tn] == 'rolled_back' and MARKER[tn].startswith(DRY_PREFIX), True)
        expect(f'twin {tn}: differs from {real_n} only by the listed substitutions', dry_twin(real_n, VOL_FILES[real_n])[0] == VOL_FILES[tn], True)
    dg = {'owner': 'g', 'target': 100000, 'rows': 5, 'added': 5, 'links': 5, 'links_expected': 5}
    expect('dry grow G: 5 rows and 5 links OK', report(env('VOL_DRY_GROW', dg), 'vol-dry-grow-g')[0] == 'OK', True)
    expect('dry grow G: 4 rows added NOT_OK', report(env('VOL_DRY_GROW', {**dg, 'added': 4}), 'vol-dry-grow-g')[0] == 'NOT_OK', True)
    expect('dry grow G: a link missing NOT_OK', report(env('VOL_DRY_GROW', {**dg, 'links': 4}), 'vol-dry-grow-g')[0] == 'NOT_OK', True)
    expect('dry grow F: 5 rows and 1 link OK', report(env('VOL_DRY_GROW', {**dg, 'owner': 'f', 'target': 20000, 'links': 1, 'links_expected': 1}), 'vol-dry-grow-f-t1')[0] == 'OK', True)
    expect('dry grow F: links as for G NOT_OK', report(env('VOL_DRY_GROW', {**dg, 'owner': 'f', 'target': 20000}), 'vol-dry-grow-f-t1')[0] == 'NOT_OK', True)
    expect('dry grow: the committed envelope (HTTP 200) is NOT_OK: a twin must roll back', report(commit_env('VOL_DRY_GROW', dg), 'vol-dry-grow-g')[0] == 'NOT_OK', True)
    expect('dry grow: refused by the log rule is REFUSED', report(env('VOL_REFUSED', {}).replace('VOL_REFUSED {}', 'VOL_REFUSED log files: x'), 'vol-dry-grow-g')[0] == 'REFUSED', True)
    expect('dry grow: the real 42P01 error is NOT_OK', report(real('v04-grow-refused'), 'vol-dry-grow-g')[0] == 'NOT_OK', True)
    ds = {'owners': 2, 'enabled': 2, 'deals': 2, 'rows': 0}
    expect('dry setup OK', report(env('VOL_DRY_SETUP', ds), 'vol-dry-setup')[0] == 'OK', True)
    expect('dry setup one deal NOT_OK', report(env('VOL_DRY_SETUP', {**ds, 'deals': 1}), 'vol-dry-setup')[0] == 'NOT_OK', True)
    dt = {'phase': 2, 'deleted': 0, 'deals_removed': 2, 'owners_removed': 2, 'organizations_removed': 1, 'remaining': 0}
    expect('dry teardown phase 2 OK', report(env('VOL_DRY_TEARDOWN', dt), 'vol-dry-teardown')[0] == 'OK', True)
    expect('dry teardown phase 2 with a deal missing NOT_OK', report(env('VOL_DRY_TEARDOWN', {**dt, 'deals_removed': 1}), 'vol-dry-teardown')[0] == 'NOT_OK', True)
    expect('dry teardown phase 1 OK', report(env('VOL_DRY_TEARDOWN', {'phase': 1, 'deleted': 5, 'rows_left': 10}), 'vol-dry-teardown')[0] == 'OK', True)
    expect('dry shrink OK', report(env('VOL_DRY_SHRINK', {'target': 10000, 'deleted': 0, 'above_target': 0, 'done': True}), 'vol-dry-shrink-f-th')[0] == 'OK', True)
    expect('dry shrink without its answer fields NOT_OK', report(env('VOL_DRY_SHRINK', {'target': 10000}), 'vol-dry-shrink-f-th')[0] == 'NOT_OK', True)

    # ---- ladder: a tier the 1.3 GB cap does not let be built (SR delta ruling b)
    refused = env('VOL_REFUSED', {}).replace('VOL_REFUSED {}', 'VOL_REFUSED the fixture tables total 1299000000 bytes, above the cap 1300000000')
    two = {**tier_set('t1', 800, 300), **tier_set('t2', 1700, 300), **gok}
    st2 = (f_bytes(TIERS['t2']) + TIERS['t2'] * 4) // 2
    lines, thr, rc = ladder({**two, ('t3', 'grow-1'): refused})
    expect('ladder: t3 refused by the cap: FINAL at t2, THRESHOLD = t2 stored / 2', thr == st2 and rc == 0 and any('not buildable' in x for x in lines), True)
    stopped = commit_env('VOL_GROW', {'owner': 'f', 'target': TIERS['t3'], 'rows': 60000, 'added': 20000, 'done': False, 'ms': 9000, 'fixture_bytes': KEEP_BYTES + 1000, 'keep_cap': KEEP_BYTES, 'sizes': {}})
    lines, thr, rc = ladder({**two, ('t3', 'grow-1'): stopped})
    expect('ladder: t3 stopped at the cap (done false, fixture over the cap): FINAL at t2', thr == st2 and rc == 0, True)
    notcap = commit_env('VOL_GROW', {'owner': 'f', 'target': TIERS['t3'], 'rows': 60000, 'added': 20000, 'done': False, 'ms': 9000, 'fixture_bytes': KEEP_BYTES - 5, 'keep_cap': KEEP_BYTES, 'sizes': {}})
    lines, thr, rc = ladder({**two, ('t3', 'grow-1'): notcap})
    expect('ladder: t3 not done but under the cap is simply unfinished: provisional', thr is None and rc == 1, True)
    logref = env('VOL_REFUSED', {}).replace('VOL_REFUSED {}', 'VOL_REFUSED log files: log directory size unknown (not readable by this role)')
    lines, thr, rc = ladder({**two, ('t3', 'grow-1'): logref})
    expect('ladder: t3 refused for log files is a problem, not "not buildable": no THRESHOLD', thr is None and rc == 1, True)
    lines, thr, rc = ladder({**tier_set('t1', 800, 300), **gok, ('t3', 'grow-1'): refused})
    expect('ladder: t3 unbuildable while t2 is not measured: not final (grow t2 next)', thr is None and rc == 1 and any('grow to t2' in x for x in lines), True)
    lines, thr, rc = ladder({**tier_set('t1', 800, 300), **gok, ('t2', 'grow-1'): refused})
    expect('ladder: t2 refused by the cap while t1 passed: FINAL at t1', thr == (f_bytes(TIERS['t1']) + TIERS['t1'] * 4) // 2 and rc == 0, True)


def selftest_round4(expect, fails, env, commit_env, tier_set, gok, off):
    """round 4: the saved answers of the build and the four measures (REAL), the final-migration kit, the G batched measure, the final post-check CLI"""
    import copy
    R = real
    # ---- REAL answers of the build, the state and the dry runs with rows present
    for key, name in (('n-t1-grow-2', 'vol-grow-f-t1'), ('n-t3-grow-1', 'vol-grow-f-t3'), ('n-t3-grow-4', 'vol-grow-f-t3'), ('n-v05-grow-g-3', 'vol-grow-g')):
        v, line, p = report(R(key), name)
        expect(f'REAL {key}: committed OK, rows and links as planned', v == 'OK' and p['links'] == p['links_expected'], True)
    expect('REAL t3-grow-4: done, 85000 rows, 28333 links, 870672000 stored bytes', report(R('n-t3-grow-4'), 'vol-grow-f-t3')[2]['done'] is True and report(R('n-t3-grow-4'), 'vol-grow-f-t3')[2]['stored'] == 870672000, True)
    expect('REAL t3-grow-1: not done (time box), still OK', report(R('n-t3-grow-1'), 'vol-grow-f-t3')[2]['done'] is False, True)
    for key in ('n-v07-state-built-t1', 'n-v-state-built-t3'):
        expect(f'REAL {key}: state (built) OK', report(R(key), 'vol-state')[0] == 'OK', True)
    sb3 = state_of(R('n-v-state-built-t3'), 'VOL_STATE')
    expect('REAL state at t3: F 85000 rows / 28333 links, G 100000 rows / 100000 links, one deal each', (sb3['rows'], sb3['links'], sb3['deals']) == ({'f': 85000, 'g': 100000}, {'f': 28333, 'g': 100000}, {'f': 1, 'g': 1}), True)
    expect('REAL dry teardown with rows (phase 1): OK', report(R('n-v06-dry-teardown-g'), 'vol-dry-teardown')[0] == 'OK', True)
    expect('REAL dry teardown F and G rows (phase 1): OK', report(R('n-v10-dry-teardown-fg'), 'vol-dry-teardown')[0] == 'OK', True)
    expect('REAL dry shrink with rows above target: OK', report(R('n-v08-dry-shrink-th'), 'vol-dry-shrink-f-th')[0] == 'OK', True)
    expect('REAL dry grow with 20,000 rows present: 5 added, links as planned: OK', report(R('n-v09-dry-grow-t2'), 'vol-dry-grow-f-t2')[0] == 'OK', True)
    # round 4 sent the twins against the BUILT fixture (window-nas-vol2): a grow twin at its target adds nothing and says so
    expect('REAL dry grow G at its target (100000 rows): nothing to add, links 100000 of 100000: OK', report(R('n-a03-dry-grow-g'), 'vol-dry-grow-g')[0] == 'OK', True)
    expect('REAL dry grow F t3 at its target (85000 rows): OK', report(R('n-a06-dry-grow-f-t3'), 'vol-dry-grow-f-t3')[0] == 'OK', True)
    expect('a dry grow that added nothing BELOW its target is NOT_OK (it did no work)', report(R('n-a03-dry-grow-g').replace('\\"rows\\": 100000', '\\"rows\\": 90000').replace('\\"done\\": true', '\\"done\\": false'), 'vol-dry-grow-g')[0] == 'NOT_OK', True)
    ca = state_of(R('n-a02-census'), 'VOL_CENSUS')
    expect('REAL census with the fixture present: 427 columns, 13 referencing columns, 185000 message rows, 345 ms', ca is not None and ca['columns'] == 427 and len(ca['refs']) == 13 and ca['refs']['public.cloud_messages.owner_user_id'] == 185000, True)
    after_empty = env('VOL_CENSUS', {**ca, 'refs': {}, 'owners_by_email': 0, 'orgs_by_slug': 0})
    expect('REAL census before + an empty after: PROVEN EMPTY (the before found the fixture)', census_check(R('n-a02-census'), after_empty)[0], True)
    expect('REAL census before + the same fixture still there after: STOP', not census_check(R('n-a02-census'), R('n-a02-census'))[0], True)
    # ---- the ladder on the REAL answers of the build and the measures (the lane's sitting of 2026-12-09)
    A = {('t1', 'scan'): R('n-t1-scan'), ('t2', 'scan'): R('n-t2-scan'), ('t3', 'scan'): R('n-t3-scan'), ('t1', 'off-f'): R('n-t1-off-f'), ('t2', 'off-f'): R('n-t2-off-f'),
         ('t3', 'off-f'): R('n-t3-off-f'), ('t1', 'off-g'): R('n-t1-off-g'), ('t1', 'purge'): R('n-t1-purge'), ('t2', 'purge'): R('n-t2-purge'), ('t3', 'purge'): R('n-t3-purge'),
         ('t1', 'grow-1'): R('n-t1-grow-2'), ('t3', 'grow-1'): R('n-t3-grow-4')}
    lines, thr, rc = ladder(A)
    st2 = state_of(R('n-t2-scan'), 'VOL_M_SCAN')['owners']['f']['stored']
    expect('REAL ladder: THRESHOLD = t2 stored / 2 = the 204,864,000 PR-1 carries, final (t3 measured over budget)', thr == st2 // 2 == THRESHOLD_BYTES_PR1 and rc == 0, True)
    expect('REAL ladder: the table has the WAL columns', any('off WAL MB' in x for x in lines) and any(x.startswith('t3 |') and '| 905.8 |' in x for x in lines), True)
    wl = [x for x in lines if x.startswith('log written by the whole-tier turn-off')]
    expect('REAL ladder: t1 is flagged as measured in the cycle of its build (few full-page images), t2 and t3 as paid', bool(wl) and 't1 0.04 (few full-page images' in wl[0] and 't3 1.09 (paid full-page images)' in wl[0], True)
    expect('REAL ladder: G first measure 3081 ms is shown with the migration row threshold and the extrapolation', any('FIRST measure at t1: 3081 ms' in x for x in lines) and any(str(THRESHOLD_ROWS_PR1) in x and 'EXTRAPOLATION' in x for x in lines), True)
    expect('REAL ladder: no re-measure of G yet is said, and it is not a blocker', any('no re-measure of G yet' in x for x in lines), True)
    expect('REAL ladder: the stated bar is the timing comparison note', any('TIMING COMPARISON' in x for x in lines), True)
    # ---- G re-measure (SR delta 4 point 3)
    gre = lambda ms, wal=18_000_000: env('VOL_M_OFF', {**off, 'owner': 'g', 'rows': G_ROWS, 'links': G_ROWS, 'ms': ms, 'wal_bytes': wal})
    lines, thr, rc = ladder({**A, ('t3', 'off-g-re'): gre(4000, 300_000_000)})
    expect('re-measure within 4,500 ms: both are shown, the row threshold stands, still final', any('RE-MEASURE' in x and '4000 ms' in x for x in lines) and any('threshold ' + str(THRESHOLD_ROWS_PR1) + ' stands' in x for x in lines) and rc == 0, True)
    lines, thr, rc = ladder({**A, ('t3', 'off-g-re'): gre(6000, 300_000_000)})
    expect('re-measure over 4,500 ms: the proportional row threshold is printed and the ladder is not final', any(f'{THRESHOLD_ROWS_PR1} x 4500 / 6000 = {THRESHOLD_ROWS_PR1 * 4500 // 6000}' in x for x in lines) and thr is None and rc == 1, True)
    lines, thr, rc = ladder({**A, ('t3', 'off-g-re'): gre(4501)})
    expect('re-measure at 4,501 ms is over the limit (boundary)', thr is None and rc == 1, True)
    lines, thr, rc = ladder({**A, ('t3', 'off-g-re'): gre(4500)})
    expect('re-measure at exactly 4,500 ms is within it (boundary)', thr is not None and rc == 0, True)
    lines, thr, rc = ladder({**A, ('t3', 'off-g-re'): gre(3000), ('t3', 'off-g-re2'): gre(5000)})
    expect('two re-measures: both are reported, the LAST decides', sum('RE-MEASURE' in x for x in lines) == 2 and thr is None, True)
    lines, thr, rc = ladder({**A, ('t3', 'off-g-re'): real('cancel')})
    expect('a re-measure cancelled at the statement bound is over every limit', thr is None and rc == 1, True)
    # ---- the G batched measure (shape ASSUMED: it had not been sent when this was written)
    pg = {'measured': True, 'why': None, 'rows': G_ROWS, 'files': 0, 'stored': 40_400_000, 'links': G_ROWS, 'deals': 1, 'scan_ms': 30, 'off_batched_ms': 700, 'off_wal_bytes': 20_000_000,
          'links_left': 0, 'deals_left': 0, 'messages_after_off': G_ROWS, 'owed': True, 'purge_ms': 900, 'purge_state': 'more', 'purge_rows': 5000, 'purge_bytes': 2_000_000, 'purge_wal_bytes': 8_000_000}
    lines, thr, rc = ladder({**A, ('t3', 'purge-g'): env('VOL_M_PURGE_G', pg)})
    expect('purge-g 700 ms: rule (a), the per-link rate, the links that fit 8000 ms and the F point are printed, labelled an extrapolation',
           any('RULE (a)' in x for x in lines) and any('7.0 us a link' in x and 'EXTRAPOLATION' in x and '1142857 links' in x for x in lines) and any('F at t3: 158 ms with 28333 links' in x for x in lines), True)
    lines, thr, rc = ladder({**A, ('t3', 'purge-g'): env('VOL_M_PURGE_G', {**pg, 'off_batched_ms': 1501})})
    expect('purge-g 1501 ms: rule (b), the links must be deferred', any('RULE (b)' in x for x in lines), True)
    lines, thr, rc = ladder({**A, ('t3', 'purge-g'): env('VOL_M_PURGE_G', {**pg, 'off_batched_ms': 1500})})
    expect('purge-g exactly 1500 ms: rule (a) (boundary)', any('RULE (a)' in x for x in lines), True)
    expect('purge-g did nothing: NOT_MEASURED', report(env('VOL_M_PURGE_G', {**pg, 'measured': False, 'why': 'messages deleted in the batched turn-off'}), 'vol-m-purge-g')[0] == 'NOT_MEASURED', True)
    expect('purge-g with another owner\'s numbers is not used', ladder({**A, ('t3', 'purge-g'): env('VOL_M_PURGE_G', {**pg, 'links': 5})})[1] is None, True)
    expect('purge-g cancelled at the bound: a problem, no THRESHOLD', ladder({**A, ('t3', 'purge-g'): real('cancel')})[1] is None, True)
    # ---- the final post-check reader on the REAL saved answers (window-nas-presit/run: p8-final-m2.out = k5/nas/s4b-final.out, md5 29fe2675; p13-final-4273r.out)
    for nm, key in (('final-m2', 's4b-final'), ('final-4273r', 'n-p13-final-4273r')):
        expect(f'final reader: the REAL {nm} answer is AS EXPECTED', final_check(R(key), nm)[0], True)
    s3a1 = R('s4b-final').replace('POSTCHECK final-m2 FAILED', 'POSTCHECK final-s3a1 FAILED')
    expect('final reader: final-s3a1 (DERIVED from the real answer by its name: no real answer of it exists yet) is AS EXPECTED', final_check(s3a1, 'final-s3a1')[0], True)
    expect('final reader: a name that is not the answer\'s STOP', not final_check(s3a1, 'final-m2')[0], True)
    mu = {'a cron job missing': s3a1.replace(' | cron job mcp-unused-client-prune: want 53 3 * * * | SELECT public._mcp_prune_unused_clients() | postgres | active | this database, got 53 3 * * * | SELECT public._mcp_prune_unused_clients() | postgres | inactive | this database', ''),
          'extra difference': s3a1.replace(' || REPORT ONLY', ' | ledger row 20261209100000: want true, got false || REPORT ONLY'),
          'report only changed': s3a1.replace('TRIGGER,TRUNCATE,UPDATE', 'TRIGGER,UPDATE'),
          'a job active': s3a1.replace('postgres | inactive | this database | cron job cloud-todo-purge', 'postgres | active | this database | cron job cloud-todo-purge'),
          'truncated': s3a1[:len(s3a1) // 2]}
    for k, raw in mu.items():
        assert raw != s3a1, k
        expect(f'final reader: mutation STOP: {k}', not final_check(raw, 'final-s3a1')[0], True)
    expect('final reader: the PASSED shape is RECORD AND ASK, exit 1', (lambda r: (not r[0]) and r[1].startswith('RECORD AND ASK final-s3a1'))(final_check('[{"line": "ok|"}]\nkt-sql: HTTP 200\n', 'final-s3a1')), True)
    # ---- space: archived count x 16 MB, and the no-op archive command
    sA = {**state_of(R('n-v07-state-built-t1'), 'VOL_STATE'), 'rows': {'f': 0, 'g': 0}, 'owners': {'f': False, 'g': False}, 'archiver_counts': {'archived_count': 3, 'failed_count': 0}}
    sB = {**sA, 'archiver_counts': {'archived_count': 13, 'failed_count': 0}}
    ok, lines = space_report(env('VOL_STATE', sA), env('VOL_STATE', sA), env('VOL_STATE', sB))
    expect('space: archived 10 files = 160 MB, and the no-op archive command is said', any('10 (archived_count 3 -> 13) x 16 MB = 160 MB' in x for x in lines) and any('no-op' in x and 'v01b-archive-kind.out' in x for x in lines), True)
    ok, lines = space_report(R('v01-state'), R('v01-state'), R('v01-state'))
    expect('space: the real start answer carries no archived_count: said, with the no-op note', any('archived_count: not in these state answers' in x for x in lines) and any('no-op' in x for x in lines), True)
    kinds = state_of(R('n-v01b-archive-kind'), 'ARCHIVE_KIND') if False else None
    expect('the lane\'s read of the archive kind is the transcribed real answer (a no-op, 9 characters)', 'ARCHIVE_KIND noop len=9 archived_count=3' in R('n-v01b-archive-kind'), True)
    # ---- text mutations of the final-migration kit
    tm = {
        'R4 in-call: the rows threshold not at maximum': ('vol-m-off-f', 'SELECT 9223372036854775807::bigint  /*VOL: in-call path in this call*/\n$f$;\nDO $volthr$', 'SELECT 1::bigint  /*VOL: in-call path in this call*/\n$f$;\nDO $volthr$'),
        'R4 in-call G: the md5 check removed': ('vol-m-off-g', '/*VOL:thr_check*/', ''),
        'R4 purge: the rows override removed': ('vol-m-purge', 'SELECT 9223372036854775807::bigint  /*VOL: row term out of this measure*/', 'SELECT 5::bigint  /*VOL: row term out of this measure*/'),
        'R4 purge-g: the row threshold not 0': ('vol-m-purge-g', 'SELECT 0::bigint  /*VOL: batched path by the row term in this call*/', 'SELECT 9::bigint  /*VOL: batched path by the row term in this call*/'),
        'R4 purge-g: the byte threshold not at maximum': ('vol-m-purge-g', 'SELECT 9223372036854775807::bigint  /*VOL: batched path by the row term in this call*/', 'SELECT 1000::bigint  /*VOL: batched path by the row term in this call*/'),
        'R4 purge-g: links did-work rule weakened': ('vol-m-purge-g', 'AND v_links > 0 AND v_links_left = 0 AND v_deals > 0 AND v_deals_left = 0', 'AND true'),
        'R4 purge-g: messages-still-there rule removed': ('vol-m-purge-g', 'v_msgs_after = v_rows AND ', ''),
        'R4 purge-g: the log-file guard removed': ('vol-m-purge-g', 'IF w IS NOT NULL THEN RAISE', 'IF false THEN RAISE'),
        'R4 off-f: a static reference before the embedded migration': ('vol-m-off-f', 'DO $volwal$', 'SELECT 1 FROM public.cloud_off_purges;\nDO $volwal$'),
    }
    for k, (n, old, new) in tm.items():
        path = f'{REL}/{n}.sql'
        src = OUTS[path]
        if src.count(old) < 1:
            fails.append(f'text mutation anchor absent: {k}')
            continue
        mutated = dict(OUTS)
        mutated[path] = src.replace(old, new, 1)
        expect(f'text mutation red: {k}', bool([b for b in static_problems(mutated) if b.startswith(n)]), True)


def selftest(green_ok=False):
    """-> (failed case names, number of cases run). A run of zero cases is a failure, not a pass."""
    fails = []
    count = [0]

    def expect(name, got_ok, want_ok):
        count[0] += 1
        if green_ok:
            want_ok = True     # the control: every case must now pass, so every expected red is reported
        if bool(got_ok) != bool(want_ok):
            fails.append(name)

    # 0. the transcriptions are byte-exact copies of the saved answers
    for k, (t, h) in REAL.items():
        expect(f'transcription {k}', md5(t) == h, True)
    # 1. the transport reader on every real answer
    for k in REAL:
        expect(f'transport {k}', transport(real(k))[0] in ('ok', 'error'), True)
    expect('transport cancel is 57014', transport(real('cancel'))[1][0] == '57014', True)
    trunc = real('s4b-final')[:300]
    expect('transport truncated is lost', transport(trunc)[0] == 'lost', True)
    # 2. the final post-check checker on the real final-m2 answer, then answer mutations (each must STOP)
    s4b = real('s4b-final')
    expect('final-m2 real answer: AS EXPECTED', final_check(s4b, 'final-m2')[0], True)
    derived = s4b.replace('POSTCHECK final-m2 FAILED', 'POSTCHECK final-4273r FAILED')
    expect('final-4273r derived answer (name only): AS EXPECTED', final_check(derived, 'final-4273r')[0], True)
    first_must = 'cron job cloud-blob-erase: want'
    n4msg = json.loads(real('pc-fail').split('\nkt-sql:')[0])['message']
    md5_line = re.search(r'FAILED: (function [^|]*?) \|', n4msg).group(1)
    muts = {
        'missing table': s4b.replace(first_must, 'relation cloud_message_files kind: want r, got (null) | ' + first_must),
        'extra difference': s4b.replace(' || REPORT ONLY', ' | ledger row 20261207100000: want true, got false || REPORT ONLY'),
        'wrong md5': s4b.replace(first_must, md5_line + ' | ' + first_must),
        'truncated answer': s4b[:len(s4b) // 2],
        'error answer': real('cancel'),
        'a cron job missing': s4b.replace(re.search(r'cron job mcp-unused-client-prune: [^|]*(?: \| [^|]*){8}', s4b).group(0) + ' ', '', 1) if False else
            s4b.replace(' | cron job mcp-unused-client-prune: want 53 3 * * * | SELECT public._mcp_prune_unused_clients() | postgres | active | this database, got 53 3 * * * | SELECT public._mcp_prune_unused_clients() | postgres | inactive | this database', ''),
        'report-only changed': s4b.replace('TRIGGER,TRUNCATE,UPDATE', 'TRIGGER,UPDATE'),
        'a cron job active elsewhere': s4b.replace('postgres | inactive | this database | cron job cloud-todo-purge', 'postgres | inactive | database other | cron job cloud-todo-purge'),
        'HTTP 200 not ok': '[{"line": "nok|"}]\nkt-sql: HTTP 200\n',
    }
    for k, raw in muts.items():
        assert raw != s4b, k
        expect(f'final mutation STOP: {k}', final_check(raw, 'final-m2')[0], False)
    expect('final read under the other name STOP', final_check(s4b, 'final-4273r')[0], False)
    expect('final real per-version fail answer STOP', final_check(real('pc-fail'), 'final-m2')[0], False)
    # 3. fingerprint, columns, tags, per-version post-check on real answers
    expect('P1 real start reference PASS', presit('P1', real('c8-fp'))[0], True)
    expect('P1 on the K5 4c answer STOP', presit('P1', real('s4c-fp'))[0], False)
    expect('P9 on the K5 4c answer PASS', presit('P9', real('s4c-fp'))[0], True)
    expect('P9 col_md5 changed PASS', presit('P9', real('s4c-fp').replace('col_md5=eaeb9f12', 'col_md5=0aeb9f12'))[0], True)
    expect('P9 fn_md5 changed STOP', presit('P9', real('s4c-fp').replace('fn_md5=7846be9b', 'fn_md5=0846be9b'))[0], False)
    expect('P9 on the start reference STOP', presit('P9', real('c8-fp'))[0], False)
    p14 = real('s4c-fp').replace('fn_md5=7846be9b', 'fn_md5=1846be9b').replace('ledger_n=230', 'ledger_n=231').replace('ledger_max=20261203110000', 'ledger_max=20261207100000')
    expect('P14 derived (fn body, ledger) BASELINE', presit('P14', p14)[0], True)
    expect('P14 on the K5 4c answer STOP (no 20261207100000)', presit('P14', real('s4c-fp'))[0], False)
    expect('P14 index changed STOP', presit('P14', p14.replace('idx_md5=c028dfd4', 'idx_md5=0028dfd4'))[0], False)
    expect('P2 real start columns PASS', presit('P2', real('c9-cols'))[0], True)
    expect('P2 a row losing a value STOP', presit('P2', real('c9-cols').replace('losing_submission_checklist_items=0', 'losing_submission_checklist_items=1'))[0], False)
    expect('P2 columns changed STOP', presit('P2', real('c9-cols').replace('colnp_n=1562', 'colnp_n=1563'))[0], False)
    expect('P2 not a cols answer STOP', presit('P2', real('c8-fp'))[0], False)
    for step, key in (('P3', 's2-119-rb'), ('P5', 's3a-m1'), ('P6', 's3b-m2'), ('P7', 's4a-119')):
        expect(f'{step} real tags PASS', presit(step, real(key))[0], True)
        expect(f'{step} a tag dropped STOP', presit(step, real(key).replace('{"line": "DO"}, ', '', 1))[0], False)
        expect(f'{step} an error answer STOP', presit(step, real('pc-fail'))[0], False)
        expect(f'{step} lost answer STOP', presit(step, real(key).replace('kt-sql: HTTP 200\n', ''))[0], False)
    expect('P3 with the M1 apply answer STOP', presit('P3', real('s3a-m1'))[0], False)
    expect('P12 real ok PASS', presit('P12', real('pc-ok'))[0], True)
    expect('P12 real failure STOP', presit('P12', real('pc-fail'))[0], False)
    tags1207 = '[' + ', '.join(json.dumps({'line': t}) for t in TAGS_1207) + ']\nkt-sql: HTTP 200\n'
    expect('P10 derived tags PASS', presit('P10', tags1207)[0], True)
    expect('P10 committed with other tags: RECORD, go on', presit('P10', real('s4a-119'))[0] and presit('P10', real('s4a-119'))[1].startswith('RECORD P10'), True)
    expect('P10 an error answer STOP', presit('P10', real('pc-fail'))[0], False)
    expect('P10 lost answer STOP', presit('P10', tags1207.replace('kt-sql: HTTP 200\n', ''))[0], False)
    expect('fpcmp real start vs K5 end-of-run (equal) skipped PASS', fpcmp(real('c8-fp'), real('c8-fp'), 'skipped')[0], True)
    expect('fpcmp start vs 4c rehearsal STOP', fpcmp(real('c8-fp'), real('s4c-fp'), 'rehearsal')[0], False)
    expect('fpcmp col-only change rehearsal PASS', fpcmp(real('c8-fp'), real('c8-fp').replace('col_md5=94b33dd9', 'col_md5=04b33dd9'), 'rehearsal')[0], True)
    expect('fpcmp col-only change skipped STOP', fpcmp(real('c8-fp'), real('c8-fp').replace('col_md5=94b33dd9', 'col_md5=04b33dd9'), 'skipped')[0], False)
    expect('colscmp real equal PASS', colscmp(real('c9-cols'), real('c9-cols'))[0], True)
    expect('colscmp changed STOP', colscmp(real('c9-cols'), real('c9-cols').replace('colnp_md5=7e9154ac', 'colnp_md5=0e9154ac'))[0], False)
    # 4. the state reader on the real RAISE envelope (payload replaced: the shape is real, the payload UNPROVEN)
    r0msg = json.loads(real('r0-envelope').split('\nkt-sql:')[0])['message']
    r0payload = r0msg[r0msg.index('R0-ANSWER '):r0msg.index('\nCONTEXT:')]

    def env(marker, payload):
        return json.dumps({'message': r0msg.replace(r0payload, marker + ' ' + json.dumps(payload))}) + '\nkt-sql: HTTP 400\n'
    p4 = {'ledger': {'20261119100000': False, '20261203100000': False, '20261203110000': False, '20261207100000': False,
                     '20261209100000': False, '20261209110000': False}, 'ledger_n': 227, 'ledger_max': '20261123180000', 'other_active': 0}
    expect('P4 state PASS', presit('P4', env('PRESIT_STATE', p4))[0], True)
    expect('P4 rollback not committed STOP', presit('P4', env('PRESIT_STATE', {**p4, 'ledger': {**p4['ledger'], '20261119100000': True}}))[0], False)
    p11 = {'ledger': {**{v: True for v in p4['ledger']}, '20261209100000': False, '20261209110000': False}, 'ledger_n': 231,
           'ledger_max': '20261207100000', 'apply_op': '578937ce684aca20cc9c7d6d6c4bd71c', 'tables': {'cloud_messages': True},
           'message_files': 0, 'other_active': 0}
    expect('P11 state PASS', presit('P11', env('PRESIT_STATE', p11))[0], True)
    expect('P11 old todo-op body STOP', presit('P11', env('PRESIT_STATE', {**p11, 'apply_op': '5b0df6658b9681c281bc64fd8fbc7846'}))[0], False)
    expect('P11 file rows present STOP', presit('P11', env('PRESIT_STATE', {**p11, 'message_files': 1}))[0], False)
    expect('P11 other session active STOP', presit('P11', env('PRESIT_STATE', {**p11, 'other_active': 1}))[0], False)
    # 5. the volume readers: commits on the real committed envelope, stages on the real RAISE envelope, the real cancel
    w2 = real('commit-envelope')

    def commit_env(marker, payload):
        rows = json.loads(w2.split('\nkt-sql:')[0])
        rows[-1] = {'line': marker + ' ' + json.dumps(payload)}
        return json.dumps(rows) + '\nkt-sql: HTTP 200\n'
    g = {'owner': 'f', 'target': 20000, 'rows': 2500, 'added': 2500, 'stored': 25600000, 'done': False, 'ms': 9000, 'sizes': {}}
    expect('grow OK', report(commit_env('VOL_GROW', g), 'vol-grow-f-t1')[0] == 'OK', True)
    expect('grow over the time budget OVER', report(commit_env('VOL_GROW', {**g, 'ms': 16000}), 'vol-grow-f-t1')[0] == 'OVER', True)
    expect('grow refused (no commit)', report(env('VOL_REFUSED', {}).replace('VOL_REFUSED {}', 'VOL_REFUSED cloud_messages total size 1 exceeds the cap'), 'vol-grow-f-t1')[0] == 'REFUSED', True)
    expect('grow without its result row NOT_OK', report(w2, 'vol-grow-f-t1')[0] == 'NOT_OK', True)
    expect('grow lost LOST', report(commit_env('VOL_GROW', g).replace('kt-sql: HTTP 200\n', ''), 'vol-grow-f-t1')[0] == 'LOST', True)
    off = {'owner': 'f', 'measured': True, 'why': None, 'ms': 2100, 'rows': 20000, 'stored': 204900000}
    expect('m-off OK', report(env('VOL_M_OFF', off), 'vol-m-off-f')[0] == 'OK', True)
    expect('m-off did nothing NOT_MEASURED', report(env('VOL_M_OFF', {**off, 'measured': False, 'why': 'turn-off answered ERR 42501'}), 'vol-m-off-f')[0] == 'NOT_MEASURED', True)
    expect('m-off cancelled OVER', report(real('cancel'), 'vol-m-off-f')[0] == 'OVER', True)
    expect('m-off HTTP 200 NOT_OK', report(w2, 'vol-m-off-f')[0] == 'NOT_OK', True)
    expect('m-off another marker NOT_OK', report(env('VOL_M_SCAN', off), 'vol-m-off-f')[0] == 'NOT_OK', True)
    # 6. the ladder on synthetic answers (shape real, numbers invented for the arithmetic only)
    def tier_set(t, off_ms, purge_ms, stored=None, links=None):
        rows = TIERS[t]
        st = stored if stored is not None else f_bytes(rows) + rows * 4
        sc = {'owners': {'f': {'rows': rows, 'links': links_of('f', rows) if links is None else links, 'stored': st, 'raw': f_bytes(rows), 'ms_count': 5, 'ms_pg_column_size': 40, 'ms_octet_length': 45},
                         'g': {'rows': G_ROWS, 'links': G_ROWS}}}
        return {(t, 'scan'): env('VOL_M_SCAN', sc),
                (t, 'off-f'): real('cancel') if off_ms is None else env('VOL_M_OFF', {**off, 'rows': rows, 'links': links_of('f', rows) if links is None else links, 'ms': off_ms}),
                (t, 'purge'): env('VOL_M_PURGE', {'measured': True, 'rows': rows, 'stored': st, 'purge_ms': purge_ms, 'purge_rows': 5000, 'purge_bytes': 1,
                                                  'links_left_after_turn_off': 0})}
    gok = {('t1', 'off-g'): env('VOL_M_OFF', {**off, 'owner': 'g', 'rows': G_ROWS, 'links': G_ROWS, 'ms': 900})}
    a = {**tier_set('t1', 800, 300), **tier_set('t2', 1700, 300), **tier_set('t3', 4200, 300), **gok}
    _l, thr, rc = ladder(a)
    expect('ladder pass, pass, over -> THRESHOLD = t2 stored / 2', thr == (f_bytes(40000) + 40000 * 4) // 2 and rc == 0, True)
    _l, thr, rc = ladder({**tier_set('t1', 800, 300), **tier_set('t2', None, 300), **gok})
    expect('ladder t2 cancelled -> THRESHOLD = t1 / 2', thr == (f_bytes(20000) + 20000 * 4) // 2, True)
    lines, thr, rc = ladder({**tier_set('t1', 5000, 300), **gok})
    expect('ladder t1 over -> no THRESHOLD, shrink to th', thr is None and any('shrink to th' in x for x in lines), True)
    lines, thr, rc = ladder({**tier_set('t1', 5000, 300), **tier_set('th', 2000, 300), **gok})
    expect('ladder t1 over, th pass -> THRESHOLD = th / 2', thr == (f_bytes(10000) + 10000 * 4) // 2, True)
    lines, thr, rc = ladder({**tier_set('t1', 800, 4000), **gok})
    expect('ladder purge over budget fails the tier', thr is None, True)
    lines, thr, rc = ladder({**tier_set('t1', 5000, 300), **tier_set('t2', 900, 300), **gok})
    expect('ladder not monotone flagged, larger tier not used', rc == 1 and thr is None, True)
    lines, thr, rc = ladder({**tier_set('t1', 800, 300), ('t1', 'off-g'): env('VOL_M_OFF', {**off, 'owner': 'g', 'rows': G_ROWS, 'links': G_ROWS, 'ms': 6000})})
    expect('ladder G over budget: the migration row threshold caps it (extrapolation line), not a blocker', any('caps an owner' in x and 'EXTRAPOLATION' in x for x in lines), True)
    lines, thr, rc = ladder({**a, ('t2', 'off-f'): env('VOL_M_OFF', {**off, 'rows': 20000, 'links': 6666, 'ms': 800})})
    expect('ladder an off answer of another tier: not used, no final THRESHOLD', thr is None and rc == 1 and any('not tier t2' in x for x in lines), True)
    _l, thr, rc = ladder({k: v for k, v in a.items() if k[1] != 'off-g'})
    expect('ladder owner G not measured: provisional', thr is None and rc == 1, True)
    lines, thr, rc = ladder({**tier_set('t1', 800, 300), **gok})
    expect('ladder unfinished (t2 not measured): provisional, next grow t2', thr is None and rc == 1 and any('grow to t2' in x for x in lines), True)
    lines, thr, rc = ladder({**tier_set('t1', 5000, 300), ('th', 'scan'): tier_set('th', 1, 1)[('th', 'scan')], ('tq', 'scan'): tier_set('tq', 1, 1)[('tq', 'scan')], **gok})
    expect('ladder both down tiers incomplete: no crash, no THRESHOLD', thr is None and rc == 1, True)
    lines, thr, rc = ladder({**a, ('t1', 'off-g'): env('VOL_M_OFF', {**off, 'owner': 'g', 'rows': G_ROWS, 'links': G_ROWS, 'ms': 6000})})
    expect('ladder G over budget: the byte threshold is still final (the row threshold lives in the migration)', thr is not None and rc == 0, True)
    gr = commit_env('VOL_GROW', {**g, 'target': 20000, 'rows': 20000, 'done': True, 'ms': 8000})
    lines, thr, rc = ladder({**a, ('t1', 'grow-1'): gr, ('t1', 'grow-2'): gr})
    expect('ladder counts the commits of a tier', any(x.startswith('t1 |') and '| 2 | PASS' in x for x in lines) and rc == 0, True)
    lines, thr, rc = ladder({**tier_set('t1', 800, 300), **gok, ('t1', 'off-f'): env('VOL_M_OFF', {**off, 'measured': False, 'why': 'x'})})
    expect('ladder a NOT_MEASURED off is no pass', thr is None, True)
    expect('ladder budget at L 8000 is 3000', budget_ms(8000) == 3000, True)
    # S2: a ladder built without the planned links is not used
    lines, thr, rc = ladder({**tier_set('t1', 800, 300, links=0), **gok})
    expect('ladder: a tier measured without its links (a third of F rows) gives no THRESHOLD', thr is None and rc == 1 and any('not the planned fixture' in x for x in lines), True)
    lines, thr, rc = ladder({**tier_set('t1', 800, 300), ('t1', 'purge'): env('VOL_M_PURGE', {'measured': True, 'rows': 20000, 'stored': 1, 'purge_ms': 300, 'purge_rows': 5000, 'purge_bytes': 1, 'links_left_after_turn_off': 5}), **gok})
    expect('ladder: links left after the batched turn-off: purge not used', thr is None and any('links left after the batched turn-off' in x for x in lines), True)
    lines, thr, rc = ladder({**tier_set('t1', 800, 300), ('t1', 'off-g'): env('VOL_M_OFF', {**off, 'owner': 'g', 'rows': G_ROWS, 'links': 0, 'ms': 900})})
    expect('ladder: owner G measured without its links: not used, no THRESHOLD', thr is None and any('off-g: G has' in x for x in lines), True)
    # 7. tier arithmetic and the disk estimate
    expect('tier bytes exact', [f_bytes(TIERS[t]) for t in ('tq', 'th', 't1', 't2', 't3')] == [51200000, 102400000, 204800000, 409600000, 870400000], True)
    expect('tier rows increase', [TIERS[t] for t in DOWN[::-1] + UP] == sorted(TIERS.values()), True)
    expect('disk estimate grows with the tier', [sum(disk_estimate(TIERS[t])) for t in DOWN[::-1] + UP] == sorted(sum(disk_estimate(TIERS[t])) for t in TIERS), True)
    expect('disk estimate of t3 (messages, links) within the 1.3 GB the owner is asked for', sum(disk_estimate(TIERS['t3'])) <= KEEP_BYTES, True)
    # 8. the fixture text does not compress (LZ ESTIMATE); a repeat(md5()) body does
    rnd = body_python('f', 0, 9, 71680)
    expect('fixture body length', len(rnd) == 71680, True)
    expect('fixture body LZ ratio >= 0.95', lz_ratio(rnd[:20000]) >= 0.95, True)
    expect('repeat(md5) body LZ ratio < 0.75 (would be stored compressed)', lz_ratio(hashlib.md5(b'x').hexdigest() * 625) < 0.75, True)
    expect('zlib (entropy coder, NOT the database) shrinks the fixture text: recorded, not the rule', len(zlib.compress(rnd.encode(), 9)) < len(rnd), True)
    # 9. text mutations of the generated files: each must turn a static rule red
    tm = {
        'grow: 95 % check removed': ('vol-grow-f-t1', 'IF v_sb < 0.95 * v_rb THEN', 'IF false THEN'),
        'grow: disk cap removed': ('vol-grow-f-t2', '/*VOL:disk_cap*/', ''),
        'grow: time box removed': ('vol-grow-g', '/*VOL:time_box*/', ''),
        'grow: md5-repeat body': ('vol-grow-f-t1', "'fx4271vol ' || substr(v_blk,", "repeat(md5(s::text), 32) || substr(v_blk,"),
        'off: did-work rule weakened': ('vol-m-off-f', "(j -> 'deleted' ->> 'messages')::bigint = v_rows AND v_rows > 0 AND v_left = 0", "true"),
        'off: undo removed': ('vol-m-off-g', "RAISE SQLSTATE 'VL001';", 'NULL;'),
        'purge: did-work rule weakened': ('vol-m-purge', "AND (pj ->> 'rows')::bigint = v_rows - v_rows2 AND v_rows - v_rows2 > 0", ''),
        'off: migration text altered': ('vol-m-off-f', "SECURITY DEFINER SET search_path = '' AS $f$", "SET search_path = '' AS $f$"),
        'scan: octet scan removed': ('vol-m-scan', '/*VOL:scan_octet*/', ''),
        'setup: PR-1 fixture address': ('vol-setup', "'fx4271vol-' || k || '@example.test', 'authenticated'", "'fx4271s3a-' || k || '@example.test', 'authenticated'"),
        'teardown: one-at-a-time lock removed': ('vol-teardown', '/*VOL:one_at_a_time*/', ''),
        'state: result RAISE marker changed': ('vol-state', "RAISE EXCEPTION 'VOL_STATE %'", "RAISE EXCEPTION 'VOL_STATX %'"),
        'stage: COMMIT added': ('vol-m-scan', 'END\n$volscan$;\n', 'END\n$volscan$;\nCOMMIT;\n'),
        'grow: guard not first': ('vol-grow-g', "SET LOCAL lock_timeout = '3s';\nSET LOCAL statement_timeout = '3s';\nDO $guard4271vol$", "SELECT 1;\nSET LOCAL lock_timeout = '3s';\nSET LOCAL statement_timeout = '3s';\nDO $guard4271vol$"),
        'grow: writes a file row': ('vol-grow-f-t3', '  v_n0 := v_n;\n', '  v_n0 := v_n;\n  INSERT INTO public.cloud_message_files (owner_user_id) VALUES (v_owner);\n'),
    }
    for k, (n, old, new) in tm.items():
        path = f'{REL}/{n}.sql'
        src = OUTS[path]
        if src.count(old) < 1:
            fails.append(f'text mutation anchor absent: {k}')
            continue
        mutated = dict(OUTS)
        mutated[path] = src.replace(old, new, 1)
        expect(f'text mutation red: {k}', bool([b for b in static_problems(mutated) if b.startswith(n)]), True)
    expect('generated texts: no static problem', not static_problems(OUTS), True)
    selftest_new(expect, fails, env, commit_env)
    selftest_round3(expect, fails, env, commit_env, tier_set, gok, off)
    selftest_round4(expect, fails, env, commit_env, tier_set, gok, off)
    if count[0] == 0:
        fails.append('zero cases ran')
    return fails, count[0]


# ================================================================================================ main
def main(argv):
    if len(argv) == 1:
        write()
        print(f'wrote {len(OUTS)} files')
        return 0
    cmd = argv[1]
    if cmd == 'check':
        bad = check()
        for b in bad:
            print(b)
        print('all generated files match; static rules green' if not bad else f'{len(bad)} problem(s)')
        return 1 if bad else 0
    if cmd == 'presit':
        ok, line = presit(argv[2], open(argv[3], encoding='utf-8').read())
        print(line)
        return 0 if ok else 1
    if cmd == 'state':
        v, line, p = report(open(argv[3], encoding='utf-8').read(), 'vol-state')
        if p is None:
            print(line)
            return 1
        ok, line = state_check(p, argv[2])
        print(line)
        return 0 if ok else 1
    if cmd == 'census':
        ok, line = census_check(open(argv[2], encoding='utf-8').read(), open(argv[3], encoding='utf-8').read())
        print(line)
        return 0 if ok else 1
    if cmd == 'space':
        ok, lines = space_report(*[open(a, encoding='utf-8').read() for a in argv[2:5]])
        print('\n'.join(lines))
        return 0 if ok else 1
    if cmd == 'final':
        ok, line = final_check(open(argv[3], encoding='utf-8').read(), argv[2])
        print(line)
        return 0 if ok else 1
    if cmd == 'audit':
        lines, bad = audit_report(OUTS)
        print('\n'.join(lines))
        print(f'new objects of 20261209100000 (derived from its DDL): {len(NEW_OBJECTS)}: {NEW_OBJECTS}')
        print(f'violations: {bad}')
        return 1 if bad else 0
    if cmd == 'fpcmp':
        ok, line = fpcmp(open(argv[2], encoding='utf-8').read(), open(argv[3], encoding='utf-8').read(), argv[4])
        print(line)
        return 0 if ok else 1
    if cmd == 'colscmp':
        ok, line = colscmp(open(argv[2], encoding='utf-8').read(), open(argv[3], encoding='utf-8').read())
        print(line)
        return 0 if ok else 1
    if cmd == 'report':
        v, line, _p = report(open(argv[2], encoding='utf-8').read(), argv[3])
        print(line)
        return 0 if v == 'OK' else 1
    if cmd == 'ladder':
        lim = int(argv[argv.index('--limit-ms') + 1]) if '--limit-ms' in argv else L_MS
        lines, _thr, rc = ladder_dir(argv[2], lim)
        print('\n'.join(lines))
        return rc
    if cmd == 'tiers':
        print(f'budget {budget_ms(L_MS)} ms at L {L_MS} ms')
        for t in DOWN[::-1] + UP:
            f, g = disk_estimate(TIERS[t])
            print(f'{t}: F rows {TIERS[t]}, F raw {f_bytes(TIERS[t])} B ({links_of("f", TIERS[t])} links), fixture on disk ~{f + g} B (F {f}, G {g}; G has {links_of("g", G_ROWS)} links) ESTIMATE')
        f, g = disk_estimate(TIERS['t3'])
        print(f'top tier {f + g} B against the {KEEP_BYTES} B the owner is asked for: headroom {KEEP_BYTES - f - g} B ({(KEEP_BYTES - f - g) * 100 / KEEP_BYTES:.2f} %); grow stops at {KEEP_BYTES} B')
        print(f'log directory cap {WAL_CAP} B = allowance {WAL_BASE_BYTES} + {WAL_ADD_BYTES} the kit may add; peak with every limit reached {PEAK_BYTES} B against {FREE_GB} GB free')
        return 0
    if cmd == 'selftest':
        green = '--control-green-ok' in argv
        fails, n = selftest(green)
        for f in fails:
            print('FAIL', f)
        print((f'selftest OK ({n} cases)' if not fails else f'selftest: {len(fails)} failure(s) of {n} cases') + (' (control run: failures expected)' if green else ''))
        return 1 if fails else 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
