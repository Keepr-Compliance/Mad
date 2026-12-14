#!/usr/bin/env python3
"""BACKLOG-4257: production pieces for migration 20261117120000 (Learn pilot report schema 2, signal counts).

Ruling 88fb790d on pm_comments (BACKLOG-4272): 20261117120000 is a non-lane row in
supabase/tests/backlog-4263-prod/apply-order.txt; that kit's frozen finals stay byte-identical; this folder adds ONE
separate read-only post-check for 20261117120000 and ONE rolled-back stage for the dry-run (NAS) database.

Files written (do not hand-edit them):
  postcheck-20261117120000.sql  read-only; one SELECT. Both functions with their body md5, attributes and result, their
                                execute grants, the three comments, the ledger row. At the production final check it
                                runs a second time beside the closing final (postcheck-final-4268.sql).
  stage-4257-nas.sql            DRY-RUN (NAS) DATABASE ONLY; one call that ends in RAISE (nothing persists):
                                guard -> state reader (fails closed) -> closing final BEFORE -> [20261112130000 when the
                                database has none of it] -> 20261117120000 -> post-check GREEN -> one variant RED ->
                                closing final AFTER -> RAISE 'STAGE4257_RESULT <json>'.
  PREDICTIONS.txt               what `report` requires of the stage's answer, written before any run.

Usage:
  python3 gen.py                          write the files
  python3 gen.py check                    exit 1 when a written file differs from what this generator writes, or a pinned
                                          input (the two migrations, postcheck-final-4268.sql) moved
  python3 gen.py selftest                 the stage reader on fixed answers (no file read or written)
  python3 gen.py selftest --control-green-ok   the selftest's own control: one wrong case expects OK, so it must FAIL (exit 1)
  python3 gen.py report <answer file>     read the stage's answer; exit 0 only when it is exactly as predicted
"""
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4257-prod'
VERSION = '20261117120000'
MIG = 'supabase/migrations/20261117120000_backlog_4257_learn_pilot_signals.sql'
PRE = 'supabase/migrations/20261112130000_backlog_4219_learn_pilot_report.sql'
FINAL = 'supabase/tests/backlog-4263-prod/postcheck-final-4268.sql'
# pinned inputs: a move here is a 7b event (re-run every file that embeds it), never a silent regeneration
PIN = {MIG: '2e4126452be6ee44eb1be495c38e4dac',
       PRE: '50b146285eda74e166dde93c377c69b4',
       FINAL: '5d92fe7a58188dc60198d71af9fb3e16'}
# the function-result rule of backlog-4263-prod/gen.py (RESULT_FROM): a RETURNS TABLE or SETOF function defined before
# 20261210100000 stops the generator. This migration is earlier, so both functions must return a plain type.
RESULT_FROM = '20261210100000'


def md5(s):
    return hashlib.md5(s.encode('utf-8')).hexdigest()


def rd(rel):
    with open(os.path.join(REPO, rel), encoding='utf-8') as f:
        return f.read()


def lit(s):
    return "'" + s.replace("'", "''") + "'"


def ret_ok(ret, version):
    """backlog-4263-prod's rule: a RETURNS TABLE or SETOF function defined before RESULT_FROM stops the generator."""
    if re.match(r'(TABLE\b|SETOF\b)', ret.strip(), re.I):
        assert version >= RESULT_FROM, ('a RETURNS TABLE or SETOF function before RESULT_FROM: its result is not read; move the boundary', version, ret)
    return True


MIG_T = rd(MIG)
PRE_T = rd(PRE)
FINAL_T = rd(FINAL)

# ---------------------------------------------------------------- the migration, parsed
FN_RE = re.compile(r"CREATE OR REPLACE FUNCTION (public\.\w+)\((\w+) (\w+)\)\nRETURNS ([^\n]+)\nLANGUAGE (\w+)\n(\w+)\n"
                   r"SET search_path = ''\nAS \$fn\$(.*?)\$fn\$;", re.S)
FNS = []
for m in FN_RE.finditer(MIG_T):
    name, _arg, argtype, ret, lang, vol, body = m.groups()
    ret = ret.strip()
    ret_ok(ret, VERSION)
    FNS.append({'sig': f'{name}({argtype.lower()})', 'md5': md5(body), 'ret': ret.lower(), 'lang': lang,
                'vol': {'IMMUTABLE': 'i', 'STABLE': 's', 'VOLATILE': 'v'}[vol.upper()], 'body': body})
assert [f['sig'] for f in FNS] == ['public._learn_pilot_signals_invalid(jsonb)', 'public._learn_pilot_report_invalid(jsonb)'], FNS
assert MIG_T.count('CREATE OR REPLACE FUNCTION') == 2 and 'SECURITY DEFINER' not in MIG_T.upper()
assert [f['ret'] for f in FNS] == ['text', 'text']
REVOKES = re.findall(r'^REVOKE EXECUTE ON FUNCTION (public\.\w+)\((\w+)\) FROM PUBLIC, anon, authenticated;$', MIG_T, re.M)
assert [f'{n}({a.lower()})' for n, a in REVOKES] == [f['sig'] for f in FNS], REVOKES
COMMENTS = [(f'{n}({a.lower()})', t.replace("''", "'"))
            for n, a, t in re.findall(r"^COMMENT ON FUNCTION (public\.\w+)\((\w+)\) IS\n  '((?:[^']|'')*)';$", MIG_T, re.M)]
assert [c[0] for c in COMMENTS] == [f['sig'] for f in FNS] + ['public.learn_pilot_report_submit(jsonb)'], COMMENTS
assert MIG_T.count('COMMENT ON') == 3
# the body the replaced validator had before this migration (20261112130000), for the stage's state reader
_pre_bodies = {f'{n}({a.lower()})': md5(b) for n, a, b in re.findall(
    r"CREATE OR REPLACE FUNCTION (public\.\w+)\(\w+ (\w+)\)\nRETURNS [^\n]+\nLANGUAGE \w+\n\w+\nSET search_path = ''\nAS \$fn\$(.*?)\$fn\$;", PRE_T, re.S)}
MD5_REPORT_4219 = _pre_bodies['public._learn_pilot_report_invalid(jsonb)']
assert MD5_REPORT_4219.startswith('44f347d2'), MD5_REPORT_4219  # measured on keepr-test before the 2026-11-15 apply (row edece491)
assert FNS[0]['md5'].startswith('6ef77f84') and FNS[1]['md5'].startswith('42b8bdb7')  # measured there after it

# ---------------------------------------------------------------- the post-check
PC_NAME = f'postcheck-{VERSION}.sql'
rows = []  # (id, kind, must, want, got-expression)
for f in FNS:
    o = f"pg_catalog.to_regprocedure({lit(f['sig'])})"
    p = f"(SELECT p FROM pg_catalog.pg_proc p WHERE p.oid = {o})"
    s = f['sig']
    rows += [
        (f'fn_present {s}', 'function', True, 'true', f"({o} IS NOT NULL)::text"),
        (f'fn_md5 {s}', 'function', True, f['md5'], f"pg_catalog.md5({p}.prosrc)"),
        (f'fn_owner {s}', 'function', True, 'postgres', f"pg_catalog.pg_get_userbyid({p}.proowner)::text"),
        (f'fn_secdef {s}', 'function', True, 'false', f"{p}.prosecdef::text"),
        (f'fn_volatility {s}', 'function', True, f['vol'], f"{p}.provolatile::text"),
        (f'fn_language {s}', 'function', True, f['lang'], f"(SELECT l.lanname::text FROM pg_catalog.pg_language l WHERE l.oid = {p}.prolang)"),
        (f'fn_config {s}', 'function', True, 'search_path=""', f"pg_catalog.array_to_string({p}.proconfig, ',')"),
        (f'fn_result {s}', 'function', True, f['ret'], f"pg_catalog.pg_get_function_result({o})"),
        (f'fn_retset {s}', 'function', True, 'false', f"{p}.proretset::text"),
        (f'exec PUBLIC {s}', 'grant', True, 'false',
         f"EXISTS (SELECT 1 FROM pg_catalog.aclexplode(coalesce({p}.proacl, pg_catalog.acldefault('f', {p}.proowner))) a "
         f"WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE')::text"),
        (f'exec anon {s}', 'grant', True, 'false', f"pg_catalog.has_function_privilege('anon', {o}, 'EXECUTE')::text"),
        (f'exec authenticated {s}', 'grant', True, 'false', f"pg_catalog.has_function_privilege('authenticated', {o}, 'EXECUTE')::text"),
        (f'exec other grantees {s}', 'grant', True, '',
         f"coalesce((SELECT pg_catalog.string_agg(DISTINCT pg_catalog.pg_get_userbyid(a.grantee)::text, ',') "
         f"FROM pg_catalog.aclexplode(coalesce({p}.proacl, pg_catalog.acldefault('f', {p}.proowner))) a "
         f"WHERE a.privilege_type = 'EXECUTE' AND a.grantee <> 0 AND a.grantee <> {p}.proowner "
         f"AND pg_catalog.pg_get_userbyid(a.grantee) <> 'service_role'), '')"),
        (f'exec service_role {s}', 'grant_report', False, 'true',
         f"pg_catalog.has_function_privilege('service_role', {o}, 'EXECUTE')::text"),
    ]
for s, text in COMMENTS:
    rows.append((f'comment_md5 {s}', 'comment', True, md5(text),
                 f"pg_catalog.md5(pg_catalog.obj_description(pg_catalog.to_regprocedure({lit(s)}), 'pg_proc'))"))
rows.append((f'ledger {VERSION}', 'ledger', True, 'true',
             f"EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = {lit(VERSION)})::text"))
N_MUST = sum(1 for r in rows if r[2])
N_REPORT = len(rows) - N_MUST
_checks = ',\n'.join(f"    ({lit(i)}, {lit(k)}, {str(m).lower()}, {lit(w)}, {g})" for i, k, m, w, g in rows)
POSTCHECK = f"""-- {PC_NAME}  (generated by {REL}/gen.py; do not hand-edit)
-- State right after migration {MIG}
--   (migration file md5 {PIN[MIG]}). Run it right after that migration; at the production final check run it a
--   second time, beside the closing final.
-- Read-only: one SELECT over pg_catalog and supabase_migrations.schema_migrations.
-- Returns one row (postcheck, report_only). postcheck = 'ok' when every MUST HOLD assertion holds; report_only lists the
-- differences of the REPORT ONLY assertions ('' when none). A MUST HOLD difference fails with:
--   invalid input syntax for type integer: "POSTCHECK {VERSION} FAILED: <id>: want <x>, got <y> | ... || REPORT ONLY: ..."
-- Assertions: {N_MUST} MUST HOLD, {N_REPORT} REPORT ONLY (service_role EXECUTE: measured true on the hosted test database).
-- Functions: {FNS[0]['sig']} body md5 {FNS[0]['md5']},
--   {FNS[1]['sig']} body md5 {FNS[1]['md5']}; both RETURNS text (read with pg_get_function_result).
WITH
checks(id, kind, must, want, got) AS (VALUES
{_checks})
SELECT CASE WHEN f.must IS NULL THEN 'ok'
            ELSE ('POSTCHECK {VERSION} FAILED: ' || f.must || ' || REPORT ONLY: ' || coalesce(f.rep, 'none'))::integer::text END AS postcheck,
       coalesce(f.rep, '') AS report_only
  FROM (SELECT pg_catalog.string_agg(d.line, ' | ' ORDER BY d.id COLLATE "C") FILTER (WHERE d.must) AS must,
               pg_catalog.string_agg(d.line, ' | ' ORDER BY d.id COLLATE "C") FILTER (WHERE NOT d.must) AS rep
          FROM (SELECT c.id, c.must, c.id || ': want ' || coalesce(c.want, '(null)') || ', got ' || coalesce(c.got, '(null)') AS line
                  FROM checks c
                 WHERE c.got IS DISTINCT FROM c.want) d) f;
"""

# ---------------------------------------------------------------- the stage (dry-run / NAS database, rolled back)
STAGE_NAME = 'stage-4257-nas.sql'
VARIANT_FN = FNS[0]
VARIANT_PREFIX = '\n-- stage-4257 variant: this body is not the migration\'s\n'
VARIANT_BODY = VARIANT_PREFIX + VARIANT_FN['body']
VARIANT_MD5 = md5(VARIANT_BODY)
VARIANT_SQL = MIG_T[MIG_T.index('CREATE OR REPLACE FUNCTION public._learn_pilot_signals_invalid'):]
VARIANT_SQL = VARIANT_SQL[:VARIANT_SQL.index('$fn$;') + len('$fn$;')]
assert VARIANT_SQL.count(VARIANT_FN['body']) == 1
VARIANT_SQL = VARIANT_SQL.replace(VARIANT_FN['body'], VARIANT_BODY)
# the exact error the post-check must raise under the variant: one MUST HOLD line, no REPORT ONLY line
VARIANT_ERR_HEAD = (f'invalid input syntax for type integer: "POSTCHECK {VERSION} FAILED: fn_md5 {VARIANT_FN["sig"]}: '
                    f'want {VARIANT_FN["md5"]}, got {VARIANT_MD5} || REPORT ONLY: ')
FINAL_ERR_HEAD = 'invalid input syntax for type integer: "POSTCHECK final-4268 FAILED: '


def strip_stmt(sql):
    """One SELECT file as an expression for EXECUTE: drop the final ';' (comments stay; a newline closes the last one)."""
    body = sql.rstrip()
    assert body.endswith(';') and not re.search(r';\s*$', body[:-1]), 'one statement, ending in one ;'
    assert not re.search(r';\n', body[:-1]), 'a statement ends inside the file: not one SELECT'
    return body[:-1] + '\n'


def q(tag, text):
    assert f'${tag}$' not in text, ('dollar tag collides', tag)
    return f'${tag}${text}${tag}$'


assert FINAL_T.rstrip().endswith(';') and POSTCHECK.rstrip().endswith(';')
FINAL_X = strip_stmt(FINAL_T)
PC_X = strip_stmt(POSTCHECK)

REFUSE = {
    'tracker': 'stage-4257 refuses to run: TEST DATABASE ONLY (production tracker rows present)',
    'hosted': 'stage-4257 refuses to run: the hosted test database (its marker is present); this stage is for the dry-run database only',
    'marker': 'stage-4257 refuses to run: DRY-RUN DATABASE ONLY (dry-run database marker absent)',
    'state': 'stage-4257 refuses: unexpected state ',
    'mutant': 'stage-4257: MUTATION NOT APPLIED',
    'restore': 'stage-4257: MUTANT NOT RESTORED',
}
RESULT_TAG = 'STAGE4257_RESULT '

STAGE = f"""-- {STAGE_NAME} (generated by {REL}/gen.py; do not hand-edit)
-- DRY-RUN (NAS) DATABASE ONLY. ONE call that ends in RAISE: the transaction rolls back and nothing persists.
-- An answer that is not an error COMMITTED: stop and report.
-- Read with: python3 {REL}/gen.py report <answer>   (predictions: {REL}/PREDICTIONS.txt)
-- Embeds, byte for byte: {MIG} (md5 {PIN[MIG]}),
--   {PRE} (md5 {PIN[PRE]}; applied ONLY when the database has none of it),
--   {REL}/{PC_NAME} (md5 @@PC_MD5@@), {FINAL} (md5 {PIN[FINAL]}).
-- Order: guard -> state reader (pre | applied | no4219, anything else refuses) -> closing final BEFORE ->
--   [no4219: 20261112130000 and its ledger row] -> 20261117120000 and its ledger row when absent -> post-check GREEN ->
--   variant (the body of {VARIANT_FN['sig']} changed; proven applied by md5 {VARIANT_MD5}) -> post-check RED ->
--   variant undone (proven by md5) -> closing final AFTER -> RAISE '{RESULT_TAG.strip()} <json>'.
-- Locks until the RAISE (lock_timeout 3s): the two functions it replaces; no row of any table except the ledger rows it
--   inserts (and, in state no4219, everything 20261112130000 creates).
SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '3s';
DO $guard4257s$
DECLARE n bigint := 0;
BEGIN
  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
  END IF;
  IF n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100 THEN
    RAISE EXCEPTION '{REFUSE['tracker']}';
  END IF;
  IF EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = ('53a38518' || '7695375e2e8695625a20a77a')) THEN   /*REFUSE:hosted*/
    RAISE EXCEPTION '{REFUSE['hosted']}';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = 'bbde4ef0aae0710f8ce0c22454224882') THEN
    RAISE EXCEPTION '{REFUSE['marker']}';
  END IF;
END
$guard4257s$;
SET LOCAL statement_timeout = '120s';
CREATE TEMP TABLE s4257_out (k text PRIMARY KEY, v jsonb) ON COMMIT DROP;
DO $read4257s$
DECLARE st text; has_tbl boolean; has_submit boolean; rep text; sig text; led19 boolean; led57 boolean; dep4175 boolean;
  helpers int;
BEGIN
  -- the bodies of this migration call public._sender_rule_set_keys_exact (20261107235503) and three helpers of
  -- 20261112130000; neither is created here, and plpgsql does not check them at CREATE time, so they are read here
  dep4175 := pg_catalog.to_regprocedure('public._sender_rule_set_keys_exact(jsonb,text[])') IS NOT NULL;
  helpers := (SELECT count(*) FROM unnest(ARRAY['public._learn_pilot_int_ok(jsonb)', 'public._learn_pilot_counts_ok(jsonb,text[])',
                                                'public._learn_pilot_census_invalid(jsonb)']) s(x)
               WHERE pg_catalog.to_regprocedure(s.x) IS NOT NULL);
  has_tbl := pg_catalog.to_regclass('public.learn_pilot_reports') IS NOT NULL;
  has_submit := pg_catalog.to_regprocedure('public.learn_pilot_report_submit(jsonb)') IS NOT NULL;
  rep := (SELECT pg_catalog.md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public._learn_pilot_report_invalid(jsonb)'));
  sig := (SELECT pg_catalog.md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public._learn_pilot_signals_invalid(jsonb)'));
  led19 := EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261112130000');
  led57 := EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{VERSION}');
  IF NOT dep4175 THEN
    st := NULL;
  ELSIF has_tbl AND has_submit AND helpers = 3 AND led19 AND rep = '{MD5_REPORT_4219}' AND sig IS NULL AND NOT led57 THEN
    st := 'pre';
  ELSIF has_tbl AND has_submit AND helpers = 3 AND led19 AND rep = '{FNS[1]['md5']}' AND sig = '{FNS[0]['md5']}' AND led57 THEN
    st := 'applied';
  ELSIF NOT has_tbl AND NOT has_submit AND helpers = 0 AND NOT led19 AND NOT led57 AND rep IS NULL AND sig IS NULL THEN
    st := 'no4219';
  END IF;
  IF st IS NULL THEN
    RAISE EXCEPTION '{REFUSE['state']}%', pg_catalog.jsonb_build_object('sender_rule_set_keys_exact', dep4175, 'helpers_4219', helpers,
      'table', has_tbl, 'submit', has_submit, 'ledger_4219', led19,
      'ledger_4257', led57, 'report_invalid_md5', rep, 'signals_invalid_md5', sig)::text;
  END IF;
  INSERT INTO s4257_out VALUES ('state', pg_catalog.to_jsonb(st));
END
$read4257s$;
DO $finalbefore4257s$
DECLARE r text;
BEGIN
  BEGIN
    EXECUTE 'SELECT pg_catalog.row_to_json(q)::text FROM (' || {q('fin4257b', FINAL_X)} || ') q' INTO r;
    INSERT INTO s4257_out VALUES ('final_before', pg_catalog.jsonb_build_object('row', r::jsonb));
  EXCEPTION WHEN OTHERS THEN
    INSERT INTO s4257_out VALUES ('final_before', pg_catalog.jsonb_build_object('error', SQLERRM));
  END;
END
$finalbefore4257s$;
DO $pre4219s$
DECLARE r text;
BEGIN
  IF (SELECT v #>> '{{}}' FROM s4257_out WHERE k = 'state') = 'no4219' THEN
    EXECUTE {q('m4219s', PRE_T)};
    INSERT INTO supabase_migrations.schema_migrations (version, name) VALUES ('20261112130000', 'backlog_4219_learn_pilot_report');
    BEGIN
      EXECUTE 'SELECT pg_catalog.row_to_json(q)::text FROM (' || {q('fin4257m', FINAL_X)} || ') q' INTO r;
      INSERT INTO s4257_out VALUES ('final_mid', pg_catalog.jsonb_build_object('row', r::jsonb));
    EXCEPTION WHEN OTHERS THEN
      INSERT INTO s4257_out VALUES ('final_mid', pg_catalog.jsonb_build_object('error', SQLERRM));
    END;
  END IF;
END
$pre4219s$;
DO $apply4257s$
BEGIN
  EXECUTE {q('m4257s', MIG_T)};
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{VERSION}') THEN
    INSERT INTO supabase_migrations.schema_migrations (version, name) VALUES ('{VERSION}', 'backlog_4257_learn_pilot_signals');
    INSERT INTO s4257_out VALUES ('ledger_inserted', 'true');
  ELSE
    INSERT INTO s4257_out VALUES ('ledger_inserted', 'false');
  END IF;
END
$apply4257s$;
DO $green4257s$
DECLARE r text;
BEGIN
  BEGIN
    EXECUTE 'SELECT pg_catalog.row_to_json(q)::text FROM (' || {q('pc4257g', PC_X)} || ') q' INTO r;
    INSERT INTO s4257_out VALUES ('postcheck_green', pg_catalog.jsonb_build_object('row', r::jsonb));
  EXCEPTION WHEN OTHERS THEN
    INSERT INTO s4257_out VALUES ('postcheck_green', pg_catalog.jsonb_build_object('error', SQLERRM));
  END;
END
$green4257s$;
DO $red4257s$
DECLARE r text; got text; applied text;
BEGIN
  BEGIN
    EXECUTE {q('var4257s', VARIANT_SQL)};
    applied := (SELECT pg_catalog.md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{VARIANT_FN['sig']}'));
    IF applied IS DISTINCT FROM '{VARIANT_MD5}' THEN
      RAISE EXCEPTION '{REFUSE['mutant']} (body md5 %)', applied;
    END IF;
    BEGIN
      EXECUTE 'SELECT pg_catalog.row_to_json(q)::text FROM (' || {q('pc4257r', PC_X)} || ') q' INTO r;
      got := pg_catalog.jsonb_build_object('row', r::jsonb)::text;
    EXCEPTION WHEN OTHERS THEN
      got := pg_catalog.jsonb_build_object('error', SQLERRM)::text;
    END;
    -- undo the variant: this sub-block's savepoint is rolled back; the two variables keep what was read under it
    RAISE EXCEPTION 'stage-4257 undo variant';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> 'stage-4257 undo variant' THEN RAISE; END IF;
  END;
  INSERT INTO s4257_out VALUES ('variant_applied_md5', pg_catalog.to_jsonb(applied));
  INSERT INTO s4257_out VALUES ('postcheck_red', got::jsonb);
  IF (SELECT pg_catalog.md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{VARIANT_FN['sig']}'))
     IS DISTINCT FROM '{VARIANT_FN['md5']}' THEN
    RAISE EXCEPTION '{REFUSE['restore']}';
  END IF;
  INSERT INTO s4257_out VALUES ('variant_restored', 'true');
END
$red4257s$;
DO $finalafter4257s$
DECLARE r text;
BEGIN
  BEGIN
    EXECUTE 'SELECT pg_catalog.row_to_json(q)::text FROM (' || {q('fin4257a', FINAL_X)} || ') q' INTO r;
    INSERT INTO s4257_out VALUES ('final_after', pg_catalog.jsonb_build_object('row', r::jsonb));
  EXCEPTION WHEN OTHERS THEN
    INSERT INTO s4257_out VALUES ('final_after', pg_catalog.jsonb_build_object('error', SQLERRM));
  END;
END
$finalafter4257s$;
DO $end4257s$
BEGIN
  RAISE EXCEPTION '{RESULT_TAG}%', (SELECT pg_catalog.jsonb_object_agg(k, v) FROM s4257_out)::text;
END
$end4257s$;
"""
STAGE = STAGE.replace('@@PC_MD5@@', md5(POSTCHECK))
assert '@@' not in STAGE and '@@' not in POSTCHECK, 'an unsubstituted template token'
assert not re.search(r'\{(?:REFUSE|FNS|PIN|q\(|VERSION|MIG|PRE|FINAL|REL|VARIANT)', STAGE + POSTCHECK), 'an unsubstituted template token'
for _t in REFUSE.values():
    assert _t in STAGE, _t
assert STAGE.count(FINAL_X) == 3 and STAGE.count(PC_X) == 2 and STAGE.count(MIG_T) == 1 and STAGE.count(PRE_T) == 1

PREDICTIONS = f"""# PREDICTIONS.txt (generated by {REL}/gen.py; do not hand-edit). Written before any run of {STAGE_NAME}.
# `gen.py report <answer>` is OK only when every line below holds; anything else (including a refusal) is FAIL.
answer      an ERROR whose message starts with '{RESULT_TAG.strip()} ' and carries one JSON object (no error = COMMITTED: stop)
state       one of pre | applied | no4219 (reported; each is accepted)
green       postcheck_green = {{"row": {{"postcheck": "ok", "report_only": <R>}}}} (every MUST HOLD line holds). <R> is reported
            verbatim and not required: predicted '' (service_role EXECUTE on both functions), but that grant was measured
            on the hosted test database only, never on the dry-run (NAS) database.
variant     variant_applied_md5 = {VARIANT_MD5}; variant_restored = true
red         postcheck_red = {{"error": "{VARIANT_ERR_HEAD}<R or none>\""}}: exactly one MUST HOLD line fails (the
            variant's body md5) and the REPORT ONLY part is the green run's <R> ('none' when <R> is '').
final       each closing-final answer is either {{"row": {{"postcheck": "ok", ...}}}} or an error starting
            '{FINAL_ERR_HEAD}'; and final_after equals final_mid (state no4219) or final_before (states pre, applied): the
            migration changes nothing the closing final reads. Text reported verbatim. Expected on the dry-run database (from
            backlog-4268/README.md, "Part B step 6", not re-measured): FAILED with the four inactive cron jobs
            (cloud-blob-erase, cloud-todo-purge, mcp-message-reads-prune, mcp-unused-client-prune) and REPORT ONLY the
            server-role grants on submission_checklist_items; no line naming learn_pilot.
ledger      ledger_inserted = true in states pre and no4219, false in state applied
md5         {PC_NAME} {md5(POSTCHECK)}; {STAGE_NAME} {md5(STAGE)}
"""

FILES = {PC_NAME: POSTCHECK, STAGE_NAME: STAGE, 'PREDICTIONS.txt': PREDICTIONS}


# ---------------------------------------------------------------- the reader
def unwrap(raw):
    """backlog-4263-sync2-t/gen.py unwrap(), the same rule: drop the sender's 'kt-sql: ...' status lines; when what is left
    is the Management API's JSON body {"message": "..."}, take the message; otherwise (plain psql-style text) keep it."""
    text = '\n'.join(l for l in raw.replace('\r\n', '\n').split('\n') if not l.startswith('kt-sql: ')).strip()
    try:
        body = json.loads(text)
    except ValueError:
        return text
    if isinstance(body, dict) and isinstance(body.get('message'), str):
        return body['message']
    if isinstance(body, list):
        return 'COMMITTED-ROWS ' + text  # rows came back: the call did not end in an error
    return text


def final_shape_ok(v):
    if isinstance(v, dict) and set(v) == {'row'} and isinstance(v['row'], dict) and v['row'].get('postcheck') == 'ok':
        return True
    return isinstance(v, dict) and set(v) == {'error'} and isinstance(v['error'], str) and v['error'].startswith(FINAL_ERR_HEAD)


def report(raw):
    """(ok, lines). Fails closed: any answer that is not exactly the predicted shape is FAIL."""
    out = []
    raw = unwrap(raw)
    if raw.startswith('COMMITTED-ROWS '):
        return False, ['COMMITTED? the answer is rows, not an error: stop and report']
    for name, t in REFUSE.items():
        if name in ('tracker', 'hosted', 'marker', 'state', 'mutant', 'restore') and t in raw:
            return False, [f'REFUSED ({name}): {t}']
    i = raw.find(RESULT_TAG)
    if i < 0:
        if 'ERROR' not in raw and 'error' not in raw.lower():
            return False, ['COMMITTED? the answer is not an error: stop and report']
        return False, ['no result marker in the answer']
    tail = raw[i + len(RESULT_TAG):].strip()
    try:
        res, _end = json.JSONDecoder().raw_decode(tail)
    except ValueError as e:
        return False, [f'result JSON unreadable: {e}']
    if not isinstance(res, dict):
        return False, ['result is not an object']
    bad = []
    st = res.get('state')
    if st not in ('pre', 'applied', 'no4219'):
        bad.append(f'state {st!r}')
    g = res.get('postcheck_green')
    rep_only = None
    if isinstance(g, dict) and set(g) == {'row'} and isinstance(g['row'], dict) and set(g['row']) == {'postcheck', 'report_only'} \
            and g['row']['postcheck'] == 'ok' and isinstance(g['row']['report_only'], str):
        rep_only = g['row']['report_only']
    else:
        bad.append(f"green: {g!r}")
    if res.get('variant_applied_md5') != VARIANT_MD5:
        bad.append(f"variant not proven applied: {res.get('variant_applied_md5')!r}")
    if res.get('variant_restored') is not True:
        bad.append('variant not proven restored')
    if rep_only is None or res.get('postcheck_red') != {'error': VARIANT_ERR_HEAD + (rep_only or 'none') + '"'}:
        bad.append(f"red: {res.get('postcheck_red')!r}")
    ref = res.get('final_mid') if st == 'no4219' else res.get('final_before')
    for _k in ('final_before', 'final_mid', 'final_after'):
        if _k in res and not final_shape_ok(res[_k]):
            bad.append(f'{_k} is neither ok nor a final-4268 FAILED answer: {json.dumps(res[_k])[:300]}')
    if ref is None or res.get('final_after') is None or res.get('final_after') != ref:
        bad.append(f"final after != final {'mid' if st == 'no4219' else 'before'}: {res.get('final_after')!r} vs {ref!r}")
    if st == 'no4219' and 'final_mid' not in res:
        bad.append('no final_mid in state no4219')
    if st != 'no4219' and 'final_mid' in res:
        bad.append('final_mid outside state no4219')
    want_led = st != 'applied'
    if res.get('ledger_inserted') is not want_led:
        bad.append(f"ledger_inserted {res.get('ledger_inserted')!r}, want {want_led}")
    extra = set(res) - {'state', 'final_before', 'final_mid', 'ledger_inserted', 'postcheck_green', 'variant_applied_md5',
                        'postcheck_red', 'variant_restored', 'final_after'}
    if extra:
        bad.append(f'unexpected keys {sorted(extra)}')
    out.append(f'state {st}')
    out.append(f'green report_only {rep_only!r} (predicted \'\', unmeasured on the dry-run database)')
    out.append(f"final_before {json.dumps(res.get('final_before'))[:400]}")
    if 'final_mid' in res:
        out.append(f"final_mid {json.dumps(res.get('final_mid'))[:400]}")
    out.append(f"final_after {json.dumps(res.get('final_after'))[:400]}")
    return not bad, out + [f'FAIL {b}' for b in bad]


def _answer(res, shape='json'):
    """The two answer shapes, transcribed from the recorded answers in backlog-4268/gen.py (case 'a56-rollback' and its
    neighbours): the Management API body {"message": "Failed to run sql query: ERROR:  P0001: <text>\\nCONTEXT: ..."} and
    the same text as plain psql-style output."""
    msg = f'Failed to run sql query: ERROR:  P0001: {RESULT_TAG}{json.dumps(res)}\nCONTEXT:  PL/pgSQL function inline_code_block line 3 at RAISE\n'
    return json.dumps({'message': msg}) if shape == 'json' else msg


def selftest(green_ok=False):
    fin = {'error': FINAL_ERR_HEAD + 'cron job cloud-blob-erase: want active, got inactive || REPORT ONLY: none"'}
    good = {'state': 'pre', 'final_before': fin, 'ledger_inserted': True,
            'postcheck_green': {'row': {'postcheck': 'ok', 'report_only': ''}}, 'variant_applied_md5': VARIANT_MD5,
            'postcheck_red': {'error': VARIANT_ERR_HEAD + 'none"'}, 'variant_restored': True, 'final_after': fin}
    ro = 'exec service_role public._learn_pilot_signals_invalid(jsonb): want true, got false'
    cases = [('green, state pre', _answer(good), True),
             ('green, state pre, plain psql text', _answer(good, 'plain'), True),
             ('green with kt-sql status lines', 'kt-sql: sending\n' + _answer(good), True),
             ('green, final ok both sides', _answer({**good, 'final_before': {'row': {'postcheck': 'ok', 'report_only': ''}},
                                                     'final_after': {'row': {'postcheck': 'ok', 'report_only': ''}}}), True),
             ('green with a report-only line, red carries the same', _answer({**good, 'postcheck_green': {'row': {'postcheck': 'ok', 'report_only': ro}},
                                                                             'postcheck_red': {'error': VARIANT_ERR_HEAD + ro + '"'}}), True),
             ('red report-only part differs from green', _answer({**good, 'postcheck_green': {'row': {'postcheck': 'ok', 'report_only': ro}}}), False),
             ('both finals the same unrelated error', _answer({**good, 'final_before': {'error': 'relation "cron.job" does not exist'},
                                                               'final_after': {'error': 'relation "cron.job" does not exist'}}), False),
             ('committed: rows came back', '[{"postcheck": "ok"}]', False),
             ('green, state applied', _answer({**good, 'state': 'applied', 'ledger_inserted': False}), True),
             ('green, state no4219', _answer({**good, 'state': 'no4219', 'final_mid': fin, 'final_after': fin}), True),
             ('committed (no error)', 'kt-sql: ok\n[]\n', False),
             ('no marker', 'ERROR: something else', False),
             ('unreadable json', f'ERROR: {RESULT_TAG}{{"state": ', False),
             ('unknown state', _answer({**good, 'state': 'half'}), False),
             ('green post-check failed', _answer({**good, 'postcheck_green': {'error': 'POSTCHECK x FAILED'}}), False),
             ('variant not applied', _answer({**good, 'variant_applied_md5': FNS[0]['md5']}), False),
             ('variant not restored', _answer({k: v for k, v in good.items() if k != 'variant_restored'}), False),
             ('red passed', _answer({**good, 'postcheck_red': {'row': {'postcheck': 'ok', 'report_only': ''}}}), False),
             ('red, another line also failed', _answer({**good, 'postcheck_red': {'error': VARIANT_ERR_HEAD.replace(' || REPORT ONLY: ', ' | x: want a, got b || REPORT ONLY: ') + 'none"'}}), False),
             ('final moved', _answer({**good, 'final_after': {'error': FINAL_ERR_HEAD + 'y || REPORT ONLY: none"'}}), False),
             ('final_mid outside no4219', _answer({**good, 'final_mid': fin}), False),
             ('no4219 without final_mid', _answer({**good, 'state': 'no4219'}), False),
             ('ledger kept in state pre', _answer({**good, 'ledger_inserted': False}), False),
             ('extra key', _answer({**good, 'x': 1}), False)]
    cases += [(f'refusal {n}', json.dumps({'message': f'Failed to run sql query: ERROR:  P0001: {t}'}), False) for n, t in REFUSE.items()]
    if green_ok:
        cases.append(('CONTROL: a failed red read as OK', _answer({**good, 'postcheck_red': {'row': {'postcheck': 'ok'}}}), True))
    bad = 0
    for name, raw, want in cases:
        ok, lines = report(raw)
        flag = 'ok ' if ok == want else 'BAD'
        bad += ok != want
        print(f'{flag} {name}: report ok={ok}, expected {want}' + ('' if ok == want else f' {lines}'))
    # the generator's own refusals
    gcases = [('RETURNS TABLE before the boundary stops', lambda: ret_ok('TABLE (a integer)', VERSION), 'AssertionError'),
              ('SETOF before the boundary stops', lambda: ret_ok('SETOF uuid', VERSION), 'AssertionError'),
              ('SETOF at the boundary passes', lambda: ret_ok('SETOF uuid', RESULT_FROM), True),
              ('a plain type before the boundary passes', lambda: ret_ok('TEXT', VERSION), True)]
    for name, fn, want in gcases:
        try:
            got = fn()
        except AssertionError:
            got = 'AssertionError'
        print(f"{'ok ' if got == want else 'BAD'} {name}: {got}")
        bad += got != want
    print(f'selftest: {len(cases) + len(gcases)} cases, ' + ('OK' if not bad else f'{bad} FAILED'))
    return 1 if bad else 0


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[:1] == ['selftest']:
        sys.exit(selftest(green_ok='--control-green-ok' in a[1:]))
    if a[:1] == ['report'] and len(a) == 2:
        ok, lines = report(open(a[1], encoding='utf-8').read())
        print('\n'.join(lines))
        print('REPORT: OK, as predicted' if ok else 'REPORT: FAIL')
        sys.exit(0 if ok else 1)
    bad = [p for p, m in PIN.items() if md5(rd(p)) != m]
    if a[:1] == ['check']:
        for k, v in FILES.items():
            p = os.path.join(HERE, k)
            if not os.path.exists(p) or open(p, encoding='utf-8').read() != v:
                bad.append(f'{REL}/{k}')
        print('\n'.join(f'differs: {b}' for b in bad) or f'all generated files match ({len(FILES)}); pinned inputs unchanged')
        sys.exit(1 if bad else 0)
    if bad:
        sys.exit(f'a pinned input moved (condition 7b: re-run every file that embeds it): {bad}')
    for k, v in FILES.items():
        open(os.path.join(HERE, k), 'w', encoding='utf-8').write(v)
        print('written', f'{REL}/{k}', md5(v))
    print(f'{PC_NAME}: {N_MUST} MUST HOLD, {N_REPORT} REPORT ONLY; variant md5 {VARIANT_MD5}')
