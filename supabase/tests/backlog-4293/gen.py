#!/usr/bin/env python3
"""BACKLOG-4293 P1: migration 20261230100000 "brokerage groups" (tables, write functions, the group predicate), its apply
and rollback files, and its rolled-back hosted-test calls (WRITTEN, NOT SENT).

Writes (python3 -I gen.py):
  supabase/migrations/20261230100000_backlog_4293_groups.sql       the migration (SQL text in sqltext.py)
  supabase/tests/backlog-4293/apply-20261230100000.sql              the migration text unchanged, then its ledger row
  supabase/tests/backlog-4293/rollback-20261230100000.sql           drops what the migration created, deletes the ledger row
  supabase/tests/backlog-4293/postcheck-20261230100000.sql          read-only, one row, after the apply commits
  supabase/tests/backlog-4293/harness-4293p1-s0-structure.sql       staged rolled-back calls: s0 first (every mechanism
  supabase/tests/backlog-4293/harness-4293p1-controls-{1,2,3}.sql   once, one mutation), then c1, c2, c3 (the controls)

  python3 -I gen.py                 write the files
  python3 -I gen.py check           regenerate in memory; fail if any written file differs or a static rule is red
  python3 -I gen.py bodies          every function body md5 and the file md5s
  python3 -I gen.py footprint       what the harness calls write, for the send note
  python3 -I gen.py judge <answers> [s0]   verdict on the saved answers (all calls, or s0 alone)
  python3 -I gen.py selftest [--control-green-ok]   planted answers, every mutation proven to apply, every static rule
                                                    red on a plant (--control-green-ok: the negative control, exits 1)

Nothing here has run against a database. The truth table below is the specification the calls compare against; it is
not evidence that the predicate holds until the calls have been sent and judged.
"""
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4293'
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.join(HERE, '..', 'backlog-4276'))
import sqltext as Q  # noqa: E402
import gen_t2 as G2  # noqa: E402   the 4276 pins, imported (not retyped)
from harness_t1 import statements, arr  # noqa: E402

md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
lit = lambda s: "'" + s.replace("'", "''") + "'"
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()

V, NAME, PREV = Q.V, Q.NAME, Q.PREV
RANGE = ('20261230100000', '20261230190000')   # claimed pm_comments 1237307f (was 20261224100000-190000, released)
MIG = f'supabase/migrations/{V}_{NAME}.sql'
APPLY_P = f'{REL}/apply-{V}.sql'
RB_P = f'{REL}/rollback-{V}.sql'
PC_P = f'{REL}/postcheck-{V}.sql'

# the four bodies other items pin (BACKLOG-4276 pre-check): never redefined here, asserted unchanged before and after
# BACKLOG-4276 q30 (migration 20261229100000) replaces broker_report_submissions_rows_multi's body (08ea5308 -> c1dc3b9c)
# and reaches every database first: this migration requires it in the ledger and pins its body. The other three keep
# their 4276 pins (q30 does not touch them).
Q30 = '20261229100000'
Q30_RM_PIN = 'c1dc3b9ccb70ddb66a75aa7bd92697ae'   # md5 of q30's prosrc (its gen.py NEW_PIN; recomputed from the q30 migration text)
RM_SIG = 'public.broker_report_submissions_rows_multi(uuid,uuid,text[],uuid[],timestamptz,timestamptz,text,integer,integer)'
assert G2.DEP_PINS[RM_SIG] == '08ea53083ce7d6f57a3a735617fcb4ef'   # the body before q30
PINNED = {k: G2.DEP_PINS[k] for k in ('public.can_review_submission(uuid)', 'public.broker_report_scope(uuid,uuid)',
                                      'public.org_report_scope(uuid)')}
PINNED[RM_SIG] = Q30_RM_PIN
Q30_TERM = f'ledger {Q30} present (BACKLOG-4276 q30 must be applied first)'
assert PINNED['public.can_review_submission(uuid)'] == 'f9af201be08e1509986b2f7e4d98c6bc'
NEVER = ('_cloud_todo_apply_op', '_mcp_todo_call', 'FUNCTION public.can_review_submission(', 'FUNCTION public.broker_report_scope(',
         'FUNCTION public.org_report_scope(', 'FUNCTION public.broker_report_submissions_rows_multi(')
ROLES = ('public', 'anon', 'authenticated', 'service_role')


def prosrc(stmt):
    a = stmt.index('$fn$') + 4
    return stmt[a:stmt.index('\n$fn$;', a) + 1]


def fn_only(stmt):
    return stmt[:stmt.index('\n$fn$;') + len('\n$fn$;')]


PINS = {n: md5(prosrc(st)) for n, (_, st) in Q.F.items()}
SIGS = {n: sig for n, (sig, _) in Q.F.items()}
ledger = lambda v: f"EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{v}')"
proc = lambda sig: f"pg_catalog.to_regprocedure({lit(sig)})"


def pin_rows():
    return [f"    ('pinned {k.split('(')[0][7:]}', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {proc(k)}) IS NOT DISTINCT FROM {lit(v)})"
            for k, v in PINNED.items()]


def fn_rows():
    rows = []
    for n, sig in SIGS.items():
        p = f"FROM pg_catalog.pg_proc p WHERE p.oid = {proc(sig)}"
        rows.append(f"    ('{n} body', (SELECT md5(p.prosrc) {p}) IS NOT DISTINCT FROM {lit(PINS[n])})")
        rows.append(f"    ('{n} owner mode config', (SELECT pg_catalog.pg_get_userbyid(p.proowner) = 'postgres' AND p.prosecdef = {str(Q.SECDEF[n]).lower()}"
                    f" AND p.proconfig = ARRAY['search_path=\"\"'] {p}) IS TRUE)")
        for r in ROLES:
            want = Q.EXEC[n] and r == 'authenticated'
            rows.append(f"    ('{n} execute {r}', has_function_privilege({lit(r)}, {proc(sig)}, 'EXECUTE') = {str(want).lower()})")
    return rows


ALLPRIV = 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER'
WRITEPRIV = 'INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER'


def table_rows():
    rows = []
    for t in Q.TABLES:
        short = t.split('.')[1]
        rows += [f"    ('{short} rls', (SELECT c.relrowsecurity FROM pg_catalog.pg_class c WHERE c.oid = pg_catalog.to_regclass({lit(t)})) IS TRUE)",
                 f"    ('{short} anon none', NOT has_table_privilege('anon', {lit(t)}, {lit(ALLPRIV)}))",
                 f"    ('{short} service_role none', NOT has_table_privilege('service_role', {lit(t)}, {lit(ALLPRIV)}))",
                 f"    ('{short} authenticated select only', has_table_privilege('authenticated', {lit(t)}, 'SELECT')"
                 f" AND NOT has_table_privilege('authenticated', {lit(t)}, {lit(WRITEPRIV)}))",
                 f"    ('{short} policy', (SELECT count(*) FROM pg_catalog.pg_policies p WHERE p.schemaname = 'public' AND p.tablename = {lit(short)}) = 1"
                 f" AND EXISTS (SELECT 1 FROM pg_catalog.pg_policies p WHERE p.schemaname = 'public' AND p.tablename = {lit(short)}"
                 f" AND p.policyname = {lit(short + '_select')} AND p.cmd = 'SELECT' AND p.roles = '{{authenticated}}' AND p.permissive = 'PERMISSIVE'))"]
    return rows


def check_block(tag, rows, msg):
    return (f"DO ${tag}$\nDECLARE bad text[];\nBEGIN\n"
            "  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n" + ',\n'.join(rows) + "\n  ) c(k, ok)\n"
            "   WHERE c.ok IS NOT TRUE;\n"
            "  IF bad IS NOT NULL THEN\n"
            f"    RAISE EXCEPTION '{msg}: %', bad;\n"
            "  END IF;\nEND\n" f"${tag}$;\n")


MEMBER_KEY = ("EXISTS (SELECT 1 FROM pg_catalog.pg_index i WHERE i.indrelid = pg_catalog.to_regclass('public.organization_members')"
              " AND i.indisunique AND i.indpred IS NULL AND i.indexprs IS NULL AND i.indnkeyatts = 2"
              " AND (SELECT array_agg(a.attname::text ORDER BY a.attname::text) FROM pg_catalog.pg_attribute a"
              " WHERE a.attrelid = i.indrelid AND a.attnum = ANY (i.indkey::int2[])) = ARRAY['organization_id', 'user_id'])")

PRE_ROWS = ([f"    ('ledger {V} absent', NOT {ledger(V)})", f"    ('ledger {PREV} present', {ledger(PREV)})",
             f"    ('{Q30_TERM}', {ledger(Q30)})"]
            + [f"    ('{t} absent', pg_catalog.to_regclass({lit(t)}) IS NULL)" for t in Q.TABLES]
            + [f"    ('{n} absent', {proc(s)} IS NULL)" for n, s in SIGS.items()]
            + ["    ('organization_members unique (organization_id, user_id)', " + MEMBER_KEY + ")",
               f"    ('member_status_grants_access present', {proc('public.member_status_grants_access(text)')} IS NOT NULL)"]
            + pin_rows())

HEADER = f"""-- ============================================================================
-- Migration {V}: brokerage groups, tables and predicate (BACKLOG-4293 P1)
--
-- Adds (nothing existing changes):
--   public.organization_groups          named groups inside one brokerage (archived_at: archived, kept)
--   public.organization_group_members   who is in a group as agent, broker or admin; composite foreign keys to the
--                                       group (same brokerage) and to organization_members (ON DELETE CASCADE)
--   RLS on both, SELECT only for authenticated (no INSERT / UPDATE / DELETE / TRUNCATE for anon or authenticated)
--   public.create_organization_group, rename_organization_group, archive_organization_group,
--     set_organization_group_members: SECURITY DEFINER, the caller must be an active admin or IT admin of the
--     group's brokerage (checked inside); EXECUTE authenticated only
--   public.can_review_submission_of(org, submitter): can_review_submission(org) AND the group clause for auth.uid();
--     SECURITY DEFINER, EXECUTE authenticated only. Not yet called by any policy or function (P2 wires it). The clause
--     is true for the caller's own submissions, so there the predicate equals can_review_submission(org).
--   public.my_reviewed_organization_groups(): the live groups the caller reviews; SECURITY DEFINER, EXECUTE
--     authenticated only. The membership SELECT policy reads it.
--   public._org_group_clause, public._org_group_admin_ok: internal, EXECUTE for nobody but their owner
-- can_review_submission, broker_report_scope, org_report_scope and broker_report_submissions_rows_multi are not
--   redefined; their bodies are checked unchanged before and after.
-- Locks: creating the foreign keys takes SHARE ROW EXCLUSIVE on public.organizations and public.organization_members
--   for the length of the transaction (lock_timeout 3 s).
-- Order: pre-check; tables, groups policy, grants; functions; membership policy; post-check.
-- Rollback: {REL}/rollback-{V}.sql (drops every group and membership row).
-- Generated by {REL}/gen.py; do not hand-edit.
-- ============================================================================

SET LOCAL lock_timeout = '3s';
"""

PRE = (f"DO $pre4293p1$\nDECLARE bad text[];\nBEGIN\n"
       "  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n" + ',\n'.join(PRE_ROWS) + "\n  ) c(k, ok)\n"
       "   WHERE c.ok IS NOT TRUE;\n"
       "  IF bad IS NOT NULL THEN\n"
       f"    RAISE EXCEPTION 'MIGRATION {V} REFUSED, nothing changed: %', bad;\n"
       "  END IF;\nEND\n$pre4293p1$;\n")

POST = check_block('post4293p1', table_rows() + fn_rows() + pin_rows(), f'POST-CHECK {V} FAILED')
FUNCS = ''.join(st for _, st in Q.F.values())


def migration(funcs=FUNCS, tables=Q.TABLES_SQL):
    return (HEADER + '\n' + PRE + '\n'
            + '-- ============================================================================ tables, policies, grants\n'
            + tables + '\n'
            + '-- ============================================================================ functions\n'
            + funcs + '\n'
            + '-- ============================================================================ the membership read policy\n'
            + Q.MEMBERS_POLICY + '\n'
            + '-- ============================================================================ post-check\n' + POST)


MIGRATION = migration()
MIG_MD5 = md5(MIGRATION)

APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen.py; do not hand-edit) marker: pre4293g1\n"
         f"-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n"
         "-- Re-run: the pre-check refuses (the ledger row and the tables are present).\n\n"
         + MIGRATION + "\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
         f"VALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

RB_PRE_ROWS = ([f"    ('{n} at this migration''s body', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {proc(s)}) IS NOT DISTINCT FROM {lit(PINS[n])})"
                for n, s in SIGS.items()]
               + [f"    ('{t} present', pg_catalog.to_regclass({lit(t)}) IS NOT NULL)" for t in Q.TABLES]
               + [f"    ('no later version in the ledger', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}'))"])
RB_PRE = (f"DO $pre4293p1rb$\nDECLARE bad text[];\nBEGIN\n"
          "  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n" + ',\n'.join(RB_PRE_ROWS) + "\n  ) c(k, ok)\n"
          "   WHERE c.ok IS NOT TRUE;\n"
          "  IF bad IS NOT NULL THEN\n"
          f"    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;\n"
          "  END IF;\nEND\n$pre4293p1rb$;\n")
RB_POST = check_block('post4293p1rb', [f"    ('{t} gone', pg_catalog.to_regclass({lit(t)}) IS NULL)" for t in Q.TABLES]
                      + [f"    ('{n} gone', {proc(s)} IS NULL)" for n, s in SIGS.items()]
                      + [f"    ('no ledger row', NOT {ledger(V)})"] + pin_rows(), f'POST-CHECK ROLLBACK {V} FAILED')


def drop_sig(sig):
    name, args = sig[:-1].split('(')
    return f"DROP FUNCTION {name}({', '.join(args.split(',')) if args else ''});\n"


# the membership policy calls my_reviewed_organization_groups and the groups policy reads organization_group_members
# (dependencies): both policies go first, then the functions, then the tables
DROPS = 'DROP POLICY organization_group_members_select ON public.organization_group_members;\n' + \
    'DROP POLICY organization_groups_select ON public.organization_groups;\n' + \
    ''.join(drop_sig(SIGS[n]) for n in reversed(list(SIGS))) + \
    'DROP TABLE public.organization_group_members;\nDROP TABLE public.organization_groups;\n'


def rollback(drops=DROPS):
    return (f"-- rollback-{V}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
            f"-- Undoes {MIG}: drops its functions and both tables (every group and membership row is lost) and deletes the\n"
            "-- ledger row. Pre-check: every function at the body this migration wrote, both tables present, no later\n"
            "-- version in the ledger. Else nothing changes.\n"
            "SET LOCAL lock_timeout = '3s';\n" + RB_PRE + '\n' + drops
            + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';\n\n" + RB_POST)


ROLLBACK = rollback()

# ================================================================================================ the read-only post-check
# Run after the apply COMMITS (the migration's own post-check runs inside it, before the ledger row exists). It asserts every
# row of that post-check, the ledger row, and the exact shape and grants of what this migration created. It names only the
# objects of this migration (and the bodies it pins), so later or unrelated migrations do not turn it red.
#
# The deparsed text of a policy exists only on a server. The md5s come back in the answer (policy_md5); once read from a
# committed apply they go into POLICY_MD5 and are asserted. None = not read yet: reported in policies_unpinned.
POLICY_MD5 = {'organization_groups_select.qual': None, 'organization_group_members_select.qual': None}
squeeze = lambda col: rf"md5(regexp_replace(replace({col}, 'public.', ''), '\s+', ' ', 'g'))"   # the same under every search_path


def policy_md5(table, name, col='qual'):
    return f"(SELECT {squeeze('p.' + col)} FROM pg_catalog.pg_policies p WHERE p.schemaname = 'public' AND p.tablename = {lit(table)} AND p.policyname = {lit(name)})"


def exact_acl(kind, obj, want):
    """the grants beside the owner's are exactly `want` (role:privilege); a NULL acl counts as its built-in default"""
    cat, col, own, oid = (('pg_class', 'relacl', 'relowner', f"pg_catalog.to_regclass({lit(obj)})") if kind == 'r'
                          else ('pg_proc', 'proacl', 'proowner', proc(obj)))
    arr_ = 'ARRAY[' + ', '.join(lit(w) for w in sorted(want)) + ']::text[]'
    return (f"{oid} IS NOT NULL AND (SELECT coalesce(array_agg(g.x ORDER BY g.x COLLATE \"C\"), ARRAY[]::text[]) FROM (SELECT (CASE WHEN a.grantee = 0 THEN 'PUBLIC'"
            f" ELSE pg_catalog.pg_get_userbyid(a.grantee)::text END) || ':' || a.privilege_type AS x FROM pg_catalog.{cat} o"
            f" CROSS JOIN LATERAL pg_catalog.aclexplode(coalesce(o.{col}, pg_catalog.acldefault('{kind}', o.{own}))) a"
            f" WHERE o.oid = {oid} AND a.grantee <> o.{own}) g) = {arr_}")


VOL = {'STABLE': 's', 'VOLATILE': 'v', 'IMMUTABLE': 'i'}


def volatility(stmt):
    return VOL[re.search(r'\b(STABLE|VOLATILE|IMMUTABLE)\b', stmt.split('$fn$')[0]).group(1)]


# keys, constraints and indexes by name (declared here; the static rule reads the named ones back from the migration text)
SHAPE = {
    'organization_groups': (['organization_groups_name_check', 'organization_groups_org_id_key', 'organization_groups_organization_id_fkey', 'organization_groups_pkey'],
                            ['organization_groups_live_name_key', 'organization_groups_org_id_key', 'organization_groups_org_live_idx', 'organization_groups_pkey']),
    'organization_group_members': (['organization_group_members_group_fkey', 'organization_group_members_member_fkey', 'organization_group_members_pkey',
                                    'organization_group_members_role_check'],
                                   ['organization_group_members_org_user_idx', 'organization_group_members_pkey']),
}
POLICY_PARTS = {   # words the deparsed text of each arm must hold
    'organization_groups_select': ['organization_members', 'member_status_grants_access', 'it_admin', 'organization_group_members', r'uid\(\)'],
    'organization_group_members_select': ['organization_members', 'member_status_grants_access', 'it_admin', r'my_reviewed_organization_groups\(\)', r'uid\(\)'],
}


def columns(t):
    body = Q.TABLES_SQL.split(f'CREATE TABLE {t} (\n')[1].split('\n);')[0]
    types = {'timestamptz': 'timestamp with time zone'}
    return [f"{n} {types.get(ty, ty)}{' not null' if 'NOT NULL' in r or 'PRIMARY KEY' in r else ''}"
            for n, ty, r in re.findall(r'^  (?!CONSTRAINT|CHECK)(\w+) +(uuid|text|timestamptz)\b(.*)$', body, re.M)]


def shape_rows():
    rows = []
    for t in Q.TABLES:
        short = t.split('.')[1]
        oid = f"pg_catalog.to_regclass({lit(t)})"
        cons, idx = SHAPE[short]
        rows += [f"    ('{short} owner, RLS on, not forced', (SELECT c.relrowsecurity AND NOT c.relforcerowsecurity AND pg_catalog.pg_get_userbyid(c.relowner) = 'postgres'"
                 f" FROM pg_catalog.pg_class c WHERE c.oid = {oid}) IS TRUE)",
                 f"    ('{short} exact grants', {exact_acl('r', t, ['authenticated:SELECT'])})",
                 f"    ('{short} columns', (SELECT string_agg(a.attname::text || ' ' || pg_catalog.format_type(a.atttypid, a.atttypmod) || CASE WHEN a.attnotnull THEN ' not null' ELSE '' END, ', ' ORDER BY a.attnum)"
                 f" FROM pg_catalog.pg_attribute a WHERE a.attrelid = {oid} AND a.attnum > 0 AND NOT a.attisdropped) IS NOT DISTINCT FROM {lit(', '.join(columns(t)))})",
                 f"    ('{short} constraints', (SELECT string_agg(k.conname::text, ', ' ORDER BY k.conname::text COLLATE \"C\") FROM pg_catalog.pg_constraint k"
                 f" WHERE k.conrelid = {oid} AND k.contype IN ('p', 'u', 'c', 'f') AND k.convalidated) IS NOT DISTINCT FROM {lit(', '.join(sorted(cons)))})",
                 f"    ('{short} indexes', (SELECT string_agg(i.relname::text, ', ' ORDER BY i.relname::text COLLATE \"C\") FROM pg_catalog.pg_index x JOIN pg_catalog.pg_class i ON i.oid = x.indexrelid"
                 f" WHERE x.indrelid = {oid} AND x.indisvalid) IS NOT DISTINCT FROM {lit(', '.join(sorted(idx)))})"]
        for part in POLICY_PARTS[short + '_select']:
            rows.append(f"    ('{short}_select policy names {part.replace(chr(92), '')}', (SELECT p.qual FROM pg_catalog.pg_policies p WHERE p.schemaname = 'public' AND p.tablename = {lit(short)}"
                        f" AND p.policyname = {lit(short + '_select')}) ~ {lit(part)})")
    rows.append("    ('member foreign key cascades', (SELECT k.confdeltype = 'c' AND k.confupdtype = 'c' FROM pg_catalog.pg_constraint k"
                " WHERE k.conrelid = pg_catalog.to_regclass('public.organization_group_members') AND k.conname = 'organization_group_members_member_fkey') IS TRUE)")
    for n, sig in SIGS.items():
        rows.append(f"    ('{n} volatility', (SELECT p.provolatile = '{volatility(Q.F[n][1])}' FROM pg_catalog.pg_proc p WHERE p.oid = {proc(sig)}) IS TRUE)")
        rows.append(f"    ('{n} exact grants', {exact_acl('f', sig, ['authenticated:EXECUTE'] if Q.EXEC[n] else [])})")
    return rows


def by_oid(rows):
    """a missing table must give a red row, not an error: has_table_privilege by oid (NULL when absent), not by name"""
    return [re.sub(r"(has_table_privilege\('\w+', )('public\.\w+')", r'\1pg_catalog.to_regclass(\2)::oid', r) for r in rows]


def postcheck_text(version, gen_name, rows, pols, pins):
    """one row: all_ok, the number of checks, the names that failed, the policy md5s and which of them are not pinned yet"""
    rows = by_oid(rows) + [f"    ('ledger {version} present', {ledger(version)})"]
    exprs = {f'{n}.{c}': policy_md5(t, n, c) for t, n, c in pols}
    rows += [f"    ('policy text {k}', {e} IS NOT DISTINCT FROM {lit(pins[k])})" for k, e in exprs.items() if pins[k]]
    free = ', '.join(lit(k) for k in exprs if not pins[k])
    return (f"-- postcheck-{version}.sql (generated by {REL}/{gen_name}; do not hand-edit). Read-only; run right after apply-{version}.sql commits.\n"
            "-- One row. Pass: all_ok = true and failed = {}. policy_md5 is read from the server; record it.\n"
            "SELECT bool_and(c.ok IS TRUE) AS all_ok,\n  count(*) AS checks,\n"
            "  coalesce(array_agg(c.k ORDER BY c.k) FILTER (WHERE c.ok IS NOT TRUE), ARRAY[]::text[]) AS failed,\n"
            "  jsonb_build_object(\n" + ',\n'.join(f"    {lit(k)}, {e}" for k, e in exprs.items()) + ") AS policy_md5,\n"
            f"  ARRAY[{free}]::text[] AS policies_unpinned\n"
            "FROM (VALUES\n" + ',\n'.join(rows) + "\n) c(k, ok);\n")


POSTCHECK = postcheck_text(V, 'gen.py', table_rows() + fn_rows() + pin_rows() + shape_rows(),
                           [('organization_groups', 'organization_groups_select', 'qual'), ('organization_group_members', 'organization_group_members_select', 'qual')], POLICY_MD5)


def acls_of(mig):
    """role:privilege per object, read from the REVOKE ALL / GRANT lines of a migration (not from the declarations)"""
    out = {}
    for kind, obj in re.findall(r'^REVOKE ALL ON (TABLE|FUNCTION) (\S+?(?:\([^)]*\))?) FROM PUBLIC, anon, authenticated, service_role;$', mig, re.M):
        out[(kind, obj.replace(', ', ','))] = []
    for priv, kind, obj, role in re.findall(r'^GRANT (\w+) ON (TABLE|FUNCTION) (\S+?(?:\([^)]*\))?) TO (\w+);$', mig, re.M):
        out.setdefault((kind, obj.replace(', ', ',')), []).append(f'{role}:{priv}')
    return out


def postcheck_problems(pc, mig, version, tag):
    """the read-only file against the migration text: same checks, exact grants, one SELECT, no write"""
    bad = []
    code = '\n'.join(l for l in pc.split('\n') if not l.startswith('--'))
    bare = re.sub(r"'(?:[^']|'')*'", "''", code)
    if not code.startswith('SELECT ') or bare.count(';') != 1 or not bare.endswith(';\n'):
        bad.append('postcheck: not one SELECT statement')
    if re.search(r'\b(INSERT|UPDATE|DELETE|TRUNCATE|CREATE|ALTER|DROP|GRANT|REVOKE|DO|SET|CALL|LOCK|COPY|INTO|EXECUTE)\b', bare):
        bad.append('postcheck: not read-only')
    inside = mig.split(f'DO ${tag}$')[1].split('(VALUES\n')[1].split('\n  ) c(k, ok)')[0].split(',\n    (')
    lines = set(re.split(r',\n    \(', code.split('FROM (VALUES\n    (')[1].split('\n) c(k, ok)')[0]))
    for r in by_oid([inside[0].removeprefix('    (')] + inside[1:]):
        if r not in lines:
            bad.append(f"postcheck: lacks the migration's own check {r[:80]}")
    if f"('ledger {version} present', {ledger(version)})" not in code:
        bad.append('postcheck: the ledger row is not asserted')
    for (kind, obj), want in acls_of(mig).items():
        if exact_acl('r' if kind == 'TABLE' else 'f', obj, want) not in code:
            bad.append(f'postcheck: the grants of {obj} are not asserted as exactly {want or "none"}')
    names = re.findall(r"^    \('((?:[^']|'')+)', ", code, re.M)
    if len(set(names)) != len(names):
        bad.append('postcheck: duplicate check names')
    return bad


def shape_problems(mig):
    bad = []
    tabs = mig.split('$pre4293p1$;')[1]
    named = set(re.findall(r'\bCONSTRAINT (\w+)', tabs)) | set(re.findall(r'CREATE (?:UNIQUE )?INDEX (\w+)', tabs))
    have = {x for c, i in SHAPE.values() for x in c + i}
    if named - have or have - named != {'organization_groups_pkey', 'organization_groups_organization_id_fkey'}:   # the two unnamed ones
        bad.append(f'postcheck: constraint / index names do not match the migration: {sorted(named ^ have)}')
    return bad


# ================================================================================================ the harness
MARK = 'GROUPS-ANSWER'
TIMEOUT = '45s'
SKIP_AFTER_S = 38

# personas: (org, key, org role[, license status]); SL has a user row and no membership (left the brokerage); PA and
# BXP own a personal org. BXA / BXI / BXP: A's brokers who are admin / it_admin of ANOTHER organization (OX a brokerage,
# OQ BXP's personal one): the wide arm must stay inside p_org. BS / ADS: a suspended group broker and a suspended admin.
MEMBERS = [('OG', 'AD', 'admin'), ('OG', 'IT', 'it_admin'), ('OG', 'BA', 'broker'), ('OG', 'BB', 'broker'), ('OG', 'BN', 'broker'),
           ('OG', 'BAG', 'broker'), ('OG', 'BC', 'broker'), ('OG', 'AGB', 'agent'), ('OG', 'AG', 'agent'), ('OG', 'SA', 'agent'),
           ('OG', 'SB', 'agent'), ('OG', 'SN', 'agent'), ('OG', 'S2', 'agent'), ('OG', 'SC', 'agent'),
           ('OZ', 'ADZ', 'admin'), ('OZ', 'BZ', 'broker'), ('OZ', 'AZ', 'agent'),
           ('OE', 'BE', 'broker'), ('OE', 'AE', 'agent'), ('OP', 'PA', 'admin'),
           ('OG', 'BXA', 'broker'), ('OX', 'BXA', 'admin'), ('OG', 'BXI', 'broker'), ('OX', 'BXI', 'it_admin'),
           ('OG', 'BXP', 'broker'), ('OQ', 'BXP', 'admin'),
           ('OG', 'BS', 'broker', 'suspended'), ('OG', 'ADS', 'admin', 'suspended')]
MEMBERS = [m if len(m) == 4 else m + ('active',) for m in MEMBERS]
USERS = sorted({m[1] for m in MEMBERS} | {'SL'})
ORGS = ['OG', 'OZ', 'OE', 'OP', 'OX', 'OQ']
PERSONAL = {'OP': 'PA', 'OQ': 'BXP'}
KEYS = USERS + ORGS
# groups (set through the functions as AD / ADZ, except AGB, written directly: an org agent the function refuses as broker)
GROUPS = {'GA': ('OG', 'Group A', [('BA', 'broker'), ('BAG', 'agent'), ('SA', 'agent'), ('S2', 'agent'), ('AG', 'agent'),
                                     ('BXA', 'broker'), ('BXI', 'broker'), ('BXP', 'broker'), ('BS', 'broker')]),
          'GB': ('OG', 'Group B', [('BB', 'broker'), ('SB', 'agent'), ('S2', 'agent')]),
          'GC': ('OG', 'Group C', [('BC', 'broker'), ('SC', 'agent')]),          # archived after its members are set
          'GZ': ('OZ', 'Group Z', [('BZ', 'broker'), ('AZ', 'agent')])}          # archived: OZ has groups, none live

# THE SPECIFICATION (the owner's rulings 1-5, pm_comments 9696b5e1): can_review_submission_of(org, submitter) per viewer. None = NULL submitter.
T, F_ = True, False
# Owner ruling q40 (pm_comments d995d169): an active broker / admin always reviews his OWN submission, groups or not; an
# agent never does (the gate). BN, BC and BS are also submitters: no group, archived group only, suspended.
SUBS = {'OG': ['SA', 'SB', 'SN', 'S2', 'SC', 'SL', 'BA', 'BN', 'BC', 'BS', None], 'OZ': ['AZ', 'BZ', 'SL', None], 'OE': ['AE', 'BE', None]}
TRUTH = {
    'OG': {'AD': [T] * 11, 'IT': [T] * 11,
           # A's broker: A's members (SA, S2, BA himself, BS); not B, no group, archived C, left
           'BA': [T, F_, F_, T, F_, F_, T, F_, F_, T, F_],
           'BB': [F_, T, F_, T] + [F_] * 7,        # B's broker: SB, S2
           'BN': [F_] * 7 + [T, F_, F_, F_],       # broker in no group: his own only
           'BAG': [F_] * 11,                       # org broker sitting in A as agent: reviews no one else
           'BC': [F_] * 8 + [T, F_, F_],           # broker of archived C: his own only
           'AGB': [F_] * 11,                       # org agent given group_role broker (written directly): can_review false
           'AG': [F_] * 11, 'BZ': [F_] * 11,       # agent; another brokerage's broker
           'SA': [F_] * 11,                        # an agent, his own submission included: never a reviewer
           # A's brokers who are admin / it_admin elsewhere: exactly A's broker row (the wide arm is p_org's only)
           **{_b: [T, F_, F_, T, F_, F_, T, F_, F_, T, F_] for _b in ('BXA', 'BXI', 'BXP')},
           # suspended: nothing. The CRO:gate (can_review_submission: member_status_grants_access) gives this; the
           # clause has no licence check (its wide arm alone would answer true for ADS, its own arm for BS on himself)
           'BS': [F_] * 11, 'ADS': [F_] * 11},
    'OZ': {'ADZ': [T] * 4, 'BZ': [T] * 4, 'AZ': [F_] * 4, 'AD': [F_] * 4},   # only an archived group: as today
    'OE': {'BE': [T] * 3, 'AE': [F_] * 3},                                     # never had a group: as today
}
for _o, _vs in TRUTH.items():
    for _v, _row in _vs.items():
        assert len(_row) == len(SUBS[_o]), (_o, _v)
skey = lambda s: 'NULL' if s is None else s
TT = {f'TT_{o}_{v}_{skey(s)}': (o, v, s, want) for o, vs in TRUTH.items() for v, row in vs.items() for s, want in zip(SUBS[o], row)}
ZERO = {f'Z_{o}_{v}': (o, v) for o in ('OZ', 'OE') for v in TRUTH[o]}   # = can_review_submission(org), every submitter

# membership rows a viewer reads in one group (RLS). A reviewer: every row of the live group he reviews. Anyone else who is
# in the group: his own row only, as before the ruling. AGB's row is written directly on top of Group A's set.
NROWS = {g: len(ms) + (1 if g == 'GA' else 0) for g, (_, _, ms) in GROUPS.items()}
ROSTER = {
    'R_roster_reviewer_own_group': ('BA', 'GA', NROWS['GA']),
    'R_roster_reviewer_other_group': ('BA', 'GB', 0),
    'R_roster_reviewer_b': ('BB', 'GB', NROWS['GB']),
    'R_roster_reviewer_b_not_a': ('BB', 'GA', 0),
    'R_roster_reviewer_admin_elsewhere': ('BXA', 'GB', 0),        # admin of another brokerage: still A only
    'R_roster_agent_member': ('SA', 'GA', 1),                     # a member who is no reviewer: his own row
    'R_roster_broker_listed_as_agent': ('BAG', 'GA', 1),
    'R_roster_agent_listed_as_broker': ('AGB', 'GA', 1),          # an org agent: no reviewer (can_review_submission)
    'R_roster_suspended_reviewer': ('BS', 'GA', 1),
    'R_roster_archived_group_reviewer': ('BC', 'GC', 1),
    'R_roster_no_group_broker': ('BN', 'GA', 0),
    'R_roster_other_brokerage': ('BZ', 'GA', 0),
    'R_roster_admin': ('AD', 'GA', NROWS['GA']),
    'R_roster_it_admin': ('IT', 'GB', NROWS['GB']),
}

HELPERS = r"""-- harness helpers (temporary objects; dropped with the transaction). plpgsql wherever a new object is named, and
-- every new object only inside EXECUTE: nothing is resolved before the unit has applied the migration.
CREATE TEMP TABLE t_fx (k text PRIMARY KEY, v uuid) ON COMMIT DROP;
CREATE FUNCTION pg_temp.f(k text) RETURNS uuid LANGUAGE sql STABLE AS $h$ SELECT v FROM pg_temp.t_fx WHERE t_fx.k = f.k $h$;
CREATE FUNCTION pg_temp.s(k text) RETURNS text LANGUAGE sql STABLE AS $h$ SELECT v::text FROM pg_temp.t_fx WHERE t_fx.k = s.k $h$;
CREATE FUNCTION pg_temp.put(k text, v uuid) RETURNS uuid LANGUAGE sql AS $h$
  INSERT INTO pg_temp.t_fx VALUES (k, v) ON CONFLICT (k) DO UPDATE SET v = excluded.v RETURNING v
$h$;
CREATE FUNCTION pg_temp.j(t text) RETURNS jsonb LANGUAGE plpgsql IMMUTABLE AS $h$
BEGIN RETURN t::jsonb; EXCEPTION WHEN OTHERS THEN RETURN to_jsonb(t); END $h$;
CREATE FUNCTION pg_temp.pass(c boolean, detail text) RETURNS text LANGUAGE sql IMMUTABLE AS $h$
  SELECT CASE WHEN coalesce(c, false) THEN 'PASS' ELSE 'FAIL: ' || coalesce(left(detail, 300), '-') END
$h$;
CREATE FUNCTION pg_temp.api_claims(u uuid, r text) RETURNS void LANGUAGE plpgsql AS $h$
BEGIN
  PERFORM set_config('request.jwt.claims', CASE WHEN u IS NULL THEN json_build_object('role', r)::text
                                                ELSE json_build_object('sub', u, 'role', r)::text END, true);
  PERFORM set_config('request.jwt.claim.sub', coalesce(u::text, ''), true);
  PERFORM set_config('request.jwt.claim.role', r, true);
END $h$;
-- One SELECT as an API role with the user's claims, in its own subtransaction: its single value as text, or 'ERR <state> <msg>'.
CREATE FUNCTION pg_temp.call_as(u uuid, q text, r text) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE j jsonb;
BEGIN
  BEGIN
    PERFORM pg_temp.api_claims(u, r);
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
-- w: a product call (expression e) as user k, authenticated; anon: the same with no user, as anon
CREATE FUNCTION pg_temp.w(k text, e text) RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN RETURN pg_temp.j(pg_temp.call_as(pg_temp.f(k), 'SELECT to_jsonb(' || e || ')', 'authenticated')); END $h$;
CREATE FUNCTION pg_temp.anon(e text) RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN RETURN pg_temp.j(pg_temp.call_as(NULL, 'SELECT to_jsonb(' || e || ')', 'anon')); END $h$;
-- cro / crs: can_review_submission_of(org, submitter) and can_review_submission(org) as viewer v: 'true' / 'false' / 'ERR ...'
CREATE FUNCTION pg_temp.cro(v text, o text, sb text) RETURNS text LANGUAGE plpgsql AS $h$
BEGIN
  RETURN pg_temp.call_as(pg_temp.f(v), format('SELECT to_jsonb(public.can_review_submission_of(%L::uuid, %s))', pg_temp.s(o),
                                              CASE WHEN sb IS NULL THEN 'NULL::uuid' ELSE format('%L::uuid', pg_temp.s(sb)) END), 'authenticated');
END $h$;
CREATE FUNCTION pg_temp.crs(v text, o text) RETURNS text LANGUAGE plpgsql AS $h$
BEGIN
  RETURN pg_temp.call_as(pg_temp.f(v), format('SELECT to_jsonb(public.can_review_submission(%L::uuid))', pg_temp.s(o)), 'authenticated');
END $h$;
-- mem: a members argument for set_organization_group_members, from 'KEY:role,KEY:role'
CREATE FUNCTION pg_temp.mem(spec text) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE out jsonb := '[]'; x text;
BEGIN
  IF spec <> '' THEN
    FOREACH x IN ARRAY string_to_array(spec, ',') LOOP
      out := out || jsonb_build_array(jsonb_build_object('user_id', pg_temp.s(split_part(x, ':', 1)), 'group_role', split_part(x, ':', 2)));
    END LOOP;
  END IF;
  RETURN format('%L::jsonb', out::text);
END $h$;
-- q1: one query as postgres (dynamic), its single value as jsonb, or the error as a jsonb string
CREATE FUNCTION pg_temp.q1(q text) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE j jsonb;
BEGIN
  BEGIN
    EXECUTE q INTO j;
    RETURN j;
  EXCEPTION WHEN OTHERS THEN
    RETURN to_jsonb('ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200));
  END;
END $h$;
CREATE FUNCTION pg_temp.run(stmts text[]) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE s text;
BEGIN
  BEGIN
    FOREACH s IN ARRAY stmts LOOP
      EXECUTE s;
    END LOOP;
    RETURN 'ok';
  EXCEPTION WHEN OTHERS THEN
    RETURN 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 300);
  END;
END $h$;
CREATE FUNCTION pg_temp.fx_check(what text, ok boolean, detail text) RETURNS void LANGUAGE plpgsql AS $h$
BEGIN
  IF ok IS NOT TRUE THEN RAISE EXCEPTION 'FIXTURE % failed: %', what, left(coalesce(detail, '-'), 400); END IF;
END $h$;
-- fp: catalog facts of a function signature (as postgres)
CREATE FUNCTION pg_temp.fp(sig text) RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $h$
DECLARE r jsonb;
BEGIN
  SELECT jsonb_build_object('md5', md5(p.prosrc), 'secdef', p.prosecdef,
         'exec', (SELECT jsonb_object_agg(x, has_function_privilege(x, p.oid, 'EXECUTE'))
                    FROM unnest(ARRAY['public', 'anon', 'authenticated', 'service_role']) x))
    INTO r FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(sig);
  RETURN coalesce(r, '{}'::jsonb);
END $h$;
"""


def fixtures():
    keys = ', '.join(lit(k) for k in KEYS)
    pins = '\n'.join(f"    AND (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {proc(k)}) IS NOT DISTINCT FROM {lit(v)}" for k, v in PINNED.items())
    users = ', '.join(lit(u) for u in USERS)
    orgs = ', '.join(lit(o) for o in ORGS)
    mem = ', '.join(f"(ARRAY[{lit(o)}, {lit(u)}, {lit(r)}, {lit(st)}])" for o, u, r, st in MEMBERS)
    owner = ' '.join(f"WHEN {lit(o)} THEN pg_temp.f({lit(u)})" for o, u in PERSONAL.items())
    return f"""DO $fx$
BEGIN
  -- fixed fixture ids 00000000-0000-4293-8000-<n>, one per key
  PERFORM pg_temp.put(x.k, format('00000000-0000-4293-8000-%s', lpad(to_hex(x.n::int), 12, '0'))::uuid)
     FROM unnest(ARRAY[{keys}]) WITH ORDINALITY x(k, n);
  -- precondition: BACKLOG-4276 q30 is applied on this database first (this kit does not apply it)
  PERFORM pg_temp.fx_check('precondition {Q30} (BACKLOG-4276 q30) in the ledger: apply q30 to this database before sending this kit',
    {ledger(Q30)}, NULL);
  PERFORM pg_temp.fx_check('{PREV} applied, {V} not, no group objects, the pinned bodies',
    {ledger(PREV)}
    AND NOT {ledger(V)}
    AND pg_catalog.to_regclass('public.organization_groups') IS NULL
    AND pg_catalog.to_regprocedure('public.can_review_submission_of(uuid,uuid)') IS NULL
{pins},
    NULL);
  PERFORM pg_temp.fx_check('fixture ids unused',
    NOT EXISTS (SELECT 1 FROM auth.users u WHERE u.id IN (SELECT v FROM pg_temp.t_fx))
    AND NOT EXISTS (SELECT 1 FROM public.organizations o WHERE o.id IN (SELECT v FROM pg_temp.t_fx)), NULL);
  -- DIRECT (GoTrue and the portal write these): users, brokerages, members; triggers off while they are written
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  SELECT pg_temp.f(u), 'fx4293p1-' || lower(u) || '@example.test', 'authenticated', 'authenticated',
         '00000000-0000-0000-0000-000000000000', '{{"provider":"email"}}', '{{}}', now(), now()
    FROM unnest(ARRAY[{users}]) u;
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  SELECT pg_temp.f(u), 'fx4293p1-' || lower(u) || '@example.test', 'email', pg_temp.s(u), 'Fixture 4293 ' || u
    FROM unnest(ARRAY[{users}]) u ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug, personal_owner_user_id)
  SELECT pg_temp.f(o), 'Fixture 4293 ' || o, 'fx4293p1-' || lower(o), CASE o {owner} END
    FROM unnest(ARRAY[{orgs}]) o;
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status, created_at)
  SELECT gen_random_uuid(), pg_temp.f(m[1]), pg_temp.f(m[2]), m[3], m[4], now() - interval '10 days'
    FROM (VALUES {mem}) x(m);
  SET LOCAL session_replication_role = origin;
  PERFORM pg_temp.fx_check('members', (SELECT count(*) FROM public.organization_members m
                                        WHERE m.organization_id IN (SELECT v FROM pg_temp.t_fx)) = {len(MEMBERS)}, NULL);
END
$fx$;
"""


def P(name, cond, detail='NULL'):
    return f"  res := res || jsonb_build_object('{name}', pg_temp.pass({cond}, {detail}));\n"


def r_is(name, call, want_sql, detail='r::text'):
    return f"  r := {call};\n" + P(name, want_sql, detail)


def ok_(r='r'):
    return f"{r} ->> 'ok' = 'true'"


def err(code, r='r'):
    return f"{r} ->> 'error' = '{code}'"


cr = lambda o, n: f"format('public.create_organization_group(%L::uuid, %L)', pg_temp.s('{o}'), {lit(n)})"
rn = lambda g, n: f"format('public.rename_organization_group(%L::uuid, %L)', pg_temp.s('{g}'), {lit(n)})"
ar = lambda g: f"format('public.archive_organization_group(%L::uuid)', pg_temp.s('{g}'))"
sm = lambda g, spec: f"format('public.set_organization_group_members(%L::uuid, %s)', pg_temp.s('{g}'), pg_temp.mem({lit(spec)}))"


def check_body():
    """setup through the product functions, then every check. One text, shared by every unit (pg_temp.checks)."""
    b = ["  -- setup: groups through the product functions, recorded as checks (W_ ...)"]
    out = '\n'.join(b) + '\n'
    for g, (o, nm, _) in GROUPS.items():
        who = 'ADZ' if o == 'OZ' else 'AD'
        out += f"  r := pg_temp.w('{who}', {cr(o, nm)});\n"
        out += P(f'W_create_{g}', ok_(), 'r::text')
        out += f"  PERFORM pg_temp.put('{g}', CASE WHEN r ->> 'group_id' ~ '^[0-9a-f-]{{36}}$' THEN (r ->> 'group_id')::uuid END);\n"
    for g, (o, _, ms) in GROUPS.items():
        who = 'ADZ' if o == 'OZ' else 'AD'
        out += f"  r := pg_temp.w('{who}', {sm(g, ','.join(f'{u}:{role}' for u, role in ms))});\n"
        out += P(f'W_set_{g}', ok_() + f" AND (r ->> 'members')::int = {len(ms)}", 'r::text')
    out += "  -- AGB: an org agent as broker of A, written directly (the function refuses it: W_set_agent_as_broker_refused)\n"
    out += ("  r := pg_temp.q1(format('INSERT INTO public.organization_group_members (organization_id, group_id, user_id, group_role)"
            " VALUES (%L, %L, %L, %L) RETURNING to_jsonb(true)', pg_temp.s('OG'), pg_temp.s('GA'), pg_temp.s('AGB'), 'broker'));\n")
    out += P('W_direct_agb', "r = 'true'::jsonb", 'r::text')
    for g in ('GC', 'GZ'):
        who = 'ADZ' if g == 'GZ' else 'AD'
        out += f"  r := pg_temp.w('{who}', {ar(g)});\n" + P(f'W_archive_{g}', ok_() + " AND r ->> 'already_archived' = 'false'", 'r::text')
    out += "  -- the write functions' refusals\n"
    out += r_is('W_create_it_admin_ok', f"pg_temp.w('IT', {cr('OG', 'Group D')})", ok_())
    out += "  PERFORM pg_temp.put('GD', CASE WHEN r ->> 'group_id' ~ '^[0-9a-f-]{36}$' THEN (r ->> 'group_id')::uuid END);\n"
    out += r_is('W_create_broker_refused', f"pg_temp.w('BA', {cr('OG', 'Group X')})", err('not_allowed'))
    out += r_is('W_create_agent_refused', f"pg_temp.w('AG', {cr('OG', 'Group X')})", err('not_allowed'))
    out += r_is('W_create_other_org_refused', f"pg_temp.w('ADZ', {cr('OG', 'Group X')})", err('not_allowed'))
    out += r_is('W_create_personal_refused', f"pg_temp.w('PA', {cr('OP', 'Group X')})", err('not_allowed'))
    out += r_is('W_create_suspended_admin_refused', f"pg_temp.w('ADS', {cr('OG', 'Group X')})", err('not_allowed'))
    out += r_is('W_create_admin_elsewhere_refused', f"pg_temp.w('BXA', {cr('OG', 'Group X')})", err('not_allowed'))
    out += r_is('W_create_anon_denied', f"pg_temp.anon({cr('OG', 'Group X')})", "r #>> '{}' LIKE 'ERR 42501%'")
    out += r_is('W_name_taken', f"pg_temp.w('AD', {cr('OG', ' group a ')})", err('name_taken'))
    out += r_is('W_name_reused_after_archive', f"pg_temp.w('AD', {cr('OG', 'Group C')})", ok_())
    out += r_is('W_name_invalid', f"pg_temp.w('AD', {cr('OG', '   ')})", err('invalid_name'))
    out += r_is('W_rename_ok', f"pg_temp.w('AD', {rn('GD', 'Group D2')})", ok_())
    out += r_is('W_rename_taken', f"pg_temp.w('AD', {rn('GD', 'GROUP B')})", err('name_taken'))
    out += r_is('W_rename_other_org_refused', f"pg_temp.w('ADZ', {rn('GA', 'Mine')})", err('not_found'))
    out += r_is('W_rename_broker_refused', f"pg_temp.w('BA', {rn('GA', 'Mine')})", err('not_found'))
    out += r_is('W_archive_broker_refused', f"pg_temp.w('BA', {ar('GB')})", err('not_found'))
    out += r_is('W_set_agent_as_broker_refused', f"pg_temp.w('AD', {sm('GD', 'AG:broker')})", err('role_not_allowed'))
    out += r_is('W_set_outsider_refused', f"pg_temp.w('AD', {sm('GD', 'BZ:agent')})", err('member_not_in_org'))
    out += r_is('W_set_duplicate_refused', f"pg_temp.w('AD', {sm('GD', 'SA:agent,SA:broker')})", err('invalid_members'))
    out += r_is('W_set_bad_role_refused', f"pg_temp.w('AD', {sm('GD', 'SA:owner')})", err('invalid_members'))
    out += r_is('W_set_archived_refused', f"pg_temp.w('AD', {sm('GC', 'SA:agent')})", err('archived'))
    out += r_is('W_set_broker_refused', f"pg_temp.w('BA', {sm('GA', 'SA:agent')})", err('not_found'))
    out += f"  r := pg_temp.w('AD', {sm('GD', 'SN:agent')});\n"
    out += r_is('W_set_replaces', f"pg_temp.w('AD', {sm('GD', 'SB:agent')})",
                ok_() + " AND pg_temp.q1(format('SELECT jsonb_agg(m.user_id) FROM public.organization_group_members m WHERE m.group_id = %L::uuid', pg_temp.s('GD')))"
                " = jsonb_build_array(pg_temp.s('SB'))")
    out += f"  r := pg_temp.w('AD', {sm('GD', '')});\n"
    out += r_is('W_set_empty_clears', "pg_temp.q1(format('SELECT to_jsonb(count(*)) FROM public.organization_group_members m WHERE m.group_id = %L::uuid', pg_temp.s('GD')))",
                "r = '0'::jsonb")
    out += r_is('W_direct_insert_refused', "pg_temp.j(pg_temp.call_as(pg_temp.f('AD'), format('INSERT INTO public.organization_groups (organization_id, name) VALUES (%L, %L) RETURNING to_jsonb(id)', pg_temp.s('OG'), 'Direct'), 'authenticated'))",
                "r #>> '{}' LIKE 'ERR 42501%'")
    out += "  -- reads of the new tables (RLS)\n"
    rcount = lambda u, t, o: (f"pg_temp.j(pg_temp.call_as(pg_temp.f('{u}'), format('SELECT to_jsonb(count(*)) FROM {t} x WHERE x.organization_id = %L::uuid', pg_temp.s('{o}')), 'authenticated'))")
    out += r_is('R_admin_reads_all_groups', rcount('AD', 'public.organization_groups', 'OG'), "r = '5'::jsonb")   # A, B, C, D, the new C
    out += r_is('R_broker_reads_own_groups', rcount('BA', 'public.organization_groups', 'OG'), "r = '1'::jsonb")
    out += r_is('R_no_group_broker_reads_none', rcount('BN', 'public.organization_groups', 'OG'), "r = '0'::jsonb")
    out += r_is('R_agent_reads_own_member_rows', rcount('S2', 'public.organization_group_members', 'OG'), "r = '2'::jsonb")
    out += "  -- who reads a group's membership (owner ruling q37 item 4): its reviewers read that group, a member only himself\n"
    for name, (u, g, want) in ROSTER.items():
        gc = f"pg_temp.j(pg_temp.call_as(pg_temp.f('{u}'), format('SELECT to_jsonb(count(*)) FROM public.organization_group_members x WHERE x.group_id = %L::uuid', pg_temp.s('{g}')), 'authenticated'))"
        out += r_is(name, gc, f"r = '{want}'::jsonb")
    out += r_is('R_roster_reviewer_all_rows', rcount('BA', 'public.organization_group_members', 'OG'), f"r = '{NROWS['GA']}'::jsonb")
    out += r_is('R_roster_admin_all_rows', rcount('AD', 'public.organization_group_members', 'OG'), f"r = '{NROWS['GA'] + NROWS['GB'] + NROWS['GC']}'::jsonb")
    out += r_is('R_roster_anon_denied', "pg_temp.j(pg_temp.call_as(NULL, 'SELECT to_jsonb(count(*)) FROM public.organization_group_members', 'anon'))",
                "r #>> '{}' LIKE 'ERR 42501%'")
    out += r_is('R_outsider_reads_none', rcount('BZ', 'public.organization_groups', 'OG'), "r = '0'::jsonb")
    out += r_is('R_anon_reads_nothing', "pg_temp.j(pg_temp.call_as(NULL, 'SELECT to_jsonb(count(*)) FROM public.organization_groups', 'anon'))",
                "r #>> '{}' LIKE 'ERR 42501%'")
    out += "  -- the truth table: can_review_submission_of(org, submitter) as each viewer\n"
    for name, (o, v, s, want) in TT.items():
        sb = 'NULL' if s is None else lit(s)
        out += f"  x := pg_temp.cro('{v}', '{o}', {sb});\n" + P(name, f"x = '{str(want).lower()}'", 'x')
    out += "  -- zero live groups: the predicate equals can_review_submission(org) for every submitter (today's behaviour)\n"
    for name, (o, v) in ZERO.items():
        conds = ' AND '.join(f"pg_temp.cro('{v}', '{o}', {'NULL' if s is None else lit(s)}) = y" for s in SUBS[o])
        out += f"  y := pg_temp.crs('{v}', '{o}');\n" + P(name, f"y IN ('true', 'false') AND {conds}", 'y')
    out += "  -- catalog: every function's body, mode and EXECUTE; the tables' RLS and privileges; the pinned bodies\n"
    for n, sig in SIGS.items():
        ex = json.dumps({r: (Q.EXEC[n] and r == 'authenticated') for r in ROLES}, sort_keys=True)
        out += f"  fp := pg_temp.fp({lit(sig)});\n"
        out += P(f'G_body_{n}', f"fp ->> 'md5' = {lit(PINS[n])}", 'fp::text')
        out += P(f'G_mode_{n}', f"fp -> 'secdef' = '{str(Q.SECDEF[n]).lower()}'::jsonb", 'fp::text')
        out += P(f'G_exec_{n}', f"fp -> 'exec' = {lit(ex)}::jsonb", 'fp::text')
    for t in Q.TABLES:
        short = t.split('.')[1]
        out += P(f'G_rls_{short}', f"(SELECT c.relrowsecurity FROM pg_catalog.pg_class c WHERE c.oid = pg_catalog.to_regclass({lit(t)})) IS TRUE")
        out += P(f'G_table_{short}', f"NOT has_table_privilege('anon', {lit(t)}, {lit(ALLPRIV)}) AND NOT has_table_privilege('service_role', {lit(t)}, {lit(ALLPRIV)}) AND has_table_privilege('authenticated', {lit(t)}, 'SELECT')"
                 f" AND NOT has_table_privilege('authenticated', {lit(t)}, {lit(WRITEPRIV)})")
    for k, v in PINNED.items():
        out += P(f"G_pinned_{k.split('(')[0][7:]}", f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {proc(k)}) IS NOT DISTINCT FROM {lit(v)}")
    out += "  -- a second run refuses (in a subtransaction); then the rollback under test\n"
    out += "  x := pg_temp.run((SELECT v FROM pg_temp.t_sql WHERE k = 'mig'));\n"
    out += P('RB_rerun_refused', f"x LIKE '%MIGRATION {V} REFUSED%'", 'x')
    out += "  x := pg_temp.run((SELECT v FROM pg_temp.t_sql WHERE k = rbkey));\n"
    out += P('RB_ran', "x = 'ok'", 'x')
    out += P('RB_tables_gone', ' AND '.join(f"pg_catalog.to_regclass({lit(t)}) IS NULL" for t in Q.TABLES))
    out += P('RB_functions_gone', ' AND '.join(f"{proc(s)} IS NULL" for s in SIGS.values()))
    out += P('RB_pinned_unchanged', ' AND '.join(f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {proc(k)}) IS NOT DISTINCT FROM {lit(v)}"
                                                 for k, v in PINNED.items()))
    return out


def check_names():
    return re.findall(r"jsonb_build_object\('([A-Z][A-Za-z0-9_]+)', pg_temp\.pass", check_body())


def edit(text, old, new, what):
    n = text.count(old)
    if n != 1:
        raise SystemExit(f'{what}: the anchor matches {n} times, not once: STOP')
    return text.replace(old, new)


def mutations():
    """name -> (extra statements after the committed migration, rollback text, checks that must go red, why, live SQL)"""
    st = {n: fn_only(s) + '\n' for n, (_, s) in Q.F.items()}
    live_body = lambda n, new: f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {proc(SIGS[n])}) = {lit(md5(prosrc(new)))}"

    def fn(name, n, old, new, red, why, live=None):
        s = edit(st[n], old, new, name)
        return name, ([s], ROLLBACK, red, why, live or live_body(n, s))

    C, W, R = '_org_group_clause', '_org_group_admin_ok', 'my_reviewed_organization_groups'
    clause_true = edit(st[C], st[C][st[C].index('$fn$\n') + 5:st[C].index('\n$fn$;')], '  SELECT true', 'M_clause_true')
    out = dict([
        ('M_clause_true', ([clause_true], ROLLBACK, ['TT_OG_BN_SA', 'TT_OG_BA_SB', 'TT_OG_BB_SN', 'TT_OG_BC_SC'],
                           'the group clause replaced by true: every reviewer sees every agent', live_body(C, clause_true))),
        fn('M_archived_counts', C, "                      AND z.archived_at IS NULL)                                                   /*GC:no_groups_live*/",
           "                      )                                                                            /*GC:no_groups_live*/",
           ['TT_OZ_BZ_AZ', 'Z_OZ_BZ'], 'an archived group counts as a group: OZ loses today\'s behaviour'),
        fn('M_archived_grants', C, "                  AND g.archived_at IS NULL                                                        /*GC:live*/\n", '',
           ['TT_OG_BC_SC'], 'an archived group still grants review'),
        fn('M_reviewer_any_role', C, "r.group_role IN ('broker', 'admin')", 'true',
           ['TT_OG_BAG_SA'], 'an org broker sitting in a group as agent reviews the group'),
        fn('M_wide_any_org', C, 'WHERE w.organization_id = p_org AND w.user_id = p_viewer', 'WHERE w.user_id = p_viewer',
           ['TT_OG_BXA_SB', 'TT_OG_BXI_SB', 'TT_OG_BXP_SB'], 'admin or IT admin of ANY organization (e.g. own personal one) is brokerage-wide here'),
        fn('M_admin_not_wide', C, "w.role IN ('admin', 'it_admin')", 'false',
           ['TT_OG_AD_SN', 'TT_OG_IT_SN', 'TT_OG_AD_NULL'], 'brokerage admins and IT admins narrowed to groups'),
        fn('M_zero_arm_dropped', C, "    OR NOT EXISTS (SELECT 1 FROM public.organization_groups z", "    OR false AND NOT EXISTS (SELECT 1 FROM public.organization_groups z",
           ['TT_OE_BE_AE', 'Z_OE_BE', 'TT_OZ_BZ_AZ'], 'a brokerage with no groups loses today\'s behaviour'),
        fn('M_submitter_ignored', C, 'AND a.user_id = p_submitter))', 'AND true))',
           ['TT_OG_BA_SB', 'TT_OG_BA_SN', 'TT_OG_BA_NULL'], 'a group broker reviews every agent of the brokerage'),
        fn('M_viewer_ignored', C, 'AND r.user_id = p_viewer ', 'AND true ',
           ['TT_OG_BN_SA', 'TT_OG_BC_SA'], 'any broker reviews an agent who is in any group'),
        fn('M_gate_dropped', 'can_review_submission_of', "  SELECT public.can_review_submission(p_org_id)                                                    /*CRO:gate*/\n     AND ",
           "  SELECT ", ['TT_OG_AGB_SA', 'TT_OZ_AZ_AZ', 'Z_OZ_AZ', 'TT_OG_BS_SA', 'TT_OG_ADS_SN'], 'the org role gate dropped: an org agent made group broker reviews'),
        fn('M_predicate_invoker', 'can_review_submission_of', 'STABLE SECURITY DEFINER', 'STABLE SECURITY INVOKER',
           ['TT_OG_BA_SA', 'TT_OG_AD_SA', 'G_mode_can_review_submission_of'], 'the predicate runs as the caller: the internal clause is not executable',
           f"(SELECT NOT p.prosecdef FROM pg_catalog.pg_proc p WHERE p.oid = {proc(SIGS['can_review_submission_of'])})"),
        fn('M_own_arm_dropped', C, 'p_submitter IS NOT DISTINCT FROM p_viewer ', 'false ',
           ['TT_OG_BN_BN', 'TT_OG_BC_BC'], 'a broker in no live group loses review of his own submission (ruling q40)'),
        fn('M_own_arm_ungated', 'can_review_submission_of', '  SELECT public.can_review_submission(p_org_id) ', '  SELECT p_submitter IS NOT DISTINCT FROM (SELECT auth.uid()) OR public.can_review_submission(p_org_id) ',
           ['TT_OG_SA_SA', 'TT_OG_BS_BS', 'TT_OZ_AZ_AZ'], 'the own arm outside the role gate: an agent reviews his own submission'),
        fn('M_roster_every_group', R, 'WHERE v.user_id = (SELECT auth.uid()) ', 'WHERE true ',
           ['R_roster_reviewer_other_group', 'R_roster_reviewer_b_not_a', 'R_roster_no_group_broker'], 'a reviewer reads every live group\'s members'),
        fn('M_roster_any_role', R, "v.group_role IN ('broker', 'admin')", 'true',
           ['R_roster_broker_listed_as_agent'], 'a member who is no reviewer of the group reads its members'),
        fn('M_roster_archived', R, 'lg.archived_at IS NULL', 'true',
           ['R_roster_archived_group_reviewer'], 'the reviewer of an archived group reads its members'),
        fn('M_roster_no_gate', R, 'public.can_review_submission(v.organization_id)', 'true',
           ['R_roster_suspended_reviewer', 'R_roster_agent_listed_as_broker'], 'a suspended reviewer or an org agent reads the members'),
        fn('M_writer_any_role', W,"m.role IN ('admin', 'it_admin')", "m.role IN ('admin', 'it_admin', 'broker')",
           ['W_create_broker_refused', 'W_rename_broker_refused', 'W_set_broker_refused'], 'a broker may manage groups'),
        fn('M_writer_any_org', W, 'WHERE m.organization_id = p_org ', 'WHERE true ',
           ['W_create_other_org_refused', 'W_rename_other_org_refused'], 'an admin of another brokerage may manage this one\'s groups'),
        fn('M_writer_personal_ok', W, "       AND o.personal_owner_user_id IS NULL)", "       )",
           ['W_create_personal_refused'], 'groups in a personal organization'),
        fn('M_set_role_unchecked', 'set_organization_group_members', "              WHERE e ->> 'group_role' IN ('broker', 'admin')", "              WHERE false",
           ['W_set_agent_as_broker_refused'], 'an org agent may be made a group broker'),
        fn('M_set_org_unchecked', 'set_organization_group_members', "                                 WHERE m.organization_id = v_org AND m.user_id = (e ->> 'user_id')::uuid)) THEN",
           "                                 WHERE true)) THEN", ['W_set_outsider_refused'], 'no in-brokerage check (the foreign key errors instead of a refusal)'),
        ('M_grant_anon', (['GRANT EXECUTE ON FUNCTION public.can_review_submission_of(uuid, uuid) TO anon;'], ROLLBACK,
                          ['G_exec_can_review_submission_of'], 'the predicate executable by anon',
                          f"has_function_privilege('anon', {proc(SIGS['can_review_submission_of'])}, 'EXECUTE')")),
        ('M_grant_clause', (['GRANT EXECUTE ON FUNCTION public._org_group_clause(uuid, uuid, uuid) TO authenticated;'], ROLLBACK,
                            ['G_exec__org_group_clause'], 'the internal clause (viewer as a parameter) executable by any signed-in user',
                            f"has_function_privilege('authenticated', {proc(SIGS['_org_group_clause'])}, 'EXECUTE')")),
        ('M_table_insert', (['GRANT INSERT, TRUNCATE ON TABLE public.organization_groups TO authenticated;'], ROLLBACK,
                            ['G_table_organization_groups'], 'INSERT and TRUNCATE granted on the table (RLS does not cover TRUNCATE)',
                            "has_table_privilege('authenticated', 'public.organization_groups', 'TRUNCATE')")),
        ('M_rls_off', (['ALTER TABLE public.organization_groups DISABLE ROW LEVEL SECURITY;'], ROLLBACK,
                       ['R_broker_reads_own_groups', 'R_outsider_reads_none', 'G_rls_organization_groups'], 'RLS off on the groups table',
                       "(SELECT c.relrowsecurity FROM pg_catalog.pg_class c WHERE c.oid = pg_catalog.to_regclass('public.organization_groups')) = false")),
        ('M_rb_keeps_fn', ([], rollback(edit(DROPS, 'DROP FUNCTION public.can_review_submission_of(uuid, uuid);\n', '', 'M_rb_keeps_fn')),
                           ['RB_functions_gone'], 'the rollback leaves the predicate behind', 'true')),
    ])
    return out


CALLS = {  # call -> (mutation units after clean, expected seconds, file)
    's0': (['M_clause_true'], '3 to 8', 'harness-4293p1-s0-structure.sql'),
    'c1': (['M_archived_counts', 'M_archived_grants', 'M_reviewer_any_role', 'M_admin_not_wide', 'M_zero_arm_dropped',
            'M_submitter_ignored', 'M_viewer_ignored', 'M_gate_dropped', 'M_predicate_invoker', 'M_wide_any_org'], '8 to 20 (unmeasured)', 'harness-4293p1-controls-1.sql'),
    'c2': (['M_writer_any_role', 'M_writer_any_org', 'M_writer_personal_ok', 'M_set_role_unchecked', 'M_set_org_unchecked',
            'M_grant_anon', 'M_grant_clause', 'M_table_insert', 'M_rls_off', 'M_rb_keeps_fn'], '8 to 20', 'harness-4293p1-controls-2.sql'),
    'c3': (['M_own_arm_dropped', 'M_own_arm_ungated', 'M_roster_every_group', 'M_roster_any_role', 'M_roster_archived', 'M_roster_no_gate'],
           '6 to 16 (unmeasured)', 'harness-4293p1-controls-3.sql'),
}


def head(call):
    units = ', '.join(['clean'] + CALLS[call][0])
    return (f"-- (generated by {REL}/gen.py; do not hand-edit). Many statements sent as one call (one transaction). Ends in RAISE: nothing persists.\n"
            "-- A call that answers HTTP 200 COMMITTED: stop and report.\n"
            f"-- BACKLOG-4293 P1 controls, call {call} (send order s0, c1, c2, c3; stop unless s0 is OK). Expected {CALLS[call][1]} s.\n"
            f"-- Needs: {PREV} APPLIED, {V} NOT applied. Test database only, never production.\n"
            f"-- Units: {units}. Migration {V} md5 {MIG_MD5}.\n"
            f"-- Answer: ERROR P0001 {MARK} <json>; read it with: python3 -I {REL}/gen.py judge <saved answers> [s0]\n"
            f"SET LOCAL statement_timeout = '{TIMEOUT}';\n"
            "SET LOCAL lock_timeout = '3s';\n"
            "SET LOCAL idle_in_transaction_session_timeout = '60s';\n"
            "CREATE TEMP TABLE t_probe (k text PRIMARY KEY, v numeric) ON COMMIT DROP;\n"
            "INSERT INTO pg_temp.t_probe (k, v) VALUES ('t_start', extract(epoch FROM clock_timestamp()));\n")


def checks_fn():
    return ("CREATE FUNCTION pg_temp.checks(rbkey text) RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
            "DECLARE res jsonb := '{}'; r jsonb; fp jsonb; x text; y text;\n"
            "BEGIN\n" + check_body() + "  RETURN res;\nEND $h$;\n")


def unit_fn(u, extra_key, live, rbkey):
    m = "(SELECT v FROM pg_temp.t_sql WHERE k = 'mig')" + (f" || (SELECT v FROM pg_temp.t_sql WHERE k = '{extra_key}')" if extra_key else '')
    return (f"CREATE FUNCTION pg_temp.u_{u.lower()}() RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
            "DECLARE res jsonb := '{}'; applied text; ok boolean;\n"
            "BEGIN\n"
            f"  applied := pg_temp.run({m});\n"
            "  res := res || jsonb_build_object('T_applied', pg_temp.pass(applied = 'ok', applied));\n"
            "  IF applied <> 'ok' THEN RETURN res; END IF;\n"
            f"  EXECUTE {lit('SELECT ' + live)} INTO ok;\n"
            "  res := res || jsonb_build_object('T_live', pg_temp.pass(ok, 'the mutation is not in place'));\n"
            f"  RETURN res || pg_temp.checks({lit(rbkey)});\n"
            "END $h$;\n")


def main_block(call, units):
    out = [f"DO $g4293{call}$",
           "DECLARE res jsonb := '{}'; um jsonb := '{}'; meta jsonb; main_err text; fin text; started numeric; t0 timestamptz;",
           "BEGIN",
           "  SELECT v INTO started FROM pg_temp.t_probe WHERE k = 't_start';",
           f"  meta := jsonb_build_object('call', '{call}', 'migration_md5', '{MIG_MD5}', 'rollback_md5', '{md5(ROLLBACK)}',",
           "    'can_review_md5', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.can_review_submission(uuid)')),",
           "    'fixture_ms', round(((SELECT v FROM pg_temp.t_probe WHERE k = 't_fx1') - (SELECT v FROM pg_temp.t_probe WHERE k = 't_fx0')) * 1000, 2));"]
    for u in units:
        out += [f"  -- unit {u}",
                f"  IF extract(epoch FROM clock_timestamp()) - started > {SKIP_AFTER_S} THEN",
                f"    res := res || jsonb_build_object('{u}', 'SKIPPED: the call has run ' || round(extract(epoch FROM clock_timestamp()) - started, 1) || ' s');",
                "  ELSE",
                "    t0 := clock_timestamp();",
                "    BEGIN",
                *([] if u == 'clean' else [f"      RAISE NOTICE 'MUTATION APPLIED {u}';"]),
                f"      res := res || jsonb_build_object('{u}', pg_temp.u_{u.lower()}());",
                "      RAISE EXCEPTION 'undo-unit';",
                "    EXCEPTION WHEN OTHERS THEN",
                f"      IF SQLERRM <> 'undo-unit' THEN res := res || jsonb_build_object('{u}', 'ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 300)); END IF;",
                "    END;",
                f"    um := um || jsonb_build_object('{u}', round(extract(epoch FROM clock_timestamp() - t0) * 1000, 1));",
                "  END IF;"]
    out += ["  BEGIN",
            "    fin := jsonb_build_object('meta', meta || jsonb_build_object('unit_ms', um, 'total_s', round(extract(epoch FROM clock_timestamp()) - started, 3)),",
            "                              'main_err', main_err, 'units', res)::text;",
            "  EXCEPTION WHEN OTHERS THEN",
            f"    fin := jsonb_build_object('meta', jsonb_build_object('call', '{call}'), 'main_err', 'answer assembly: ' || SQLERRM)::text;",
            "  END;",
            f"  RAISE EXCEPTION '{MARK} %', fin;",
            f"END\n$g4293{call}$;\n"]
    return '\n'.join(out)


def call_text(call):
    muts = mutations()
    units = ['clean'] + CALLS[call][0]
    store = {'mig': (MIGRATION, '$m$'), 'rb': (ROLLBACK, '$r$')}
    fns = unit_fn('clean', None, 'true', 'rb')
    for u in units[1:]:
        extra, rbt, _, _, live = muts[u]
        rbkey = 'rb'
        if rbt != ROLLBACK:
            rbkey = 'rb:' + u
            store[rbkey] = (rbt, '$r$')
        ek = None
        if extra:
            ek = 'x:' + u
            store[ek] = (''.join(extra), '$m$')
        fns += unit_fn(u, ek, live, rbkey)
    rows = [f"('{k}', {arr(statements(v), tag)})" for k, (v, tag) in store.items()]
    sql = ("CREATE TEMP TABLE t_sql (k text PRIMARY KEY, v text[]) ON COMMIT DROP;\n"
           "INSERT INTO pg_temp.t_sql (k, v) VALUES\n" + ',\n'.join(rows) + ";\n")
    fx = ("INSERT INTO pg_temp.t_probe (k, v) VALUES ('t_fx0', extract(epoch FROM clock_timestamp()));\n" + fixtures()
          + "INSERT INTO pg_temp.t_probe (k, v) VALUES ('t_fx1', extract(epoch FROM clock_timestamp()));\n")
    return head(call) + HELPERS + sql + fx + checks_fn() + fns + main_block(call, units)


HFILES = {c: f'{REL}/{CALLS[c][2]}' for c in CALLS}


def all_files():
    out = {MIG: MIGRATION, APPLY_P: APPLY, RB_P: ROLLBACK, PC_P: POSTCHECK}
    for c in CALLS:
        out[HFILES[c]] = call_text(c)
    return out


# ================================================================================================ static rules
FN_RE = re.compile(r'CREATE OR REPLACE FUNCTION (public\.\w+)\(')


def migration_problems(mig):
    bad = []
    if not (RANGE[0] <= V <= RANGE[1]):
        bad.append(f'migration: version {V} outside the reserved range {RANGE}')
    body = re.sub(r'--[^\n]*', '', mig)
    for w in NEVER:
        if w in body:
            bad.append(f'migration: names {w} (pinned elsewhere: wrap, never edit)')
    for m in re.finditer(r'CREATE OR REPLACE FUNCTION (public\.(\w+))\((.*?)\$fn\$;\n((?:(?:REVOKE|GRANT) [^\n]*\n)*)', mig, re.S):
        full, short, rest, grants = m.group(1), m.group(2), m.group(3), m.group(4)
        sig = SIGS.get(short)
        if sig is None:
            bad.append(f'migration: function {full} is not in the declared list')
            continue
        args = sig[sig.index('(') + 1:-1].replace(',', ', ')
        want = [f'REVOKE ALL ON FUNCTION {full}({args}) FROM PUBLIC, anon, authenticated, service_role;']
        if Q.EXEC[short]:
            want.append(f'GRANT EXECUTE ON FUNCTION {full}({args}) TO authenticated;')
        if grants.strip().split('\n') != want:
            bad.append(f'migration: {short}: REVOKE / GRANT lines are not exactly {want}')
        definer = 'SECURITY DEFINER' in rest.split('$fn$')[0]
        if definer != Q.SECDEF[short]:
            bad.append(f'migration: {short}: SECURITY DEFINER is {definer}, declared {Q.SECDEF[short]}')
        if "SET search_path = ''" not in rest.split('$fn$')[0]:
            bad.append(f'migration: {short}: no empty search_path')
        if definer and 'auth.uid()' not in rest:
            bad.append(f'migration: {short}: SECURITY DEFINER without a caller check (auth.uid())')
    created = FN_RE.findall(mig)
    if sorted(created) != sorted(s.split('(')[0] for s in SIGS.values()) or len(set(created)) != len(created):
        bad.append(f'migration: creates {created}, declared {list(SIGS)}')
    grants = [l for l in mig.split('\n') if l.startswith('GRANT ')]
    for l in grants:
        if 'TRUNCATE' in l or ' ALL ' in l or ' anon' in l or 'PUBLIC' in l:
            bad.append(f'migration: grant too wide: {l}')
        if ' ON TABLE ' in l and not re.fullmatch(r'GRANT SELECT ON TABLE public\.organization_group(s|_members) TO authenticated;', l):
            bad.append(f'migration: table grant other than SELECT to authenticated: {l}')
    for t in Q.TABLES:
        if f'CREATE TABLE {t} (' in mig:
            if f'ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;' not in mig:
                bad.append(f'migration: {t} without RLS')
            if f'REVOKE ALL ON TABLE {t} FROM PUBLIC, anon, authenticated, service_role;' not in mig:
                bad.append(f'migration: {t}: no REVOKE ALL from PUBLIC, anon, authenticated, service_role')
        else:
            bad.append(f'migration: {t} not created')
    if 'DISABLE ROW LEVEL SECURITY' in body or 'FORCE ROW LEVEL SECURITY' in body:
        bad.append('migration: RLS disabled or forced')
    for w in ('INSERT INTO', 'UPDATE public.', 'DELETE FROM', 'DROP ', 'TRUNCATE ', 'ALTER POLICY', 'CREATE TRIGGER'):
        outside = re.sub(r'\$fn\$.*?\$fn\$', '', body, flags=re.S)
        if w in outside:
            bad.append(f'migration: {w.strip()} outside a function body (P1 writes no rows and changes no existing object)')
    if "SET LOCAL lock_timeout = '3s';" not in mig:
        bad.append('migration: no lock_timeout')
    try:
        if not (mig.index('$pre4293p1$;') < mig.index('CREATE TABLE') < mig.index('CREATE OR REPLACE FUNCTION') < mig.index('DO $post4293p1$')):
            bad.append('migration: order is not pre-check, tables, functions, post-check')
    except ValueError:
        bad.append('migration: a section is missing')
    if f"    ('{Q30_TERM}', {ledger(Q30)})" not in mig.split('$pre4293p1$;')[0]:
        bad.append(f'migration: the pre-check does not require {Q30} (q30) in the ledger')
    if lit('08ea53083ce7d6f57a3a735617fcb4ef') in mig or mig.count(lit(Q30_RM_PIN)) < 2:
        bad.append('migration: broker_report_submissions_rows_multi not pinned at the q30 body c1dc3b9c in the pre- and post-check')
    if not re.search(r"'organization_members unique \(organization_id, user_id\)'", mig):
        bad.append('migration: the pre-check does not assert the foreign key target')
    if 'ON DELETE CASCADE ON UPDATE CASCADE' not in mig:
        bad.append('migration: the member foreign key does not cascade (member removal would fail)')
    clause = Q.F['_org_group_clause'][1]
    if fn_only(clause) not in mig:
        bad.append('migration: the group clause is not sqltext.py\'s')
    if mig.count(Q.MEMBERS_POLICY) != 1 or mig.index(Q.MEMBERS_POLICY) < mig.index('CREATE OR REPLACE FUNCTION public.my_reviewed_organization_groups('):
        bad.append('migration: the membership policy is not sqltext.py\'s, once, after the function it calls')
    for k, v in PINNED.items():
        if mig.count(lit(v)) < 2:
            bad.append(f'migration: {k} not pinned in both the pre-check and the post-check')
    return bad


def rollback_problems(rb):
    bad = []
    for n, s in SIGS.items():
        if drop_sig(s) not in rb:
            bad.append(f'rollback: does not drop {n}')
        if lit(PINS[n]) not in rb.split('DROP FUNCTION')[0]:
            bad.append(f'rollback: the pre-check does not require {n} at this migration\'s body')
    for t in Q.TABLES:
        if f'DROP TABLE {t};' not in rb:
            bad.append(f'rollback: does not drop {t}')
    for p in ('organization_group_members_select ON public.organization_group_members', 'organization_groups_select ON public.organization_groups'):
        if not 0 <= rb.find(f'DROP POLICY {p};') < rb.find('DROP FUNCTION'):
            bad.append(f'rollback: policy {p.split()[0]} is not dropped before the functions (it depends on one, or on a table)')
    if f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';" not in rb:
        bad.append('rollback: no ledger delete')
    if 'CASCADE' in re.sub(r'--[^\n]*', '', rb):
        bad.append('rollback: CASCADE (a later object depending on these must stop the rollback)')
    return bad


TABLE_RE = r'(public\.[a-z_0-9]+|supabase_migrations\.[a-z_]+|auth\.[a-z_]+)'
ALLOWED_WRITES = {'auth.users', 'public.users', 'public.organizations', 'public.organization_members',
                  'public.organization_groups', 'public.organization_group_members', 'supabase_migrations.schema_migrations'}
FORBIDDEN = [r'\bTRUNCATE\s+(TABLE\s+)?[a-z]', r'\bCOPY\b', r'\bdblink', r'\bhttp_(get|post|request)\b', r'\bnet\.', r'\bpg_sleep', r'\blo_import\b']


def own(text):
    """the call's own text: the stored statement arrays removed"""
    return re.sub(r'(\$m\$|\$r\$).*?\1', "''", text, flags=re.S)


def harness_one(text, call):
    bad = []
    o = own(text)
    for p in FORBIDDEN:
        if re.search(p, o, re.I):
            bad.append(f'{call}: forbidden: {p}')
    if re.search(r'\bCOMMIT\b', re.sub(r'ON COMMIT DROP', '', re.sub(r'--[^\n]*', '', o))):
        bad.append(f'{call}: COMMIT')
    end = f"  RAISE EXCEPTION '{MARK} %', fin;\nEND\n$g4293{call}$;"
    if not o.rstrip().endswith(end):
        bad.append(f'{call}: the main block does not end in the unconditional answer RAISE')
    if len(re.findall(r'^DO \$g4293', o, re.M)) != 1:
        bad.append(f'{call}: not exactly one main block')
    first = '\n'.join(o.split('\n')[:12])
    for s in (f"SET LOCAL statement_timeout = '{TIMEOUT}';", "SET LOCAL lock_timeout = '3s';", "SET LOCAL idle_in_transaction_session_timeout = '60s';"):
        if s not in first:
            bad.append(f'{call}: {s} not set first')
    for m in re.finditer(r'\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+' + TABLE_RE, o):
        if m.group(1) not in ALLOWED_WRITES:
            bad.append(f'{call}: writes {m.group(1)}, outside the footprint')
    if re.search(r'\b(CREATE|ALTER|DROP)\s+(OR\s+REPLACE\s+)?(FUNCTION|TABLE|POLICY|INDEX)\s+public\.', o, re.I):
        bad.append(f'{call}: DDL on a public object in the call text (only the stored statements may)')
    if re.search(r"set_config\(\s*'session_replication_role'", o, re.I):
        bad.append(f'{call}: session_replication_role set by set_config()')
    for fm in re.finditer(r'CREATE FUNCTION pg_temp\.(\w+)\((.*?)\$h\$(.*?)\$h\$;', o, re.S):
        if 'session_replication_role' in fm.group(3):
            bad.append(f'{call}: pg_temp.{fm.group(1)} sets session_replication_role inside a function')
        if 'LANGUAGE sql' in fm.group(2) and re.search(r'organization_group|can_review_submission_of|_org_group_', fm.group(3)):
            bad.append(f'{call}: LANGUAGE sql helper pg_temp.{fm.group(1)} names an object the migration adds later in the call')
    if text.count(f"('mig', {arr(statements(MIGRATION), '$m$')})") != 1 or text.count(f"('rb', {arr(statements(ROLLBACK), '$r$')})") != 1:
        bad.append(f'{call}: the stored migration or rollback is not the committed one')
    fx = o[o.index('DO $fx$'):o.index('$fx$;')] if 'DO $fx$' in o else ''
    if f'NOT {ledger(V)}' not in fx or ledger(PREV) not in fx:
        bad.append(f'{call}: the fixture does not refuse unless {PREV} is applied and {V} is not')
    if f"precondition {Q30} (BACKLOG-4276 q30) in the ledger" not in fx or ledger(Q30) not in fx:
        bad.append(f'{call}: the fixture does not refuse unless {Q30} (q30) is in the ledger')
    for u in re.findall(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}', o):
        if u != '00000000-0000-0000-0000-000000000000':
            bad.append(f'{call}: a UUID literal other than the all-zero one: {u}')
    if re.search(r'@(?!example\.test)[a-z0-9.-]+\.[a-z]{2,}', o, re.I):
        bad.append(f'{call}: an email address outside example.test')
    return bad


def static_problems(files):
    bad = migration_problems(files[MIG]) + rollback_problems(files[RB_P])
    bad += postcheck_problems(files[PC_P], files[MIG], V, 'post4293p1') + shape_problems(files[MIG])
    if files[APPLY_P] != APPLY:
        bad.append('apply: not the migration text plus its ledger row')
    for c in CALLS:
        bad += harness_one(files[HFILES[c]], c)
    names = check_names()
    muts = mutations()
    placed = [u for c in CALLS.values() for u in c[0]]
    if sorted(placed) != sorted(muts) or len(set(placed)) != len(placed):
        bad.append('harness: every mutation must be placed in exactly one call')
    for u, (extra, rbt, red, _, _) in muts.items():
        if not extra and rbt == ROLLBACK:
            bad.append(f'{u}: the mutation changes nothing')
        for c in red:
            if c not in names:
                bad.append(f'{u}: names a check that does not exist: {c}')
    if len(set(names)) != len(names):
        bad.append('duplicate check names')
    return bad


# ================================================================================================ judge
def unwrap(text):
    try:
        w = json.loads(text)
        if isinstance(w, dict) and isinstance(w.get('message'), str):
            return w['message']
    except ValueError:
        pass
    return text


def extract(text, mark=None):
    """{call: answer}, errors. A line kt-sql saved ({"message": "... <mark> {...}"}) is read through its JSON only: in the raw
    line the answer's quotes are escaped, so reading it as text as well would report an unreadable answer that is not one."""
    mark = mark or MARK
    out, errs, seen = {}, [], set()
    plain, parts = [], []
    for l in text.split('\n'):
        u = unwrap(l) if l.strip().startswith('{') else l
        (parts if u is not l else plain).append(u)
    for t in ['\n'.join(plain)] + parts:
        i = t.find(mark + ' {')
        while i >= 0:
            try:
                a, _ = json.JSONDecoder().raw_decode(t[i + len(mark) + 1:])
                key = json.dumps(a, sort_keys=True)
                if isinstance(a, dict) and key not in seen:
                    seen.add(key)
                    out[(a.get('meta') or {}).get('call', '?')] = a
            except ValueError as e:
                errs.append(f'unreadable answer: {e}')
            i = t.find(mark + ' {', i + 1)
    return out, errs


def real_answer(name, md5s):
    """a file kt-sql saved on the test database (answers/, committed as saved), its recorded md5s replaced by today's so the
    case keeps testing the reading and not the version"""
    t = open(os.path.join(HERE, 'answers', name), encoding='utf-8').read()
    for was, now in md5s:
        assert was in t, (name, was)
        t = t.replace(was, now)
    return t


def judge(text, want=None, green_ok=False):
    names = check_names()
    muts = mutations()
    got, probs = extract(text)
    lines = []
    calls = [want] if want else list(CALLS)
    for c in calls:
        a = got.get(c)
        if a is None:
            probs.append(f'{c}: no answer')
            continue
        meta = a.get('meta') or {}
        if meta.get('migration_md5') != MIG_MD5:
            probs.append(f'{c}: answered for migration md5 {meta.get("migration_md5")}, not {MIG_MD5}')
        if meta.get('can_review_md5') != PINNED['public.can_review_submission(uuid)']:
            probs.append(f'{c}: can_review_submission is not at the pinned body')
        if a.get('main_err'):
            probs.append(f'{c}: main block error: {a["main_err"]}')
        units = a.get('units') or {}
        for u in ['clean'] + CALLS[c][0]:
            r = units.get(u)
            if not isinstance(r, dict):
                probs.append(f'{c}/{u}: {r if r is not None else "missing"}')
                continue
            for k in ('T_applied', 'T_live'):
                if r.get(k) != 'PASS':
                    probs.append(f'{c}/{u}: {k} {r.get(k)}')
            if u == 'clean':
                red = [k for k in names if r.get(k) != 'PASS']
                if red:
                    probs.append(f'{c}/clean: {len(red)} checks not PASS: ' + ', '.join(f'{k}={r.get(k)}' for k in red[:12]))
                lines.append(f'{c}/clean: {len(names) - len(red)}/{len(names)} PASS')
            else:
                need = muts[u][2]
                green = [k for k in need if r.get(k) == 'PASS']
                missing = [k for k in need if k not in r]
                if missing:
                    probs.append(f'{c}/{u}: named checks missing: {missing}')
                if green and not green_ok:
                    probs.append(f'{c}/{u}: the mutation stays green on {green}')
                lines.append(f'{c}/{u}: red on {[k for k in need if k in r and r[k] != "PASS"]}')
    return probs, lines


# ================================================================================================ selftest
def planted():
    names = check_names()
    muts = mutations()
    out = {}
    for c, (us, _, _) in CALLS.items():
        units = {'clean': {'T_applied': 'PASS', 'T_live': 'PASS', **{k: 'PASS' for k in names}}}
        for u in us:
            units[u] = {'T_applied': 'PASS', 'T_live': 'PASS', **{k: ('FAIL: x' if k in muts[u][2] else 'PASS') for k in names}}
        out[c] = {'meta': {'call': c, 'migration_md5': MIG_MD5, 'can_review_md5': PINNED['public.can_review_submission(uuid)'], 'total_s': 5},
                  'main_err': None, 'units': units}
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


def static_plants():
    base = all_files()
    sub = lambda k, old, new: {**base, k: edit(base[k], old, new, 'plant')}
    h = HFILES['c1']
    tail = f"  RAISE EXCEPTION '{MARK} %', fin;"
    crs = 'GRANT EXECUTE ON FUNCTION public.can_review_submission_of(uuid, uuid) TO authenticated;\n'
    return [
        ('a REVOKE missing', 'REVOKE / GRANT lines', sub(MIG, 'REVOKE ALL ON FUNCTION public.can_review_submission_of(uuid, uuid) FROM PUBLIC, anon, authenticated, service_role;\n', '')),
        ('the predicate granted to anon', 'grant too wide', sub(MIG, crs, crs + 'GRANT EXECUTE ON FUNCTION public.can_review_submission_of(uuid, uuid) TO anon;\n')),
        ('a TRUNCATE grant', 'grant too wide', sub(MIG, 'GRANT SELECT ON TABLE public.organization_groups TO authenticated;\n',
                                                   'GRANT SELECT, TRUNCATE ON TABLE public.organization_groups TO authenticated;\n')),
        ('an INSERT grant', 'table grant other than SELECT', sub(MIG, 'GRANT SELECT ON TABLE public.organization_groups TO authenticated;\n',
                                                                 'GRANT SELECT, INSERT ON TABLE public.organization_groups TO authenticated;\n')),
        ('RLS not enabled', 'without RLS', sub(MIG, 'ALTER TABLE public.organization_groups ENABLE ROW LEVEL SECURITY;\n', '')),
        ('a definer without a caller check', 'without a caller check', sub(MIG, '  v_uid  uuid := auth.uid();\n  v_arch timestamptz;\n',
                                                                          '  v_uid  uuid := NULL;\n  v_arch timestamptz;\n')),
        ('a pinned body redefined', 'pinned elsewhere', sub(MIG, 'SET LOCAL lock_timeout', 'CREATE OR REPLACE FUNCTION public.can_review_submission(p uuid) RETURNS boolean LANGUAGE sql AS $x$ SELECT true $x$;\nSET LOCAL lock_timeout')),
        ('_mcp_todo_call named', 'pinned elsewhere', sub(MIG, 'SET LOCAL lock_timeout', 'SELECT public._mcp_todo_call();\nSET LOCAL lock_timeout')),
        ('a row write outside a function', 'outside a function body', sub(MIG, 'SET LOCAL lock_timeout', 'DELETE FROM public.organization_members WHERE false;\nSET LOCAL lock_timeout')),
        ('the member foreign key not cascading', 'does not cascade', sub(MIG, 'ON DELETE CASCADE ON UPDATE CASCADE', 'ON UPDATE CASCADE')),
        ('the definer predicate made invoker in the text', 'SECURITY DEFINER is False', sub(MIG, 'RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER', 'RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER')),
        ('rollback keeps a function', 'does not drop can_review_submission_of', sub(RB_P, 'DROP FUNCTION public.can_review_submission_of(uuid, uuid);\n', '')),
        ('the membership policy open to every member', 'membership policy', sub(MIG, 'OR group_id IN (SELECT public.my_reviewed_organization_groups())', 'OR true')),
        ('rollback keeps the membership policy', 'not dropped before', sub(RB_P, 'DROP POLICY organization_group_members_select ON public.organization_group_members;\n', '')),
        ('rollback with CASCADE', 'CASCADE', sub(RB_P, 'DROP TABLE public.organization_groups;', 'DROP TABLE public.organization_groups CASCADE;')),
        ('postcheck: anon expected on the predicate', 'grants of public.can_review_submission_of(uuid,uuid) are not', {**base, PC_P: POSTCHECK.replace(
            exact_acl('f', SIGS['can_review_submission_of'], ['authenticated:EXECUTE']), exact_acl('f', SIGS['can_review_submission_of'], ['anon:EXECUTE', 'authenticated:EXECUTE']))}),
        ('postcheck: TRUNCATE expected on a table', 'grants of public.organization_groups are not', {**base, PC_P: POSTCHECK.replace(
            exact_acl('r', Q.TABLES[0], ['authenticated:SELECT']), exact_acl('r', Q.TABLES[0], ['authenticated:SELECT', 'authenticated:TRUNCATE']))}),
        ("postcheck: one of the migration's checks altered", "lacks the migration's own check 'can_review_submission_of execute anon'", sub(PC_P,
            f"has_function_privilege('anon', {proc(SIGS['can_review_submission_of'])}, 'EXECUTE') = false", f"has_function_privilege('anon', {proc(SIGS['can_review_submission_of'])}, 'EXECUTE') = true")),
        ('postcheck: the ledger row not asserted', 'ledger row', sub(PC_P, f",\n    ('ledger {V} present', {ledger(V)})", '')),
        ('postcheck: a write', 'not read-only', sub(PC_P, 'SELECT bool_and(', 'SELECT 1 INTO x; SELECT bool_and(')),
        ('an index renamed in the migration', 'names do not match', sub(MIG, 'CREATE INDEX organization_groups_org_live_idx', 'CREATE INDEX organization_groups_org_live_ix')),
        ('harness: a COMMIT', ': COMMIT', sub(h, tail, '  COMMIT;\n' + tail)),
        ('harness: pg_sleep', 'pg_sleep', sub(h, tail, '  PERFORM pg_sleep(1);\n' + tail)),
        ('harness: the answer RAISE made a NOTICE', 'unconditional answer RAISE', sub(h, tail, tail.replace('RAISE EXCEPTION', 'RAISE NOTICE'))),
        ('harness: a write outside the footprint', 'outside the footprint', sub(h, tail, '  INSERT INTO public.org_deals (organization_id) VALUES (NULL);\n' + tail)),
        ('harness: DDL in the call text', 'DDL on a public object', sub(h, tail, "  CREATE OR REPLACE FUNCTION public.x() RETURNS int LANGUAGE sql AS 'SELECT 1';\n" + tail)),
        ('harness: a real-looking UUID', 'UUID literal', sub(h, tail, "  PERFORM '12345678-1234-1234-1234-123456789abc'::uuid;\n" + tail)),
        ('harness: an email outside example.test', 'email address', sub(h, tail, "  PERFORM 'someone@keepr.example.com';\n" + tail)),
        ('the q30 ledger term dropped', 'does not require 20261229100000', sub(MIG, f"    ('{Q30_TERM}', {ledger(Q30)}),\n", '')),
        ('the pre-q30 rows_multi pin back', 'not pinned at the q30 body', {**base, MIG: base[MIG].replace(lit(Q30_RM_PIN), lit('08ea53083ce7d6f57a3a735617fcb4ef'))}),
        ('harness: the q30 precondition dropped', 'unless 20261229100000 (q30)', sub(h, f"    {ledger(Q30)}, NULL);\n", "    true, NULL);\n")),
        ('harness: the fixture precondition inverted', 'fixture does not refuse', sub(h, f'    AND NOT {ledger(V)}\n', f'    AND {ledger(V)}\n')),
        ('harness: statement_timeout 120s', 'statement_timeout', sub(h, f"SET LOCAL statement_timeout = '{TIMEOUT}';", "SET LOCAL statement_timeout = '120s';")),
        ('harness: a sql helper naming a new object', 'LANGUAGE sql helper', sub(h, 'CREATE FUNCTION pg_temp.s(k text) RETURNS text LANGUAGE sql STABLE AS $h$ SELECT v::text FROM pg_temp.t_fx WHERE t_fx.k = s.k $h$;\n',
                                                                                   'CREATE FUNCTION pg_temp.s(k text) RETURNS text LANGUAGE sql STABLE AS $h$ SELECT v::text FROM pg_temp.t_fx WHERE t_fx.k = s.k $h$;\n'
                                                                                   'CREATE FUNCTION pg_temp.ng() RETURNS bigint LANGUAGE sql AS $h$ SELECT count(*) FROM public.organization_groups $h$;\n')),
    ]


def selftest(green_ok=False):
    names = check_names()
    muts = mutations()
    good = planted()
    first = CALLS['c1'][0][0]
    J = lambda text, want=None: judge(text, want, green_ok)[0]
    cases = [
        ('four good answers', good, None, False),
        ('only s0, judged as s0', {'s0': good['s0']}, 's0', False),
        ('s0 alone judged as all calls', {'s0': good['s0']}, None, True),
        ('another migration md5', mutate(good, ['c2', 'meta', 'migration_md5'], '0' * 32), None, True),
        ('can_review_submission not at its pin', mutate(good, ['c1', 'meta', 'can_review_md5'], '0' * 32), None, True),
        ('a clean truth-table cell red', mutate(good, ['c1', 'units', 'clean', 'TT_OG_BA_SA'], 'FAIL: false'), None, True),
        ('a clean zero-group check red', mutate(good, ['s0', 'units', 'clean', 'Z_OE_BE'], 'FAIL: x'), 's0', True),
        ('a clean check missing', mutate(good, ['c2', 'units', 'clean', 'RB_functions_gone'], KeyError), None, True),
        ('a mutation that stays green', mutate(good, ['c1', 'units', first, muts[first][2][0]], 'PASS'), None, True),
        ('a mutation not live', mutate(good, ['c1', 'units', first, 'T_live'], 'FAIL: x'), None, True),
        ('a mutation that did not apply', mutate(good, ['c2', 'units', 'M_grant_anon', 'T_applied'], 'FAIL: ERR'), None, True),
        ('a unit errored', mutate(good, ['c1', 'units', 'M_gate_dropped'], 'ERROR 42601 x'), None, True),
        ('a unit skipped for time', mutate(good, ['c2', 'units', 'M_rls_off'], 'SKIPPED: the call has run 38.4 s'), None, True),
        ('a main-block error', mutate(good, ['c1', 'main_err'], 'ERROR 42501 x'), None, True),
        ('a missing call', mutate(good, ['c2'], KeyError), None, True),
        ('no answer', None, None, True),
    ]
    wrong = 0
    for what, answers, want, expect_bad in cases:
        got = bool(J('kt-sql: HTTP 200' if answers is None else wrap(answers), want))
        ok = got == expect_bad
        wrong += 0 if ok else 1
        print(('ok  ' if ok else 'BAD ') + what + (' (problems found)' if got else ' (clean)'))
    # the real s0 answer of 2026-12-24 (pm_comments 399f8314), exactly as kt-sql saved it
    real = real_answer('p1-s0-2026-12-24.raw', [('8346b93290d0f8e0a7e05dd117980f0b', MIG_MD5)])
    for what, text, expect_bad in (('the real saved s0 file, read raw', real, False),
                                   ('the real saved s0 file with one clean cell red', edit(real, '\\"TT_OG_BA_SB\\": \\"PASS\\"', '\\"TT_OG_BA_SB\\": \\"FAIL: x\\"', 'real'), True)):
        probs = J(text, 's0')
        ok = bool(probs) == expect_bad and not any('unreadable' in x for x in probs)
        wrong += 0 if ok else 1
        print(('ok  ' if ok else 'BAD ') + what + (f': {probs[0][:110]}' if probs else ' (clean)'))
    call_of = {u: c for c, (us, _, _) in CALLS.items() for u in us}
    one = [(u, k) for u, m in muts.items() for k in m[2]]
    missed = [f'{u}: only {k} stays green' for u, k in one if not J(wrap(mutate(good, [call_of[u], 'units', u, k], 'PASS')))]
    wrong += len(missed)
    print(f'ok  each named check alone staying green is caught ({len(one)} plants)' if not missed else 'BAD ' + '; '.join(missed))
    import difflib
    orig = {SIGS[n].split('(')[0]: fn_only(st) + '\n' for n, (_, st) in Q.F.items()}
    stmts = set(orig.values())
    seen = set()
    for u, (extra, rbt, red, why, live) in muts.items():
        text = ''.join(extra)
        m = FN_RE.match(text)
        if m:   # a replaced function: the changed lines against the committed statement of the same function
            was = orig[m.group(1)]
            diff = [l[1:] for l in difflib.ndiff(was.split('\n'), text.split('\n')) if l[:1] in '+-' and l[1:].strip()]
            if text in stmts or text in seen:
                wrong += 1
                print(f'BAD {u}: the mutated statement is not distinct')
            seen.add(text)
        elif text:  # a statement on top of the migration
            diff = [l for l in text.split('\n') if l.strip() and l not in MIGRATION.split('\n')]
        else:       # the rollback under test
            diff = [l[1:] for l in difflib.ndiff(ROLLBACK.split('\n'), rbt.split('\n')) if l[:1] in '+-' and l[1:].strip()]
        if not diff or not red:
            wrong += 1
            print(f'BAD {u}: the mutation did not apply')
            continue
        print(f'MUTATION APPLIED {u}: {diff[0].strip()[:110]}  ({len(diff)} line(s) changed; statement md5 {md5(text or rbt)[:8]})  -> red {", ".join(red)} ({why})')
    for what, rule, plant in static_plants():
        got = [p for p in static_problems(plant) if rule in p]
        ok = bool(got)
        wrong += 0 if ok else 1
        print(('STATIC RED ' if ok else 'BAD static rule did not fire: ') + what + (f': {got[0][:100]}' if got else f' (wanted: {rule})'))
    print(f'checks per unit: {len(names)} (truth table {len(TT)}, zero-group {len(ZERO)}); mutation units: {len(muts)}; calls: {", ".join(CALLS)}')
    print('selftest: ' + ('OK' if not wrong else f'{wrong} misjudged'))
    return 1 if wrong else 0


def footprint():
    text = '\n'.join(call_text(c) for c in CALLS)
    o = own(text)
    ins = sorted({m.group(1) for m in re.finditer(r'\bINSERT\s+INTO\s+' + TABLE_RE, o)})
    return '\n'.join([
        f'calls: {len(CALLS)} (' + ', '.join(f'{c} {CALLS[c][2]} ~{CALLS[c][1]} s' for c in CALLS) + '); each ends in RAISE (rolled back)',
        'harness writes directly (INSERT): ' + ', '.join(ins) + '; no UPDATE, no DELETE',
        'fixture: auth.users, public.users, public.organizations, public.organization_members written with triggers off (SET LOCAL session_replication_role in the fixture DO block)',
        'per unit, undone with the unit: the migration (CREATE TABLE x2 with foreign keys to public.organizations and public.organization_members:'
        ' SHARE ROW EXCLUSIVE on both until the unit ends; policies; functions), group rows through the product functions, the rollback under test'
        ' (DROP TABLE removes the foreign keys: ACCESS EXCLUSIVE on both from that step to the end of the unit)',
        'product functions called: create/rename/archive_organization_group, set_organization_group_members, can_review_submission_of,'
        ' can_review_submission (as authenticated with fixture claims)',
        'the rollback under test: DELETE supabase_migrations.schema_migrations (0 rows: the harness applies the migration without its ledger row)',
    ])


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
        bad += static_problems(files)
        print('\n'.join(bad) if bad else f'all generated files match; static rules OK ({len(files)} files)')
        return 1 if bad else 0
    if cmd == 'bodies':
        for n in PINS:
            print(f'{n:34s} {PINS[n]}')
        for p, t in all_files().items():
            print(f'{md5(t)}  {p}')
        return 0
    if cmd == 'footprint':
        print(footprint())
        return 0
    if cmd == 'judge' and len(argv) in (3, 4):
        want = argv[3] if len(argv) == 4 else None
        probs, lines = judge(open(argv[2], encoding='utf-8').read(), want)
        print('\n'.join(lines))
        print('\n'.join(probs) if probs else ('s0: structure OK' if want == 's0' else 'P1 controls: OK'))
        return 1 if probs else 0
    if cmd == 'selftest':
        return selftest(green_ok='--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
