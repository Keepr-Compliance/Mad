#!/usr/bin/env python3
"""BACKLOG-4293 P2: migration 20261230110000 "wire the readers" (the group predicate in the submission readers), its
apply and rollback files, and its rolled-back hosted-test calls (WRITTEN, NOT SENT). Stacks on P1 (gen.py, 20261230100000),
whose files this generator imports and never writes.

Writes (python3 -I gen_p2.py):
  supabase/migrations/20261230110000_backlog_4293_wire_readers.sql   the migration
  supabase/tests/backlog-4293/apply-20261230110000.sql               the migration text unchanged, then its ledger row
  supabase/tests/backlog-4293/rollback-20261230110000.sql            the five functions and three policies as before P2
  supabase/tests/backlog-4293/harness-4293p2-s0-structure.sql        staged rolled-back calls: s0 first, then c1 to c4
  supabase/tests/backlog-4293/harness-4293p2-controls-{1,2,3,4}.sql  (the mutation controls) and k (the cost check)
  supabase/tests/backlog-4293/harness-4293p2-cost.sql

  python3 -I gen_p2.py                 write the files
  python3 -I gen_p2.py check           regenerate in memory; fail if any written file differs or a static rule is red
  python3 -I gen_p2.py bodies          every function body md5 (before / after) and the file md5s
  python3 -I gen_p2.py footprint       what the harness calls write, for the send note
  python3 -I gen_p2.py judge <answers> [call]   verdict on the saved answers (all calls, or one)
  python3 -I gen_p2.py selftest [--control-green-ok]

What the migration changes (nothing else): the reviewer check of eight readers becomes
can_review_submission_of(organization_id, submitter) (P1) instead of the organization-wide can_review_submission:
  policies  transaction_submissions_select_public (USING), transaction_submissions_update_public (the reviewer arm of
            USING and of WITH CHECK: the predicate is ANDed in, the broker / admin role list stays),
            submission_attempts_select (USING; the report-access arm stays a separate OR, outside the predicate)
  functions guard_status_history_append_only (trigger, SECURITY INVOKER), set_submission_checklist_reviewer_check,
            add_submission_checklist_at_review, remove_submission_checklist_at_review,
            restore_submission_checklist_at_review (SECURITY DEFINER; their row read now also selects submitted_by)
Every function is rebuilt from the text of the migration that last defined it, by exact edits that must match once.

Nothing here has run against a database. The truth tables below come from a model of the predicate that is checked
against P1's specification (gen.TRUTH) at generation time; they are not evidence until the calls are sent and judged.
"""
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gen as G1  # noqa: E402   P1: its migration, fixture, helpers and setup are reused, never rewritten
from harness_t1 import statements, arr  # noqa: E402

md5, lit, rd, edit = G1.md5, G1.lit, G1.rd, G1.edit
REPO, REL = G1.REPO, G1.REL
V = '20261230110000'
NAME = 'backlog_4293_wire_readers'
P1V = G1.V                       # 20261230100000, must be applied first
RANGE = G1.RANGE
MIG = f'supabase/migrations/{V}_{NAME}.sql'
APPLY_P = f'{REL}/apply-{V}.sql'
RB_P = f'{REL}/rollback-{V}.sql'
MD = 'supabase/migrations/'
PRED = 'public.can_review_submission_of'

# ================================================================================================ the readers, as they are
# name -> (file, line of 'CREATE OR REPLACE FUNCTION', signature, SECURITY DEFINER, EXECUTE for authenticated)
SRC = {
    'guard_status_history_append_only': ('20260929130000_backlog_3608_status_history_client_appends.sql', 33,
                                         'public.guard_status_history_append_only()', False, False),
    'set_submission_checklist_reviewer_check': ('20260929120000_backlog_3607_checklist_add_remove.sql', 144,
                                                'public.set_submission_checklist_reviewer_check(uuid,boolean)', True, True),
    'add_submission_checklist_at_review': ('20261001054306_backlog_3618_agent_checklist_templates.sql', 331,
                                           'public.add_submission_checklist_at_review(uuid,uuid)', True, True),
    'remove_submission_checklist_at_review': ('20261031230000_backlog_3968_checklist_text_links.sql', 294,
                                              'public.remove_submission_checklist_at_review(uuid)', True, True),
    'restore_submission_checklist_at_review': ('20260929120000_backlog_3607_checklist_add_remove.sql', 818,
                                               'public.restore_submission_checklist_at_review(uuid,uuid)', True, True),
}
# the bodies' md5 as read from those files (add = the 3618 e15 fingerprint 84a87a9d); a drift in a source stops the generator
OLD_PINS_WANT = {'guard_status_history_append_only': '7bdcafeaacb65f164c85056501724071',
                 'set_submission_checklist_reviewer_check': 'e6afaf6a05ff52b992302e3982f4435d',
                 'add_submission_checklist_at_review': '84a87a9d9becc6ec8b2091c1c48f66bc',
                 'remove_submission_checklist_at_review': 'bdf18e8767a3e15d4758a62c8a227256',
                 'restore_submission_checklist_at_review': 'b15a1a0bd3096fce9f976ca590f3f5cd'}


def src_fn(name):
    f, line, _, _, _ = SRC[name]
    lines = rd(MD + f).split('\n')
    if not lines[line - 1].startswith(f'CREATE OR REPLACE FUNCTION public.{name}('):
        raise SystemExit(f'{name}: {f}:{line} is not its CREATE line: STOP')
    t = '\n'.join(lines[line - 1:])
    a = t.index('AS $$\n')
    b = t.index('\n$$;\n', a) + 1
    return t[:a], t[a + 5:b]        # header (through the line before AS $$), prosrc


OLD = {n: src_fn(n) for n in SRC}
OLD_PINS = {n: md5(b) for n, (_, b) in OLD.items()}
if OLD_PINS != OLD_PINS_WANT:
    raise SystemExit(f'a source body moved: {OLD_PINS}: STOP')
for _n, (_h, _b) in OLD.items():
    assert "SET search_path = ''" in _h and ('SECURITY DEFINER' in _h) == SRC[_n][3], _n
    assert _b.count('public.can_review_submission(') == 1 and 'can_review_submission_of' not in _b, _n
    assert '$fn$' not in _b and '$m$' not in _b and '$r$' not in _b, _n

# exact edits per function (each must match once): the row read also selects the submitter; the gate names it
EDITS = {
    'guard_status_history_append_only': [
        ('IF NOT public.can_review_submission(OLD.organization_id) THEN',
         f'IF NOT {PRED}(OLD.organization_id, OLD.submitted_by) THEN')],
    'set_submission_checklist_reviewer_check': [
        ('         ts.organization_id, ts.status\n    INTO v_row', '         ts.organization_id, ts.status, ts.submitted_by\n    INTO v_row'),
        ('NOT public.can_review_submission(v_row.organization_id)', f'NOT {PRED}(v_row.organization_id, v_row.submitted_by)')],
    'add_submission_checklist_at_review': [
        ('  SELECT ts.id, ts.organization_id, ts.status\n    INTO v_sub', '  SELECT ts.id, ts.organization_id, ts.status, ts.submitted_by\n    INTO v_sub'),
        ('NOT public.can_review_submission(v_sub.organization_id)', f'NOT {PRED}(v_sub.organization_id, v_sub.submitted_by)')],
    'remove_submission_checklist_at_review': [
        ('  SELECT ts.id AS rm_sub_id, ts.organization_id, ts.status\n    INTO v_rm',
         '  SELECT ts.id AS rm_sub_id, ts.organization_id, ts.status, ts.submitted_by\n    INTO v_rm'),
        ('NOT public.can_review_submission(v_rm.organization_id)', f'NOT {PRED}(v_rm.organization_id, v_rm.submitted_by)')],
    'restore_submission_checklist_at_review': [   # its row read already selects ts.submitted_by (3607:846)
        ('NOT public.can_review_submission(v_rs.organization_id)', f'NOT {PRED}(v_rs.organization_id, v_rs.submitted_by)')],
}


def apply_edits(body, edits, what):
    for old, new in edits:
        body = edit(body, old, new, what)
    return body


NEW = {n: (h, apply_edits(b, EDITS[n], n)) for n, (h, b) in OLD.items()}
NEW_PINS = {n: md5(b) for n, (_, b) in NEW.items()}
fstmt = lambda h, b: h + 'AS $fn$' + b + '$fn$;\n'
SIGS = {n: SRC[n][2] for n in SRC}
proc = G1.proc


def src_lines(f, first, last_pred):
    lines = rd(MD + f).split('\n')
    out = []
    for i in range(first - 1, len(lines)):
        out.append(lines[i])
        if last_pred(lines[i]):
            return '\n'.join(out) + '\n'
    raise SystemExit(f'{f}:{first}: statement end not found: STOP')


# the SELECT policy: its USING as created at 3477:136-139 (roles re-targeted TO authenticated at 3759:89, kept)
_sel_src = src_lines('20260925073000_backlog_3477_submission_checklist_review.sql', 136, lambda l: l.endswith(';'))
assert _sel_src.startswith('CREATE POLICY transaction_submissions_select_public ON public.transaction_submissions\n  FOR SELECT TO public\n'), _sel_src
SEL_OLD = ('ALTER POLICY transaction_submissions_select_public ON public.transaction_submissions\n'
           + _sel_src.split('  FOR SELECT TO public\n', 1)[1])
SEL_NEW = edit(SEL_OLD, '         OR public.can_review_submission(organization_id));',
               f'         OR {PRED}(organization_id, submitted_by));', 'SEL_NEW')
# the UPDATE policy: the ALTER at 4019:235 (USING and WITH CHECK), the predicate ANDed into both reviewer arms
UPD_OLD = src_lines('20261020220000_backlog_4019_auto_renew.sql', 235, lambda l: l == '  );')
assert UPD_OLD.startswith('ALTER POLICY transaction_submissions_update_public ON public.transaction_submissions\n  USING (\n'), UPD_OLD[:90]
UPD_NEW = edit(UPD_OLD, "        AND (NOT public.org_billing_service_off(organization_id)))\n  )\n  WITH CHECK (",
               f"        AND (NOT public.org_billing_service_off(organization_id))\n        AND {PRED}(organization_id, submitted_by))\n  )\n  WITH CHECK (", 'UPD_NEW using')
UPD_NEW = edit(UPD_NEW, "        AND (NOT public.org_billing_service_off(organization_id)))\n  );",
               f"        AND (NOT public.org_billing_service_off(organization_id))\n        AND {PRED}(organization_id, submitted_by))\n  );", 'UPD_NEW check')
# the attempts policy: the ALTER at 4144:80 (three arms); the submitter of an attempt is its user_id
ATT_OLD = src_lines('20261105110000_backlog_4144_report_rls.sql', 80, lambda l: l == '  );')
assert ATT_OLD.startswith('ALTER POLICY submission_attempts_select ON public.submission_attempts\n'), ATT_OLD[:80]
ATT_NEW = edit(ATT_OLD, '    OR can_review_submission(organization_id)\n', f'    OR {PRED}(organization_id, user_id)\n', 'ATT_NEW')
REPORT_ARM = "    OR (SELECT public.report_my_access('submissions')) IS NOT NULL\n"
assert ATT_NEW.count(REPORT_ARM) == 1
POLS = {'select': (SEL_OLD, SEL_NEW), 'update': (UPD_OLD, UPD_NEW), 'attempts': (ATT_OLD, ATT_NEW)}
POLNAME = {'select': ('transaction_submissions', 'transaction_submissions_select_public'),
           'update': ('transaction_submissions', 'transaction_submissions_update_public'),
           'attempts': ('submission_attempts', 'submission_attempts_select')}
for _k, (_o, _n) in POLS.items():
    assert _n.count('(') == _n.count(')') and _o.count('(') == _o.count(')'), _k

# the policies in force that bear on these readers (SELECT, UPDATE, ALL), as the migrations leave them
POLSET = {'transaction_submissions': 'service_role_full_access_submissions:ALL:{public},transaction_submissions_select_public:SELECT:{authenticated},'
                                     'transaction_submissions_update_public:UPDATE:{public}',
          'submission_attempts': 'submission_attempts_select:SELECT:{authenticated}'}


def polq(k, col='qual'):
    t, n = POLNAME[k]
    return f"(SELECT p.{col} FROM pg_catalog.pg_policies p WHERE p.schemaname = 'public' AND p.tablename = '{t}' AND p.policyname = '{n}')"


def polset(t):
    return (f"(SELECT string_agg(p.policyname::text || ':' || p.cmd::text || ':' || p.roles::text, ',' ORDER BY p.policyname::text COLLATE \"C\") FROM pg_catalog.pg_policies p"
            f" WHERE p.schemaname = 'public' AND p.tablename = '{t}' AND p.cmd IN ('SELECT', 'UPDATE', 'ALL') AND p.permissive = 'PERMISSIVE')")


OF = r"can_review_submission_of\("
ORGWIDE = r"can_review_submission\(organization_id\)"
fnmd5 = lambda n: f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {proc(SIGS[n])})"


def fn_facts(n):
    p = f"FROM pg_catalog.pg_proc p WHERE p.oid = {proc(SIGS[n])}"
    return (f"(SELECT p.prosecdef = {str(SRC[n][3]).lower()} AND p.proconfig = ARRAY['search_path=\"\"'] AND pg_catalog.pg_get_userbyid(p.proowner) = 'postgres' {p}) IS TRUE"
            f" AND has_function_privilege('authenticated', {proc(SIGS[n])}, 'EXECUTE') = {str(SRC[n][4]).lower()}"
            f" AND NOT has_function_privilege('anon', {proc(SIGS[n])}, 'EXECUTE')")


def pre_rows():
    rows = [f"    ('ledger {P1V} present', {G1.ledger(P1V)})", f"    ('ledger {V} absent', NOT {G1.ledger(V)})"]
    rows += [f"    ('p1 {n} at its body', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {proc(s)}) IS NOT DISTINCT FROM {lit(G1.PINS[n])})"
             for n, s in G1.SIGS.items()]
    for n in SRC:
        rows.append(f"    ('{n} at its current body', {fnmd5(n)} IS NOT DISTINCT FROM {lit(OLD_PINS[n])})")
        rows.append(f"    ('{n} mode and grants', {fn_facts(n)})")
    rows += [f"    ('policies on {t}', {polset(t)} IS NOT DISTINCT FROM {lit(w)})" for t, w in POLSET.items()]
    rows += [f"    ('select policy organization-wide', {polq('select')} ~ {lit(ORGWIDE)} AND {polq('select')} !~ {lit(OF)})",
             f"    ('update policy reviewer arms as 4019', {polq('update')} ~ 'reviewer_using' AND {polq('update', 'with_check')} ~ 'reviewer_check'"
             f" AND {polq('update')} ~ 'org_billing_service_off' AND {polq('update', 'with_check')} ~ 'org_billing_service_off'"
             f" AND {polq('update')} !~ {lit(OF)} AND {polq('update', 'with_check')} !~ {lit(OF)})",
             f"    ('attempts policy as 4144', {polq('attempts')} ~ {lit(ORGWIDE)} AND {polq('attempts')} ~ 'report_my_access' AND {polq('attempts')} !~ {lit(OF)})",
             "    ('guard trigger in place', EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgrelid = pg_catalog.to_regclass('public.transaction_submissions')"
             " AND t.tgname = 'status_history_append_only' AND t.tgfoid = pg_catalog.to_regprocedure('public.guard_status_history_append_only()')))"]
    return rows + G1.pin_rows()


def post_rows():
    rows = []
    for n in SRC:
        rows.append(f"    ('{n} body', {fnmd5(n)} IS NOT DISTINCT FROM {lit(NEW_PINS[n])})")
        rows.append(f"    ('{n} mode and grants', {fn_facts(n)})")
    rows += [f"    ('policies on {t}', {polset(t)} IS NOT DISTINCT FROM {lit(w)})" for t, w in POLSET.items()]
    rows += [f"    ('select policy: own or the predicate', {polq('select')} ~ {lit(OF + 'organization_id, submitted_by')} AND {polq('select')} ~ 'submitted_by = ')",
             f"    ('update policy: predicate ANDed, role list kept', {polq('update')} ~ {lit(OF + 'organization_id, submitted_by')}"
             f" AND {polq('update', 'with_check')} ~ {lit(OF + 'organization_id, submitted_by')}"
             f" AND {polq('update')} ~ 'reviewer_using' AND {polq('update', 'with_check')} ~ 'reviewer_check'"
             f" AND {polq('update')} !~ 'it_admin' AND {polq('update', 'with_check')} !~ 'it_admin')",
             f"    ('attempts policy: predicate and the report arm', {polq('attempts')} ~ {lit(OF + 'organization_id, user_id')} AND {polq('attempts')} ~ 'report_my_access')"]
    rows += [f"    ('p1 {n} unchanged', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {proc(s)}) IS NOT DISTINCT FROM {lit(G1.PINS[n])})"
             for n, s in G1.SIGS.items()]
    return rows + G1.pin_rows()


def guard_block(tag, rows, msg):
    return (f"DO ${tag}$\nDECLARE bad text[];\nBEGIN\n"
            "  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n" + ',\n'.join(rows) + "\n  ) c(k, ok)\n"
            "   WHERE c.ok IS NOT TRUE;\n"
            "  IF bad IS NOT NULL THEN\n"
            f"    RAISE EXCEPTION '{msg}: %', bad;\n"
            "  END IF;\nEND\n" f"${tag}$;\n")


HEADER = f"""-- ============================================================================
-- Migration {V}: brokerage groups, the readers (BACKLOG-4293 P2)
--
-- The reviewer check of these readers becomes {PRED}(organization_id, submitter)
-- (added by {P1V}) instead of the organization-wide public.can_review_submission(organization_id):
--   policy transaction_submissions_select_public   USING: own, or the predicate (roles unchanged: authenticated)
--   policy transaction_submissions_update_public   the reviewer arm of USING and of WITH CHECK: the predicate ANDed
--                                                   in; the broker / admin role list is kept (roles unchanged: public)
--   policy submission_attempts_select              USING: own, or the predicate, or report access (unchanged arm)
--   function guard_status_history_append_only      the review-field gate (trigger, SECURITY INVOKER)
--   functions set_submission_checklist_reviewer_check, add_submission_checklist_at_review,
--     remove_submission_checklist_at_review, restore_submission_checklist_at_review: the gate; their row read also
--     selects submitted_by. Each body is the last definition with exact edits; header, owner and grants unchanged.
-- A brokerage with no live group: the predicate equals can_review_submission(org), so every reader answers as before.
-- The caller's own submission: the predicate also equals can_review_submission(org), with or without groups, so there too
--   every reader answers as before (the UPDATE policy's role list still decides who approves).
-- can_review_submission, broker_report_scope, org_report_scope and broker_report_submissions_rows_multi are not
--   redefined; their bodies are checked unchanged before and after.
-- Locks: ALTER POLICY takes ACCESS EXCLUSIVE on public.transaction_submissions (two policies) and on
--   public.submission_attempts (one) until the transaction commits: every read and write of those tables waits
--   meanwhile (lock_timeout 3 s). The policy statements come last. CREATE OR REPLACE FUNCTION locks no table.
-- Needs {P1V} in the ledger. Order: pre-check; functions; policies; post-check.
-- Rollback: {REL}/rollback-{V}.sql (the five functions and three policies as before this migration).
-- Generated by {REL}/gen_p2.py; do not hand-edit.
-- ============================================================================

SET LOCAL lock_timeout = '3s';
"""

PRE = guard_block('pre4293p2', pre_rows(), f'MIGRATION {V} REFUSED, nothing changed')
POST = guard_block('post4293p2', post_rows(), f'POST-CHECK {V} FAILED')
FUNCS = ''.join(fstmt(*NEW[n]) for n in SRC)
POLICIES = ''.join(new for _, new in POLS.values())


def migration(funcs=FUNCS, policies=POLICIES):
    return (HEADER + '\n' + PRE + '\n'
            + '-- ============================================================================ functions\n' + funcs + '\n'
            + '-- ============================================================================ policies (ACCESS EXCLUSIVE)\n' + policies + '\n'
            + '-- ============================================================================ post-check\n' + POST)


MIGRATION = migration()
MIG_MD5 = md5(MIGRATION)
APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen_p2.py; do not hand-edit)\n"
         f"-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n"
         f"-- Needs {P1V} applied. Re-run: the pre-check refuses (the ledger row is present).\n\n"
         + MIGRATION + "\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
         f"VALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

RB_PRE = guard_block('pre4293p2rb',
                     [f"    ('{n} at this migration''s body', {fnmd5(n)} IS NOT DISTINCT FROM {lit(NEW_PINS[n])})" for n in SRC]
                     + [f"    ('{k} policy has the predicate', {polq(k)} ~ {lit(OF)})" for k in POLS]
                     + [f"    ('no later version in the ledger', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}'))"],
                     f'ROLLBACK {V} REFUSED, nothing changed')
RB_POST = guard_block('post4293p2rb',
                      [f"    ('{n} restored', {fnmd5(n)} IS NOT DISTINCT FROM {lit(OLD_PINS[n])})" for n in SRC]
                      + [f"    ('{k} policy restored', {polq(k)} !~ {lit(OF)})" for k in POLS]
                      + [f"    ('update policy check restored', {polq('update', 'with_check')} !~ {lit(OF)})",
                         f"    ('no ledger row', NOT {G1.ledger(V)})"]
                      + [f"    ('policies on {t}', {polset(t)} IS NOT DISTINCT FROM {lit(w)})" for t, w in POLSET.items()] + G1.pin_rows(),
                      f'POST-CHECK ROLLBACK {V} FAILED')
RB_STMTS = ''.join(fstmt(*OLD[n]) for n in SRC) + ''.join(old for old, _ in POLS.values())


def rollback(stmts=RB_STMTS):
    return (f"-- rollback-{V}.sql (generated by {REL}/gen_p2.py; do not hand-edit)\n"
            f"-- Undoes {MIG}: the five functions and the three policies go back to the text of the migrations that\n"
            "-- last defined them (no row changes). Pre-check: every function at this migration's body, the predicate in\n"
            f"-- each policy, no later version in the ledger. Locks as the migration (ACCESS EXCLUSIVE on the two tables).\n"
            "SET LOCAL lock_timeout = '3s';\n" + RB_PRE + '\n' + stmts
            + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';\n\n" + RB_POST)


ROLLBACK = rollback()
P1_LEDGER = (f"INSERT INTO supabase_migrations.schema_migrations (version, name, statements) VALUES ('{P1V}', '{G1.NAME}', ARRAY[]::text[]);\n")

# ================================================================================================ the model and the cells
MEM = {(o, u): (r, st) for o, u, r, st in G1.MEMBERS}
LIVE = {'GA', 'GB'}               # after P1's setup: GC and GZ archived
GROUP_ROWS = {g: list(ms) + ([('AGB', 'broker')] if g == 'GA' else []) for g, (_, _, ms) in G1.GROUPS.items()}
GROUP_ORG = {g: o for g, (o, _, _) in G1.GROUPS.items()}


def gate(o, v, roles=('broker', 'admin', 'it_admin')):
    m = MEM.get((o, v))
    return bool(m and m[0] in roles and m[1] == 'active')


def pred(o, v, s, groups=True):
    """can_review_submission_of(o, s) as v, from the fixture (groups=False: before any group exists)"""
    if not gate(o, v):
        return False
    live = [g for g in LIVE if GROUP_ORG[g] == o] if groups else []
    if s == v or MEM[(o, v)][0] in ('admin', 'it_admin') or not live:   # s == v: his own submission (ruling q40)
        return True
    return any(any(u == v and r in ('broker', 'admin') for u, r in GROUP_ROWS[g]) and any(u == s for u, _ in GROUP_ROWS[g]) for g in live)


for _name, (_o, _v, _s, _want) in G1.TT.items():   # the model must reproduce P1's specification cell by cell
    assert pred(_o, _v, _s) == _want, ('model disagrees with gen.TRUTH', _name)

ORGS3 = ['OG', 'OZ', 'OE']
SUBMITTED = {o: [s for s in G1.SUBS[o] if s is not None] for o in ORGS3}   # submitted_by is NOT NULL (20260122:113)
SUBMITTED['OG'].append('IT')       # an IT admin's own submission: he reviews it, and still cannot approve it
APPROVED = {'OG': ['SA', 'SB', 'SN', 'S2', 'BN'], 'OZ': ['AZ', 'BZ'], 'OE': ['AE', 'BE']}
UPLOADING = {'OG': ['BN', 'BA', 'BC', 'AG', 'AD', 'IT'], 'OZ': ['BZ'], 'OE': ['BE']}
ROWS = {}   # key -> (org, submitter, status)
for _o in ORGS3:
    ROWS.update({f'S_{_o}_{s}': (_o, s, 'submitted') for s in SUBMITTED[_o]})
    ROWS.update({f'A_{_o}_{s}': (_o, s, 'approved') for s in APPROVED[_o]})
    ROWS.update({f'U_{_o}_{s}': (_o, s, 'uploading') for s in UPLOADING[_o]})
ATTEMPTS = {f'T_{o}_{s}': (o, s, f'S_{o}_{s}') for o in ORGS3 for s in SUBMITTED[o]}
P2KEYS = list(ROWS) + list(ATTEMPTS) + [f'H_{o}_{s}' for o in ORGS3 for s in APPROVED[o]] + [f'I_{o}_{s}' for o in ORGS3 for s in APPROVED[o]] + ['TPL']
SELV = {o: list(G1.TRUTH[o]) for o in ORGS3}
# the isolated probes: the guard alone (TRX: another person's row, the two policies as before P2 inside the probe) and WITH
# CHECK alone (WCX: his own uploading row handed to another submitter and approved, the guard off and SELECT as before P2)
ISO_TRG = {'OG': [(v, s) for v in ('AD', 'BA', 'BB', 'BN', 'BC') for s in ('SA', 'SB', 'SN')], 'OZ': [('BZ', 'AZ')], 'OE': [('BE', 'AE')]}
ISO_WCK = {'OG': [(v, 'SB') for v in ('AD', 'BA', 'BN', 'BC', 'AG')], 'OZ': [('BZ', 'AZ')], 'OE': [('BE', 'AE')]}
UPDV_ORG = {'OG': ['AD', 'IT', 'BA', 'BB', 'BN', 'BC', 'AGB', 'BS', 'BXA', 'SA'], 'OZ': ['ADZ', 'BZ', 'AZ'], 'OE': ['BE', 'AE']}
FNV = {'OG': ['AD', 'IT', 'BA', 'BB', 'BN', 'BC', 'AGB', 'BXP', 'BS', 'SA'], 'OZ': ['ADZ', 'BZ', 'AZ'], 'OE': ['BE', 'AE']}
FNS = {'tick': 'set_submission_checklist_reviewer_check', 'add': 'add_submission_checklist_at_review',
       'rm': 'remove_submission_checklist_at_review', 'rs': 'restore_submission_checklist_at_review'}
for _o in ORGS3:
    for _v in SELV[_o] + FNV[_o]:
        assert (_o, _v) in MEM or _v in ('SL', 'BZ', 'AD'), (_o, _v)


def exp_sel(o, v, groups=True):
    return sorted(k for k, (ko, s, _) in ROWS.items() if ko == o and (s == v or pred(o, v, s, groups)))


def exp_att(o, v, groups=True):
    return sorted(k for k, (ko, s, _) in ATTEMPTS.items() if ko == o and (s == v or pred(o, v, s, groups)))


def exp_upd(v, groups=True):
    out = []
    for k, (o, s, st) in ROWS.items():
        if st == 'uploading' and s == v:
            out.append(k)
        elif st == 'submitted' and gate(o, v, ('broker', 'admin')) and pred(o, v, s, groups):
            out.append(k)
    return sorted(out)


exp_trg = lambda o, u, groups=True: pred(o, u, u, groups)
exp_wck = lambda o, u, groups=True: gate(o, u, ('broker', 'admin')) and pred(o, u, u, groups)
exp_iso = lambda o, v, s, groups=True: gate(o, v, ('broker', 'admin')) and pred(o, v, s, groups)

# ================================================================================================ the harness
MARK = 'GROUPS2-ANSWER'
TIMEOUT = '30s'      # the coordinator's limit for one send
SKIP_AFTER_S = 22
COSTV = ['BA', 'BN', 'AD']       # a group's reviewer, a broker in no group, the brokerage's admin
# the cost call: OG's rows (fixture size x 1, 10, 100; the added ones are 'submitted', by SA, SB, SN, S2 in turn) and the
# timed runs per cell (the fastest counts; one run at the largest size)
SIZES = {'1x': (1, 3), '10x': (10, 3), '100x': (100, 1)}
LINEAR_MAX = 15        # hits at 100x < 15 x hits at 10x: linear gives at most 10, quadratic 100 (q30: < 3 x for a doubling)
SET_MS = 25            # the set form at 100x may take today's time plus this
B1_MAX = 1.5           # the decision line for the migration as written: at most 1.5 x today's ms per row (reported, not a failure)
COST_SKIP_S = 14       # the per-row form at 100x is not started after this many seconds of the call
CITY_UPD = 'fx4293p2-upd'

HELPERS2 = r"""-- P2 helpers (plpgsql where a table the migration changes is read; none names an object P1 or P2 adds)
CREATE TEMP TABLE t_base (k text PRIMARY KEY, v text) ON COMMIT DROP;
-- every check is one row; a key list is judged in one statement, not one per key
CREATE TEMP TABLE t_res (k text PRIMARY KEY, v text NOT NULL) ON COMMIT DROP;
CREATE FUNCTION pg_temp.rec(name text, c boolean, detail text) RETURNS void LANGUAGE plpgsql AS $h$
BEGIN
  INSERT INTO pg_temp.t_res VALUES (name, pg_temp.pass(c, detail));
END $h$;
-- one reader's answer x (a key list) against the wanted list: one row prefix_<key> per key of the universe. An answer
-- that is no list (an error) fails every cell.
CREATE FUNCTION pg_temp.cells(prefix text, x text, universe text[], want text[]) RETURNS void LANGUAGE plpgsql AS $h$
DECLARE a jsonb := pg_temp.j(x);
BEGIN
  INSERT INTO pg_temp.t_res
  SELECT prefix || '_' || u, pg_temp.pass(jsonb_typeof(a) = 'array' AND (a ? u) = (u = ANY (want)), x) FROM unnest(universe) u;
END $h$;
CREATE FUNCTION pg_temp.keys(ids jsonb) RETURNS jsonb LANGUAGE sql STABLE AS $h$
  SELECT coalesce(jsonb_agg(t.k ORDER BY t.k COLLATE "C"), '[]'::jsonb) FROM pg_temp.t_fx t
   WHERE jsonb_typeof(ids) = 'array' AND t.v::text IN (SELECT jsonb_array_elements_text(ids))
$h$;
CREATE FUNCTION pg_temp.norm(x text) RETURNS text LANGUAGE sql IMMUTABLE AS $h$
  SELECT CASE WHEN x LIKE 'ERR %' THEN left(x, 9) ELSE x END
$h$;
-- a reviewer function's answer: T (past the reviewer gate: the status gate answers), F (the gate refused), X (else)
CREATE FUNCTION pg_temp.cls(x text) RETURNS text LANGUAGE sql IMMUTABLE AS $h$
  SELECT CASE WHEN x LIKE 'ERR 42501 not_authorized%' THEN 'F' WHEN x LIKE 'ERR 42501 not_open_for_review%' THEN 'T'
              ELSE 'X ' || left(coalesce(x, '-'), 120) END
$h$;
-- a one-row update's answer: T (the row changed), F (refused with 42501), X (else)
CREATE FUNCTION pg_temp.cls1(x text) RETURNS text LANGUAGE sql IMMUTABLE AS $h$
  SELECT CASE WHEN x = '1' THEN 'T' WHEN x LIKE 'ERR 42501%' THEN 'F' ELSE 'X ' || left(coalesce(x, '-'), 120) END
$h$;
CREATE FUNCTION pg_temp.base(k text) RETURNS text LANGUAGE sql STABLE AS $h$ SELECT v FROM pg_temp.t_base WHERE t_base.k = base.k $h$;
CREATE FUNCTION pg_temp.setbase(k text, v text) RETURNS void LANGUAGE sql AS $h$
  INSERT INTO pg_temp.t_base VALUES (k, v) ON CONFLICT (k) DO UPDATE SET v = excluded.v
$h$;
-- p2_as: query q as API role rl with the claims of fixture user k (NULL: none), in a block that is ALWAYS undone (a
-- write leaves nothing). mode val: q's single jsonb value; ids: the same mapped to fixture keys; dml: the row count, or
-- with post given, post's value read as postgres before the undo. An error: 'ERR <state> <message>'.
CREATE FUNCTION pg_temp.p2_as(k text, rl text, q text, mode text, post text) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE j jsonb; n bigint; out text; err text;
BEGIN
  BEGIN
    PERFORM pg_temp.api_claims(CASE WHEN k IS NULL THEN NULL ELSE pg_temp.f(k) END, rl);
    EXECUTE format('SET LOCAL ROLE %I', rl);
    IF mode = 'dml' THEN
      EXECUTE q;
      GET DIAGNOSTICS n = ROW_COUNT;
      out := n::text;
    ELSE
      EXECUTE q INTO j;
      out := coalesce(j::text, 'null');
    END IF;
    EXECUTE 'RESET ROLE';
    PERFORM set_config('request.jwt.claims', '', true);
    PERFORM set_config('request.jwt.claim.sub', '', true);
    PERFORM set_config('request.jwt.claim.role', '', true);
    IF mode = 'ids' THEN
      out := pg_temp.keys(j)::text;
    ELSIF post IS NOT NULL THEN
      EXECUTE post INTO j;
      out := coalesce(j::text, 'null');
    END IF;
    RAISE EXCEPTION USING ERRCODE = 'MC093', MESSAGE = 'p2 undo';
  EXCEPTION
    WHEN SQLSTATE 'MC093' THEN NULL;
    WHEN OTHERS THEN err := 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200);
  END;
  RETURN coalesce(err, out);
END $h$;
-- p2_iso: a one-row update as user k with the stored statements ks run first (as postgres), all in a block that is ALWAYS
-- undone: one reader is measured alone, with the readers in front of it opened as they were before P2
CREATE FUNCTION pg_temp.p2_iso(ks text[], k text, q text) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE x text; st text; out text; err text;
BEGIN
  BEGIN
    FOREACH x IN ARRAY ks LOOP
      FOREACH st IN ARRAY (SELECT t.v FROM pg_temp.t_sql t WHERE t.k = x) LOOP
        EXECUTE st;
      END LOOP;
    END LOOP;
    out := pg_temp.p2_as(k, 'authenticated', q, 'dml', NULL);
    RAISE EXCEPTION USING ERRCODE = 'MC095', MESSAGE = 'p2 iso undo';
  EXCEPTION
    WHEN SQLSTATE 'MC095' THEN NULL;
    WHEN OTHERS THEN err := 'X iso ' || SQLSTATE || ' ' || left(SQLERRM, 200);
  END;
  RETURN coalesce(err, out);
END $h$;
-- p2_explain: EXPLAIN (ANALYZE, BUFFERS) of the submissions list of brokerage o as user k (authenticated), undone
CREATE FUNCTION pg_temp.p2_explain(k text, o text) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE j text; p jsonb; err text;
BEGIN
  BEGIN
    PERFORM pg_temp.api_claims(pg_temp.f(k), 'authenticated');
    SET LOCAL ROLE authenticated;
    EXECUTE format('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT s.id, s.status, s.created_at FROM public.transaction_submissions s'
                   ' WHERE s.organization_id = %L::uuid ORDER BY s.created_at DESC', pg_temp.s(o)) INTO j;
    RAISE EXCEPTION USING ERRCODE = 'MC094', MESSAGE = 'p2 explain undo';
  EXCEPTION
    WHEN SQLSTATE 'MC094' THEN NULL;
    WHEN OTHERS THEN err := 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200);
  END;
  IF err IS NOT NULL THEN RETURN jsonb_build_object('ok', false, 'err', err); END IF;
  p := j::jsonb -> 0;
  RETURN jsonb_build_object('ok', true, 'exec_ms', p -> 'Execution Time', 'hits', p #> '{Plan,Shared Hit Blocks}',
                            'reads', p #> '{Plan,Shared Read Blocks}', 'rows', p #> '{Plan,Actual Rows}');
END $h$;
-- the catalog facts the rollback must restore: a policy's expressions and roles, a function's body, mode and ACL
CREATE FUNCTION pg_temp.polfp(t text, n text) RETURNS text LANGUAGE sql STABLE AS $h$
  SELECT md5(coalesce(p.qual, '') || '|' || coalesce(p.with_check, '') || '|' || p.roles::text || '|' || p.cmd || '|' || p.permissive)
    FROM pg_catalog.pg_policies p WHERE p.schemaname = 'public' AND p.tablename = t AND p.policyname = n
$h$;
CREATE FUNCTION pg_temp.fnfp(sig text) RETURNS text LANGUAGE sql STABLE AS $h$
  SELECT md5(p.prosrc) || '|' || p.prosecdef::text || '|' || coalesce(p.proconfig::text, '') || '|' || coalesce(p.proacl::text, '') || '|' || p.provolatile::text
    FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(sig)
$h$;
"""


# the one text p2_as runs after RESET ROLE (its post argument): the only query text that may call pg_temp
UPD_POST = f"SELECT pg_temp.keys(coalesce(jsonb_agg(s.id), '[]'::jsonb)) FROM public.transaction_submissions s WHERE s.property_city = '{CITY_UPD}'"
# ------------------------------------------------------------------ reader expressions (plpgsql text expressions)
def q_sel(o, table='transaction_submissions'):
    return (f"format('SELECT coalesce(jsonb_agg(s.id), ''[]''::jsonb) FROM public.{table} s WHERE s.organization_id = %L::uuid', pg_temp.s('{o}'))")


R_SEL = lambda o, v: f"pg_temp.p2_as('{v}', 'authenticated', {q_sel(o)}, 'ids', NULL)"
R_ATT = lambda o, v: f"pg_temp.p2_as('{v}', 'authenticated', {q_sel(o, 'submission_attempts')}, 'ids', NULL)"
R_UPD = lambda v: (f"pg_temp.p2_as('{v}', 'authenticated', 'UPDATE public.transaction_submissions SET property_city = ''{CITY_UPD}''', 'dml', "
                   f"'SELECT pg_temp.keys(coalesce(jsonb_agg(s.id), ''[]''::jsonb)) FROM public.transaction_submissions s WHERE s.property_city = ''{CITY_UPD}''')")
R_TRG = lambda o, u: (f"pg_temp.cls1(pg_temp.p2_as('{u}', 'authenticated', format('UPDATE public.transaction_submissions SET review_notes = %L WHERE id = %L::uuid',"
                      f" 'fx4293p2-note', pg_temp.s('U_{o}_{u}')), 'dml', NULL))")
R_WCK = lambda o, u: (f"pg_temp.cls1(pg_temp.p2_as('{u}', 'authenticated', format('UPDATE public.transaction_submissions SET status = %L WHERE id = %L::uuid',"
                      f" 'approved', pg_temp.s('U_{o}_{u}')), 'dml', NULL))")
R_TRX = lambda o, v, s: (f"pg_temp.cls1(pg_temp.p2_iso(ARRAY['iso_sel', 'iso_upd'], '{v}', format('UPDATE public.transaction_submissions SET review_notes = %L WHERE id = %L::uuid',"
                         f" 'fx4293p2-note', pg_temp.s('S_{o}_{s}'))))")
R_WCX = lambda o, v, s: (f"pg_temp.cls1(pg_temp.p2_iso(ARRAY['iso_sel', 'iso_guard_off'], '{v}', format('UPDATE public.transaction_submissions SET status = %L, submitted_by = %L::uuid WHERE id = %L::uuid',"
                         f" 'approved', pg_temp.s('{s}'), pg_temp.s('U_{o}_{v}'))))")
ISO = {'iso_sel': SEL_OLD, 'iso_upd': UPD_OLD,
       'iso_guard_off': 'ALTER TABLE public.transaction_submissions DISABLE TRIGGER status_history_append_only;\n'}
FN_ARGS = {'tick': lambda o, s: f"format('SELECT to_jsonb(public.set_submission_checklist_reviewer_check(%L::uuid, true))', pg_temp.s('I_{o}_{s}'))",
           'add': lambda o, s: f"format('SELECT to_jsonb(public.add_submission_checklist_at_review(%L::uuid, %L::uuid))', pg_temp.s('A_{o}_{s}'), pg_temp.s('TPL'))",
           'rm': lambda o, s: f"format('SELECT to_jsonb(public.remove_submission_checklist_at_review(%L::uuid))', pg_temp.s('H_{o}_{s}'))",
           'rs': lambda o, s: f"format('SELECT to_jsonb(public.restore_submission_checklist_at_review(%L::uuid, %L::uuid))', pg_temp.s('A_{o}_{s}'), pg_temp.s('H_{o}_{s}'))"}
R_FN = lambda f, o, v, s: f"pg_temp.cls(pg_temp.p2_as('{v}', 'authenticated', {FN_ARGS[f](o, s)}, 'val', NULL))"
R_ANON_SEL = f"pg_temp.norm(pg_temp.p2_as(NULL, 'anon', {q_sel('OG')}, 'val', NULL))"
R_ANON_UPD = "pg_temp.norm(pg_temp.p2_as(NULL, 'anon', 'UPDATE public.transaction_submissions SET property_city = ''fx4293p2-anon''', 'dml', NULL))"


def readers(o, z_orgs_upd=True):
    """(base key, expression, kind) for every reader of brokerage o; kind set = a key list, cls = T/F"""
    out = [(f'SEL_{o}_{v}', R_SEL(o, v), 'set') for v in SELV[o]]
    out += [(f'ATT_{o}_{v}', R_ATT(o, v), 'set') for v in SELV[o]]
    out += [(f'UPD_{o}_{v}', R_UPD(v), 'set') for v in UPDV_ORG[o]]
    out += [(f'TRG_{o}_{u}', R_TRG(o, u), 'cls') for u in UPLOADING[o]]
    out += [(f'WCK_{o}_{u}', R_WCK(o, u), 'cls') for u in UPLOADING[o]]
    out += [(f'TRX_{o}_{v}_{s}', R_TRX(o, v, s), 'cls') for v, s in ISO_TRG[o]]
    out += [(f'WCX_{o}_{v}_{s}', R_WCX(o, v, s), 'cls') for v, s in ISO_WCK[o]]
    out += [(f'FN_{f}_{o}_{v}_{s}', R_FN(f, o, v, s), 'cls') for f in FNS for v in FNV[o] for s in APPROVED[o]]
    return out


def expected(key, groups):
    p = key.split('_')
    kind = p[0]
    if kind == 'SEL':
        return exp_sel(p[1], p[2], groups)
    if kind == 'ATT':
        return exp_att(p[1], p[2], groups)
    if kind == 'UPD':
        return exp_upd(p[2], groups)
    if kind == 'TRG':
        return 'T' if exp_trg(p[1], p[2], groups) else 'F'
    if kind == 'WCK':
        return 'T' if exp_wck(p[1], p[2], groups) else 'F'
    if kind in ('TRX', 'WCX'):
        return 'T' if exp_iso(p[1], p[2], p[3], groups) else 'F'
    if kind == 'FN':
        return 'T' if pred(p[2], p[3], p[4], groups) else 'F'
    raise KeyError(key)


def baseline_block():
    """before any unit (P1 not applied, no group exists): every reader as today, stored; plus the catalog facts"""
    out = ["DO $base4293p2$", "BEGIN"]
    for o in ORGS3:
        for k, e, _ in readers(o):
            out.append(f"  PERFORM pg_temp.setbase('Z|{k}', pg_temp.norm({e}));")
    out.append(f"  PERFORM pg_temp.setbase('Z|ANON_SEL', {R_ANON_SEL});")
    out.append(f"  PERFORM pg_temp.setbase('Z|ANON_UPD', {R_ANON_UPD});")
    for k, (t, n) in POLNAME.items():
        out.append(f"  PERFORM pg_temp.setbase('pol|{k}', pg_temp.polfp('{t}', '{n}'));")
    for n in SRC:
        out.append(f"  PERFORM pg_temp.setbase('fn|{n}', pg_temp.fnfp({lit(SIGS[n])}));")
    out += ["  PERFORM pg_temp.setbase('anon_select_priv', has_table_privilege('anon', 'public.transaction_submissions', 'SELECT')::text);",
            "  PERFORM pg_temp.setbase('anon_update_priv', has_table_privilege('anon', 'public.transaction_submissions', 'UPDATE')::text);",
            "  PERFORM pg_temp.setbase('n_submissions', (SELECT count(*) FROM public.transaction_submissions)::text);",
            "END", "$base4293p2$;"]
    return '\n'.join(out) + '\n'


def fixtures2():
    keys = ', '.join(lit(k) for k in P2KEYS)
    sub_rows = ',\n         '.join(
        f"(pg_temp.f('{k}'), pg_temp.f('{o}'), pg_temp.f('{s}'), 'fx4293p2-{k.lower()}', 'Fx 4293 {k} Lane', 'Fixture City', 'CA', 'purchase', 400000, '{st}', 1, now() - interval '3 days')"
        for k, (o, s, st) in ROWS.items())
    att_rows = ',\n         '.join(f"(pg_temp.f('{k}'), pg_temp.f('{sk}'), pg_temp.f('{s}'), pg_temp.f('{o}'))" for k, (o, s, sk) in ATTEMPTS.items())
    hdr_rows = ', '.join(f"(pg_temp.f('H_{o}_{s}'), pg_temp.f('A_{o}_{s}'), 'Fx 4293 checklist', 0)" for o in ORGS3 for s in APPROVED[o])
    itm_rows = ', '.join(f"(pg_temp.f('I_{o}_{s}'), pg_temp.f('A_{o}_{s}'), pg_temp.f('H_{o}_{s}'), 'Fx 4293 item', true, false, 0, false)"
                         for o in ORGS3 for s in APPROVED[o])
    orgs = ', '.join(lit(o) for o in ORGS3)
    pins = '\n'.join(f"    AND {fnmd5(n)} IS NOT DISTINCT FROM {lit(OLD_PINS[n])}" for n in SRC)
    return f"""DO $fx2$
DECLARE r jsonb;
BEGIN
  -- P2 fixture ids 00000000-0000-4293-8002-<n>, one per key
  PERFORM pg_temp.put(x.k, format('00000000-0000-4293-8002-%s', lpad(to_hex(x.n::int), 12, '0'))::uuid)
     FROM unnest(ARRAY[{keys}]) WITH ORDINALITY x(k, n);
  PERFORM pg_temp.fx_check('{V} not applied, the readers at their current bodies',
    NOT {G1.ledger(V)}
{pins},
    NULL);
  PERFORM pg_temp.fx_check('P2 fixture ids unused',
    NOT EXISTS (SELECT 1 FROM public.transaction_submissions s WHERE s.id IN (SELECT v FROM pg_temp.t_fx)), NULL);
  -- DIRECT (the billing flows and the desktop's submit path write these): plans, submissions, checklists, attempts;
  -- triggers off while they are written
  SET LOCAL session_replication_role = replica;
  -- the highest plan tier, transaction_checklists on by override (the four reviewer functions check it)
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  SELECT pg_temp.f(o), (SELECT p.id FROM public.plans p ORDER BY public.tier_rank(p.tier) DESC, p.sort_order, p.name LIMIT 1),
         jsonb_build_object('transaction_checklists', jsonb_build_object('enabled', true))
    FROM unnest(ARRAY[{orgs}]) o;
  INSERT INTO public.transaction_submissions (id, organization_id, submitted_by, local_transaction_id, property_address, property_city,
         property_state, transaction_type, listing_price, status, version, created_at)
  VALUES {sub_rows};
  INSERT INTO public.submission_checklists (id, submission_id, template_name, sort_order)
  VALUES {hdr_rows};
  INSERT INTO public.submission_checklist_items (id, submission_id, submission_checklist_id, title, is_required, is_checked, sort_order, reviewer_checked)
  VALUES {itm_rows};
  INSERT INTO public.submission_attempts (id, submission_id, user_id, organization_id)
  VALUES {att_rows};
  SET LOCAL session_replication_role = origin;
  PERFORM pg_temp.fx_check('P2 rows', (SELECT count(*) FROM public.transaction_submissions s WHERE s.id IN (SELECT v FROM pg_temp.t_fx)) = {len(ROWS)}
    AND (SELECT count(*) FROM public.submission_attempts a WHERE a.id IN (SELECT v FROM pg_temp.t_fx)) = {len(ATTEMPTS)}, NULL);
  -- every P2 key names a row that exists (a probe maps row ids back to keys: a row under another id would be invisible to it)
  PERFORM pg_temp.fx_check('every P2 key has its row', NOT EXISTS (
    SELECT 1 FROM pg_temp.t_fx x WHERE x.v::text LIKE '00000000-0000-4293-8002-%' AND x.k <> 'TPL'
       AND x.v NOT IN (SELECT s.id FROM public.transaction_submissions s UNION ALL SELECT a.id FROM public.submission_attempts a
                       UNION ALL SELECT h.id FROM public.submission_checklists h UNION ALL SELECT i.id FROM public.submission_checklist_items i)), NULL);
  -- the reviewer functions can pass their feature gate, and today's gate answers for a brokerage broker
  r := pg_temp.j(pg_temp.call_as(pg_temp.f('AD'), format('SELECT public.check_feature_access(%L::uuid, %L)', pg_temp.s('OG'), 'transaction_checklists'), 'authenticated'));
  PERFORM pg_temp.fx_check('transaction_checklists allowed in OG', r ->> 'allowed' = 'true', r::text);
  PERFORM pg_temp.fx_check('BN reviews OG today', pg_temp.crs('BN', 'OG') = 'true', pg_temp.crs('BN', 'OG'));
END
$fx2$;
"""


def P(name, cond, detail='NULL'):
    return f"  PERFORM pg_temp.rec('{name}', {cond}, {detail});\n"


qarr = lambda xs: 'ARRAY[' + ', '.join(lit(x) for x in xs) + ']::text[]'


def set_cells(prefix, var, universe, want):
    return f"  PERFORM pg_temp.cells('{prefix}', {var}, {qarr(universe)}, {qarr(sorted(want))});\n"


SETUP = G1.check_body()
SETUP = SETUP[:SETUP.index("  -- the write functions' refusals\n")]
_n = SETUP.count('res := res ||')
SETUP, _m = re.subn(r"  res := res \|\| jsonb_build_object\('(\w+)', pg_temp\.pass\((.*)\)\);\n", r"  PERFORM pg_temp.rec('\1', \2);\n", SETUP)
assert _n == _m > 0 and 'res :=' not in SETUP, (_n, _m)


def zero_checks(o, tag, groups):
    """every reader of o compared with the baseline (today's answer); also the baseline against the model"""
    out = f"  -- {tag}: brokerage {o}, every reader as before P2\n"
    for k, e, kind in [r for r in readers(o) if groups or not r[0].startswith('FN_') or r[0].split('_')[-1] in Z0_FN_SUBS]:
        out += f"  x := {e};\n" + P(f'{tag}_{k}', f"pg_temp.norm(x) IS NOT DISTINCT FROM pg_temp.base('Z|{k}')", "x || ' / base ' || coalesce(pg_temp.base('Z|' || '" + k + "'), '-')")
        if groups:   # the truth table, from the same answer
            want = expected(k, True)
            if kind == 'set':
                uni = sorted(kk for kk, (ko, _, _) in (ROWS.items() if not k.startswith('ATT') else ATTEMPTS.items()) if ko == o or k.startswith('UPD'))
                out += set_cells(k, 'x', uni, set(want))
            else:
                out += P(k, f"x = '{want}'", 'x')
    return out


def base_model_checks():
    """the baseline (read before anything is applied) equals the model of today's rules: the fixture is what it claims"""
    out = "  -- the baseline is today's behaviour as modelled (no groups: the predicate is can_review_submission)\n"
    for o in ORGS3:
        for k, _, kind in readers(o):
            want = expected(k, False)
            w = json.dumps(want) if kind == 'set' else want
            out += P(f'B_{k}', f"pg_temp.base('Z|{k}') = {lit(w)}", f"pg_temp.base('Z|{k}')")
    return out


def family(name):
    """the probe family a check belongs to: a mutation unit runs the families of its named checks (and G, RB)"""
    p = name.split('_')
    return 'FN_' + p[1] if p[0] == 'FN' else 'ANON' if p[0] == 'A' else p[0]


Z0_FN_SUBS = ('SA', 'BN')   # the four functions before any group exists: another person's deal and (for BN) his own
OG_FAMS = ['SEL', 'ATT', 'UPD', 'TRG', 'WCK', 'TRX', 'WCX'] + ['FN_' + f for f in FNS]


def truth_og(fam):
    out = f"  -- brokerage OG with groups A, B (live) and C (archived): the truth table of {fam}\n"
    for k, e, kind in [r for r in readers('OG') if family(r[0]) == fam]:
        want = expected(k, True)
        out += f"  x := {e};\n"
        if kind == 'set':
            uni = sorted(kk for kk, (ko, _, _) in (ATTEMPTS.items() if k.startswith('ATT') else ROWS.items()) if ko == 'OG' or k.startswith('UPD'))
            out += set_cells(k, 'x', uni, set(want))
        else:
            out += P(k, f"x = '{want}'", 'x')
    return out


def catalog_checks():
    out = "  -- catalog: bodies, modes, grants; policies; the pins of other items; P1 untouched\n"
    for n in SRC:
        out += P(f'G_body_{n}', f"{fnmd5(n)} = {lit(NEW_PINS[n])}", f"{fnmd5(n)}")
        out += P(f'G_facts_{n}', f"split_part(pg_temp.fnfp({lit(SIGS[n])}), '|', 2) || split_part(pg_temp.fnfp({lit(SIGS[n])}), '|', 3) || split_part(pg_temp.fnfp({lit(SIGS[n])}), '|', 4)"
                 f" || split_part(pg_temp.fnfp({lit(SIGS[n])}), '|', 5) = split_part(pg_temp.base('fn|{n}'), '|', 2) || split_part(pg_temp.base('fn|{n}'), '|', 3)"
                 f" || split_part(pg_temp.base('fn|{n}'), '|', 4) || split_part(pg_temp.base('fn|{n}'), '|', 5)", f"pg_temp.fnfp({lit(SIGS[n])})")
    for t, w in POLSET.items():
        out += P(f'G_polset_{t}', f"{polset(t)} IS NOT DISTINCT FROM {lit(w)}", polset(t))
    out += P('G_select_predicate', f"{polq('select')} ~ {lit(OF + 'organization_id, submitted_by')}", polq('select'))
    out += P('G_update_using_predicate', f"{polq('update')} ~ {lit(OF + 'organization_id, submitted_by')}", polq('update'))
    out += P('G_update_check_predicate', f"{polq('update', 'with_check')} ~ {lit(OF + 'organization_id, submitted_by')}", polq('update', 'with_check'))
    out += P('G_update_roles_kept', f"{polq('update')} ~ 'reviewer_using' AND {polq('update', 'with_check')} ~ 'reviewer_check'"
                                    f" AND {polq('update')} !~ 'it_admin' AND {polq('update', 'with_check')} !~ 'it_admin'", polq('update'))
    out += P('G_att_predicate', f"{polq('attempts')} ~ {lit(OF + 'organization_id, user_id')}", polq('attempts'))
    out += P('G_att_report_arm', f"{polq('attempts')} ~ 'report_my_access'", polq('attempts'))
    for n, s in G1.SIGS.items():
        out += P(f'G_p1_{n}', f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {proc(s)}) IS NOT DISTINCT FROM {lit(G1.PINS[n])}")
    for k, v in G1.PINNED.items():
        out += P(f"G_pinned_{k.split('(')[0][7:]}", f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {proc(k)}) IS NOT DISTINCT FROM {lit(v)}")
    return out


def anon_checks():
    out = "  -- anon: SELECT and UPDATE answer as before P2 (rows, or the same SQLSTATE), never a new permission error\n"
    out += f"  x := {R_ANON_SEL};\n" + P('A_anon_select', "x IS NOT DISTINCT FROM pg_temp.base('Z|ANON_SEL')", "x || ' / base ' || coalesce(pg_temp.base('Z|ANON_SEL'), '-')")
    out += f"  x := {R_ANON_UPD};\n" + P('A_anon_update', "x IS NOT DISTINCT FROM pg_temp.base('Z|ANON_UPD')", "x || ' / base ' || coalesce(pg_temp.base('Z|ANON_UPD'), '-')")
    return out


def rollback_checks():
    out = "  -- a second run refuses; then the rollback under test restores every body and policy\n"
    out += "  x := pg_temp.run((SELECT v FROM pg_temp.t_sql WHERE k = 'm2'));\n"
    out += P('RB_rerun_refused', f"x LIKE '%MIGRATION {V} REFUSED%'", 'x')
    out += "  x := pg_temp.run((SELECT v FROM pg_temp.t_sql WHERE k = rbkey));\n"
    out += P('RB_ran', "x = 'ok'", 'x')
    out += P('RB_bodies_restored', ' AND '.join(f"pg_temp.fnfp({lit(SIGS[n])}) IS NOT DISTINCT FROM pg_temp.base('fn|{n}')" for n in SRC))
    for k, (t, n) in POLNAME.items():
        out += P(f'RB_{k}_restored', f"pg_temp.polfp('{t}', '{n}') IS NOT DISTINCT FROM pg_temp.base('pol|{k}')", f"pg_temp.polfp('{t}', '{n}')")
    out += P('RB_p1_kept', f"{proc(G1.SIGS['can_review_submission_of'])} IS NOT NULL")
    return out


def phases():
    """[(family, text)] in run order. SETUP always runs; the others are gated by the family list a unit passes."""
    return ([('Z0', zero_checks('OG', 'Z0', False)), ('SETUP', "  -- groups through P1's functions (as P1's harness sets them up)\n" + SETUP)]
            + [(f, truth_og(f)) for f in OG_FAMS]
            + [('Z1', zero_checks('OZ', 'Z1', True) + zero_checks('OE', 'Z1', True)), ('ANON', anon_checks()), ('B', base_model_checks()),
               ('G', catalog_checks()), ('RB', rollback_checks())])


def check_body(ph=None):
    """each phase timed; a phase runs when the unit asks for every family (NULL) or for this one"""
    out = ''
    for f, text in ph or phases():
        lap = f"  t1 := clock_timestamp(); ms := ms || jsonb_build_object('{f}', round(extract(epoch FROM t1 - t0) * 1000, 1)); t0 := t1;\n"
        out += text + lap if f == 'SETUP' else f"  IF fams IS NULL OR '{f}' = ANY (fams) THEN\n{text}{lap}  END IF;\n"
    return out


def unit_families(red):
    return sorted({family(k) for k in red} | {'G', 'RB'})


ZERO_FAMS = ['Z0', 'Z1', 'ANON', 'B']


def clean_units(call):
    """{unit: probe families} of a call's clean units. s0 runs the full matrix, in two units so that neither holds the locks
    for all of it. c1 to c4 run clean the families their mutation units use: every named check is shown green in its own call."""
    if call == 's0':
        return {'clean_zero': ZERO_FAMS, 'clean_groups': OG_FAMS + ['G', 'RB']}
    muts = mutations()
    return {'clean': sorted({f for u in CALLS[call][0] for f in unit_families(muts[u][2])})}


def units_of(call):
    """[(unit, families)] of a call, in run order (families None: the cost call)"""
    if call == 'k':
        return [('set_same', OG_FAMS + ['SP'])] + [(f'cost_{size}', [f'K{size}']) for size in SIZES]
    muts = mutations()
    return list(clean_units(call).items()) + [(u, unit_families(muts[u][2])) for u in CALLS[call][0]]


# ------------------------------------------------------------------ the cost call (k)
# THE SET FORM (SR 1564c1fb, B1): measured here, on top of the migration, inside the rolled-back unit. NOT part of the
# migration. Two caller-bound functions without parameters, read once per statement by the policies.
SETF = {'my_fully_reviewed_organizations': """CREATE OR REPLACE FUNCTION public.my_fully_reviewed_organizations()
RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $fn$
  SELECT f.organization_id
    FROM public.organization_members f
   WHERE f.user_id = (SELECT auth.uid())
     AND public.can_review_submission(f.organization_id)
     AND (f.role IN ('admin', 'it_admin')
          OR NOT EXISTS (SELECT 1 FROM public.organization_groups z
                          WHERE z.organization_id = f.organization_id AND z.archived_at IS NULL))
$fn$;
REVOKE ALL ON FUNCTION public.my_fully_reviewed_organizations() FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.my_fully_reviewed_organizations() TO authenticated;
""", 'my_reviewable_submitters': """CREATE OR REPLACE FUNCTION public.my_reviewable_submitters()
RETURNS TABLE (organization_id uuid, submitter_id uuid) LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $fn$
  SELECT r.organization_id, a.user_id
    FROM public.organization_group_members r
    JOIN public.organization_groups g ON g.id = r.group_id AND g.organization_id = r.organization_id
    JOIN public.organization_group_members a ON a.group_id = r.group_id
   WHERE r.user_id = (SELECT auth.uid())
     AND r.group_role IN ('broker', 'admin')
     AND g.archived_at IS NULL
     AND public.can_review_submission(r.organization_id)
  UNION
  SELECT o.organization_id, o.user_id
    FROM public.organization_members o
   WHERE o.user_id = (SELECT auth.uid())
     AND public.can_review_submission(o.organization_id)
$fn$;
REVOKE ALL ON FUNCTION public.my_reviewable_submitters() FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.my_reviewable_submitters() TO authenticated;
"""}
in_sets = lambda sub: (f"(organization_id IN (SELECT public.my_fully_reviewed_organizations())"
                       f" OR (organization_id, {sub}) IN (SELECT s.organization_id, s.submitter_id FROM public.my_reviewable_submitters() s))")
SET_POL = {k: new.replace(f'{PRED}(organization_id, {sub})', in_sets(sub))
           for (k, (_, new)), sub in zip(POLS.items(), ('submitted_by', 'submitted_by', 'user_id'))}
for _k, _t in SET_POL.items():
    assert PRED not in _t and _t.count('my_reviewable_submitters') == (2 if _k == 'update' else 1) and _t.count('(') == _t.count(')'), _k
SET_SQL = ''.join(SETF.values()) + ''.join(SET_POL.values())
SET_LIVE = ' AND '.join(f"{polq(k)} ~ 'my_reviewable_submitters' AND {polq(k)} !~ {lit(OF)}" for k in POLS)

K_HELPERS = r"""-- the cost call's helpers. A probe's query is finished text before the role changes: the API role cannot read the kit's
-- own tables, so nothing between SET LOCAL ROLE and the undo may call pg_temp or name a temporary table.
CREATE FUNCTION pg_temp.k_scan(p jsonb) RETURNS numeric LANGUAGE plpgsql AS $h$
DECLARE n numeric := 0; c jsonb;
BEGIN
  IF p ->> 'Relation Name' = 'transaction_submissions' THEN
    n := (coalesce((p ->> 'Actual Rows')::numeric, 0) + coalesce((p ->> 'Rows Removed by Filter')::numeric, 0)) * coalesce((p ->> 'Actual Loops')::numeric, 1);
  END IF;
  FOR c IN SELECT e FROM jsonb_array_elements(coalesce(p -> 'Plans', '[]'::jsonb)) e LOOP
    n := n + pg_temp.k_scan(c);
  END LOOP;
  RETURN n;
END $h$;
-- EXPLAIN (ANALYZE, BUFFERS) of q as user u (authenticated), reps times, each undone; the fastest run counts
CREATE FUNCTION pg_temp.k_explain(u uuid, q text, reps integer) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE j text; p jsonb; best jsonb; err text;
BEGIN
  FOR i IN 1 .. reps LOOP
    BEGIN
      PERFORM pg_temp.api_claims(u, 'authenticated');
      SET LOCAL ROLE authenticated;
      EXECUTE 'EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' || q INTO j;
      RAISE EXCEPTION USING ERRCODE = 'MC094', MESSAGE = 'p2 explain undo';
    EXCEPTION
      WHEN SQLSTATE 'MC094' THEN NULL;
      WHEN OTHERS THEN err := 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200);
    END;
    IF err IS NOT NULL THEN RETURN jsonb_build_object('ok', false, 'err', err); END IF;
    p := j::jsonb -> 0;
    IF best IS NULL OR (p ->> 'Execution Time')::numeric < (best ->> 'exec_ms')::numeric THEN
      best := jsonb_build_object('ok', true, 'exec_ms', p -> 'Execution Time', 'plan_ms', p -> 'Planning Time', 'hits', p #> '{Plan,Shared Hit Blocks}',
                                 'reads', p #> '{Plan,Shared Read Blocks}', 'rows', p #> '{Plan,Actual Rows}', 'read_rows', pg_temp.k_scan(p -> 'Plan'));
    END IF;
  END LOOP;
  RETURN best;
END $h$;
-- the list read of the Submissions page (broker-portal/app/dashboard/submissions/page.tsx:180-191: every deal head, its
-- columns, scope and order), without its 1,000-row blocks, so that every row is judged exactly once
CREATE FUNCTION pg_temp.k_list() RETURNS text LANGUAGE plpgsql AS $h$
BEGIN
  RETURN format('SELECT id, parent_submission_id, status, created_at, submitted_by, property_address, property_city, property_state, sale_price, listing_price'
                ' FROM public.transaction_submissions WHERE status <> ''uploading'' AND organization_id = ANY (ARRAY[%L]::uuid[]) ORDER BY id', pg_temp.s('OG'));
END $h$;
-- one form (old, new, set) at one size, for the three viewers: into t_base as K|form|size|viewer
CREATE FUNCTION pg_temp.k_run(form text, size text, reps integer, last_start numeric) RETURNS void LANGUAGE plpgsql AS $h$
DECLARE v text;
BEGIN
  FOREACH v IN ARRAY ARRAY[{{COSTV}}] LOOP
    PERFORM pg_temp.setbase('K|' || form || '|' || size || '|' || v,
      (CASE WHEN extract(epoch FROM clock_timestamp()) - (SELECT t.v FROM pg_temp.t_probe t WHERE t.k = 't_start') > last_start
            THEN jsonb_build_object('ok', false, 'err', 'SKIPPED for time')
            ELSE pg_temp.k_explain(pg_temp.f(v), pg_temp.k_list(), reps) END)::text);
  END LOOP;
END $h$;
""".replace('{{COSTV}}', ', '.join(lit(v) for v in COSTV))

FX_OG = [k for k, (o, _, _) in ROWS.items() if o == 'OG']
BULK = ['SA', 'SB', 'SN', 'S2']
size_rows = lambda size: len(FX_OG) * SIZES[size][0]          # OG's rows at a size, uploading ones included


def want_rows(form, size, v):
    """the rows the list must return: today every deal of the brokerage, with either new form the viewer's own and reviewable"""
    groups = form != 'old'
    fx = sum(1 for k in FX_OG if ROWS[k][2] != 'uploading' and (ROWS[k][1] == v or pred('OG', v, ROWS[k][1], groups)))
    bulk = size_rows(size) - len(FX_OG)
    return fx + sum(bulk // 4 + (1 if i in [1 + n % 4 for n in range(1, bulk % 4 + 1)] else 0) for i, b in enumerate(BULK, 1) if pred('OG', v, b, groups))


def k_grow(prev, size):
    """rows from size prev to size (statements of the main block; triggers off while they are written)"""
    a, b = size_rows(prev) - len(FX_OG) + 1, size_rows(size) - len(FX_OG)
    return ["  SET LOCAL session_replication_role = replica;",
            "  INSERT INTO public.transaction_submissions (id, organization_id, submitted_by, local_transaction_id, property_address, property_city,",
            "         property_state, transaction_type, listing_price, status, version, created_at)",
            f"  SELECT gen_random_uuid(), pg_temp.f('OG'), pg_temp.f((ARRAY[{', '.join(lit(x) for x in BULK)}])[1 + n % 4]), 'fx4293p2-bulk-' || n, 'Fx 4293 bulk ' || n, 'Fixture City', 'CA',",
            f"         'purchase', 100000 + n, 'submitted', 1, now() - make_interval(mins => n)\n    FROM generate_series({a}, {b}) n;",
            "  SET LOCAL session_replication_role = origin;"]


def k_pre():
    """what the main block does before each unit: the size, then today's policy at that size (no lock held)"""
    out, prev = {}, None
    for size, (_, reps) in SIZES.items():
        out[f'cost_{size}'] = (k_grow(prev, size) if prev else []) + [f"  PERFORM pg_temp.k_run('old', '{size}', {reps}, {SKIP_AFTER_S});"]
        prev = size
    return out


PAIRV = sorted({v for o in ORGS3 for v in SELV[o]})
PAIRS = [(o, s) for o in ORGS3 for s in SUBMITTED[o]]


def pair_checks():
    """for every viewer: over every (brokerage, submitter) pair, the set form and can_review_submission_of agree (no pair differs)"""
    vals = ', '.join(f"(pg_temp.s('{o}'), pg_temp.s('{sb}'))" for o, sb in PAIRS)
    out = ("  -- the set form against the predicate, pair by pair\n"
           f"  SELECT string_agg(format('(%L::uuid, %L::uuid)', p.o, p.u), ', ') INTO x FROM (VALUES {vals}) p(o, u);\n"
           f"  y := 'SELECT to_jsonb(count(*)) FROM (VALUES ' || x || ') AS p(organization_id, submitted_by) WHERE {PRED}(organization_id, submitted_by) IS DISTINCT FROM {in_sets('submitted_by')}';\n")
    for v in PAIRV:
        out += f"  x := pg_temp.p2_as('{v}', 'authenticated', y, 'val', NULL);\n" + P(f'SP_{v}', "x = '0'", 'x')
    return out


def k_phases():
    out = [('SETUP', "  -- groups through P1's functions (as P1's harness sets them up)\n" + SETUP)] + [(f, truth_og(f)) for f in OG_FAMS] + [('SP', pair_checks())]
    for size, (_, reps) in SIZES.items():
        out.append((f'K{size}', f"  PERFORM pg_temp.k_run('new', '{size}', {reps}, {COST_SKIP_S if size == '100x' else SKIP_AFTER_S});\n"
                                "  x := pg_temp.run((SELECT v FROM pg_temp.t_sql WHERE k = 'set'));\n" + P(f'K{size}_set_applied', "x = 'ok'", 'x')
                    + f"  PERFORM pg_temp.k_run('set', '{size}', {reps}, {SKIP_AFTER_S});\n"))
    return out


def names_in(text):
    """the check names a text records, read from the text itself: rec() names one, cells() one per key of its universe"""
    out = []
    for m in re.finditer(r"PERFORM pg_temp\.(?:rec\('(\w+)', |cells\('(\w+)', x, ARRAY\[(.*?)\]::text\[\], )", text):
        out += [m.group(1)] if m.group(1) else [f'{m.group(2)}_{u}' for u in re.findall(r"'(\w+)'", m.group(3))]
    return out


_NAMES = {}


def check_names(fams=None, call=None):
    """every check a unit records: all families (None), or SETUP and the given ones; call k has its own phases"""
    key = (call == 'k', None if fams is None else tuple(fams))
    if key not in _NAMES:
        _NAMES[key] = [n for f, t in (k_phases() if call == 'k' else phases()) if f == 'SETUP' or fams is None or f in fams for n in names_in(t)]
    return _NAMES[key]


# ------------------------------------------------------------------ mutations
def split_upd(text):
    i = text.index('  WITH CHECK (')
    return text[:i], text[i:]


def mutations():
    """name -> (extra statements after P2, rollback text, checks that must go red, why, live SQL)"""
    U_NEW, C_NEW = split_upd(UPD_NEW)
    U_OLD, C_OLD = split_upd(UPD_OLD)
    roles_gone, n = re.subn(r"\(organization_id IN \(\n\s+SELECT reviewer_(using|check)\.organization_id.*?\(reviewer_\1\.license_status\)::text\)\)\)\)",
                            '(true)', UPD_NEW, flags=re.S)
    assert n == 2 and roles_gone.count('(') == roles_gone.count(')'), n
    fnm = lambda n, body: fstmt(NEW[n][0], body)
    live_md5 = lambda n, body: f"{fnmd5(n)} = {lit(md5(body))}"
    wrong_sub = edit(NEW['set_submission_checklist_reviewer_check'][1], f'{PRED}(v_row.organization_id, v_row.submitted_by)',
                     f'{PRED}(v_row.organization_id, v_uid)', 'M_tick_wrong_submitter')
    # the likely wrong build of ruling q40: the own-submission case put beside the role list instead of inside the predicate
    own_any, n = re.subn(r"(\(organization_id IN \(\n\s+SELECT reviewer_(using|check)\.organization_id.*?\(reviewer_\2\.license_status\)::text\)\)\)\))",
                         r'((submitted_by = (SELECT auth.uid())) OR \1)', UPD_NEW, flags=re.S)
    assert n == 2 and own_any.count('(') == own_any.count(')'), n
    p1 = G1.mutations()
    out = {
        'M_sel_orgwide': ([SEL_OLD], ROLLBACK, ['SEL_OG_BA_S_OG_SB', 'SEL_OG_BN_S_OG_SA', 'SEL_OG_BC_A_OG_SN', 'G_select_predicate'],
                          'the list reverted to the brokerage-wide check: every broker reads every deal', f"{polq('select')} !~ {lit(OF)}"),
        'M_upd_orgwide': ([UPD_OLD], ROLLBACK, ['UPD_OG_BA_S_OG_SB', 'UPD_OG_BB_S_OG_SA', 'WCX_OG_BA_SB', 'G_update_using_predicate'],
                          'approve / reject reverted to the brokerage-wide check', f"{polq('update')} !~ {lit(OF)} AND {polq('update', 'with_check')} !~ {lit(OF)}"),
        'M_upd_using_orgwide': ([U_OLD + C_NEW], ROLLBACK, ['UPD_OG_BA_S_OG_SA', 'UPD_OG_BB_S_OG_SB', 'G_update_using_predicate'],
                                'only USING reverted: another group\'s row passes USING and the check refuses the whole statement',
                                f"{polq('update')} !~ {lit(OF)} AND {polq('update', 'with_check')} ~ {lit(OF)}"),
        'M_upd_check_orgwide': ([U_NEW + C_OLD], ROLLBACK, ['WCX_OG_BA_SB', 'WCX_OG_BN_SB', 'G_update_check_predicate'],
                                'only WITH CHECK reverted: a row may be approved into another group\'s submitter', f"{polq('update')} ~ {lit(OF)} AND {polq('update', 'with_check')} !~ {lit(OF)}"),
        'M_upd_roles_replaced': ([roles_gone], ROLLBACK, ['UPD_OG_IT_S_OG_SA', 'UPD_OG_IT_S_OG_SN', 'G_update_roles_kept'],
                                 'the role list replaced by the predicate: IT admins gain approve / reject (ruling 4)',
                                 f"{polq('update')} !~ 'reviewer_using' AND {polq('update')} ~ {lit(OF)}"),
        'M_select_to_public': (['ALTER POLICY transaction_submissions_select_public ON public.transaction_submissions TO public;\n'], ROLLBACK,
                               ['A_anon_select', 'G_polset_transaction_submissions'], 'the anon-safe handling dropped: anon evaluates the predicate it cannot execute',
                               f"(SELECT p.roles::text FROM pg_catalog.pg_policies p WHERE p.schemaname = 'public' AND p.policyname = 'transaction_submissions_select_public') = '{{public}}'"),
        'M_att_orgwide': ([ATT_OLD], ROLLBACK, ['ATT_OG_BA_T_OG_SB', 'ATT_OG_BN_T_OG_SA', 'G_att_predicate'],
                          'attempts reverted to the brokerage-wide check', f"{polq('attempts')} !~ {lit(OF)}"),
        'M_att_report_arm_dropped': ([edit(ATT_NEW, REPORT_ARM, '', 'M_att_report_arm_dropped')], ROLLBACK, ['G_att_report_arm'],
                                     'the internal report-access arm dropped (no runtime persona: catalog only)', f"{polq('attempts')} !~ 'report_my_access'"),
        'M_trg_orgwide': ([fstmt(*OLD['guard_status_history_append_only'])], ROLLBACK, ['TRX_OG_BN_SA', 'TRX_OG_BA_SB', 'G_body_guard_status_history_append_only'],
                          'the review-field gate reverted: a broker writes review fields on another group\'s deal',
                          live_md5('guard_status_history_append_only', OLD['guard_status_history_append_only'][1])),
        'M_own_dropped': (p1['M_own_arm_dropped'][0], ROLLBACK, ['UPD_OG_BN_S_OG_BN', 'UPD_OG_BC_S_OG_BC', 'WCK_OG_BN', 'TRG_OG_BN']
                          + [f'FN_{f}_OG_BN_BN' for f in FNS], 'P1\'s own-submission arm dropped: a broker in no group cannot approve his own deal', p1['M_own_arm_dropped'][4]),
        'M_own_ungated': (p1['M_own_arm_ungated'][0], ROLLBACK, ['TRG_OG_AG'] + [f'FN_{f}_OG_SA_SA' for f in FNS],
                          'P1\'s own-submission arm outside the role gate: an agent reviews his own deal', p1['M_own_arm_ungated'][4]),
        'M_upd_own_any_role': ([own_any], ROLLBACK, ['WCK_OG_IT', 'UPD_OG_IT_S_OG_IT'],
                               'the own case beside the role list: an IT admin approves his own deal', f"{polq('update')} ~ 'OR \\(organization_id IN'"),
        'M_rb_keeps_select': ([], rollback(edit(RB_STMTS, SEL_OLD, '', 'M_rb_keeps_select')), ['RB_select_restored'],
                              'the rollback leaves the narrowed list in place', 'true'),
        'M_tick_wrong_submitter': ([fnm('set_submission_checklist_reviewer_check', wrong_sub)], ROLLBACK,
                                   ['FN_tick_OG_BA_SB', 'FN_tick_OG_BB_SA', 'G_body_set_submission_checklist_reviewer_check'],
                                   'the tick passes the caller as the submitter: a group broker ticks every deal',
                                   live_md5('set_submission_checklist_reviewer_check', wrong_sub)),
    }
    for f, n in FNS.items():
        out[f'M_{f}_orgwide'] = ([fstmt(*OLD[n])], ROLLBACK, [f'FN_{f}_OG_BA_SB', f'FN_{f}_OG_BN_SA', f'FN_{f}_OG_BC_S2', f'G_body_{n}'],
                                 f'{n} reverted to the brokerage-wide check', live_md5(n, OLD[n][1]))
    return out


CALLS = {  # call -> (mutation units after clean, expected seconds, file)
    's0': (['M_sel_orgwide'], 'at most 13 (projected)', 'harness-4293p2-s0-structure.sql'),
    'c1': (['M_upd_orgwide', 'M_upd_using_orgwide', 'M_upd_check_orgwide', 'M_upd_roles_replaced'],
           'at most 13 (projected)', 'harness-4293p2-controls-1.sql'),
    'c2': (['M_select_to_public', 'M_att_orgwide', 'M_att_report_arm_dropped', 'M_trg_orgwide'], 'at most 13 (projected)', 'harness-4293p2-controls-2.sql'),
    'c3': (['M_tick_orgwide', 'M_tick_wrong_submitter', 'M_add_orgwide', 'M_rm_orgwide'], 'at most 13 (projected)', 'harness-4293p2-controls-3.sql'),
    'c4': (['M_rs_orgwide', 'M_rb_keeps_select', 'M_own_dropped', 'M_own_ungated', 'M_upd_own_any_role'], 'at most 17 (projected)', 'harness-4293p2-controls-4.sql'),
    'k': ([], 'about 11 (projected)', 'harness-4293p2-cost.sql'),
}


def head(call):
    units = ', '.join(u for u, _ in units_of(call))
    return (f"-- (generated by {REL}/gen_p2.py; do not hand-edit). Many statements sent as one call (one transaction). Ends in RAISE: nothing persists.\n"
            "-- A call that answers HTTP 200 COMMITTED: stop and report.\n"
            f"-- BACKLOG-4293 P2 controls, call {call} (send order s0, c1, c2, c3, c4, k; stop unless s0 is OK). Expected {CALLS[call][1]} s.\n"
            f"-- Needs: {G1.PREV} APPLIED, {P1V} and {V} NOT applied. Test database only, never production.\n"
            f"-- Units: {units}. Migration {V} md5 {MIG_MD5} on {P1V} md5 {G1.MIG_MD5}.\n"
            f"-- Answer: ERROR P0001 {MARK} <json>; read it with: python3 -I {REL}/gen_p2.py judge <saved answers> [call]\n"
            f"SET LOCAL statement_timeout = '{TIMEOUT}';\n"
            "SET LOCAL lock_timeout = '3s';\n"
            "SET LOCAL idle_in_transaction_session_timeout = '60s';\n"
            "CREATE TEMP TABLE t_probe (k text PRIMARY KEY, v numeric) ON COMMIT DROP;\n"
            "INSERT INTO pg_temp.t_probe (k, v) VALUES ('t_start', extract(epoch FROM clock_timestamp()));\n")


def checks_fn(body):
    return ("CREATE FUNCTION pg_temp.checks(rbkey text, fams text[]) RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
            "DECLARE r jsonb; x text; ms jsonb := '{}'; t0 timestamptz := clock_timestamp(); t1 timestamptz;\n"
            "BEGIN\n" + body + "  RETURN ms;\nEND $h$;\n")


def unit_fn(u, extra_key, live, rbkey, named, fams):
    m = "(SELECT v FROM pg_temp.t_sql WHERE k = 'm1') || (SELECT v FROM pg_temp.t_sql WHERE k = 'l1') || (SELECT v FROM pg_temp.t_sql WHERE k = 'm2')"
    m += f" || (SELECT v FROM pg_temp.t_sql WHERE k = '{extra_key}')" if extra_key else ''
    fams = 'NULL::text[]' if fams is None else qarr(fams)
    return (f"CREATE FUNCTION pg_temp.u_{u.lower()}() RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
            "DECLARE res jsonb := '{}'; applied text; ok boolean; ms jsonb; t0 timestamptz := clock_timestamp(); ap numeric;\n"
            "BEGIN\n"
            f"  applied := pg_temp.run({m});\n"
            "  ap := round(extract(epoch FROM clock_timestamp() - t0) * 1000, 1);\n"
            "  res := res || jsonb_build_object('T_applied', pg_temp.pass(applied = 'ok', applied));\n"
            "  IF applied <> 'ok' THEN RETURN res; END IF;\n"
            f"  EXECUTE {lit('SELECT ' + live)} INTO ok;\n"
            "  res := res || jsonb_build_object('T_live', pg_temp.pass(ok, 'the mutation is not in place'));\n"
            f"  ms := pg_temp.checks({lit(rbkey)}, {fams});\n"
            "  -- compact answer: the count, the failing checks (first 40, and counted by kind), the named ones, the phase times\n"
            "  RETURN res || jsonb_build_object('n', (SELECT count(*) FROM pg_temp.t_res),\n"
            "    'nfail', (SELECT count(*) FROM pg_temp.t_res e WHERE e.v <> 'PASS'),\n"
            "    'fail_by', coalesce((SELECT jsonb_object_agg(f.p, f.n) FROM (SELECT split_part(e.k, '_', 1) AS p, count(*) AS n FROM pg_temp.t_res e\n"
            "                          WHERE e.v <> 'PASS' GROUP BY 1) f), '{}'::jsonb),\n"
            "    'fail', coalesce((SELECT jsonb_object_agg(f.k, f.v) FROM (SELECT e.k, e.v FROM pg_temp.t_res e\n"
            "                       WHERE e.v <> 'PASS' ORDER BY e.k LIMIT 40) f), '{}'::jsonb),\n"
            f"    'named', coalesce((SELECT jsonb_object_agg(e.k, e.v) FROM pg_temp.t_res e WHERE e.k = ANY ({qarr(named)})), '{{}}'::jsonb),\n"
            "    'ms', jsonb_build_object('apply', ap) || ms,\n"
            "    'cost', (SELECT jsonb_object_agg(b.k, b.v::jsonb) FROM pg_temp.t_base b WHERE b.k LIKE 'K|%'));\n"
            "END $h$;\n")


def main_block(call, units, pre=None):
    out = [f"DO $g4293p2{call}$",
           "DECLARE res jsonb := '{}'; um jsonb := '{}'; meta jsonb; main_err text; fin text; started numeric; t0 timestamptz;",
           "BEGIN",
           "  SELECT v INTO started FROM pg_temp.t_probe WHERE k = 't_start';",
           f"  meta := jsonb_build_object('call', '{call}', 'migration_md5', '{MIG_MD5}', 'p1_md5', '{G1.MIG_MD5}', 'rollback_md5', '{md5(ROLLBACK)}',",
           "    'can_review_md5', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public.can_review_submission(uuid)')),",
           "    'anon_select_priv', pg_temp.base('anon_select_priv'), 'anon_update_priv', pg_temp.base('anon_update_priv'),",
           "    'n_submissions', pg_temp.base('n_submissions'),",
           "    'baseline_ms', round(((SELECT v FROM pg_temp.t_probe WHERE k = 't_b1') - (SELECT v FROM pg_temp.t_probe WHERE k = 't_fx1')) * 1000, 2),",
           "    'fixture_ms', round(((SELECT v FROM pg_temp.t_probe WHERE k = 't_fx1') - (SELECT v FROM pg_temp.t_probe WHERE k = 't_fx0')) * 1000, 2));"]
    for u in units:
        out += [f"  -- unit {u}",
                f"  IF extract(epoch FROM clock_timestamp()) - started > {SKIP_AFTER_S} THEN",
                f"    res := res || jsonb_build_object('{u}', 'SKIPPED: the call has run ' || round(extract(epoch FROM clock_timestamp()) - started, 1) || ' s');",
                "  ELSE",
                *(pre or {}).get(u, []),
                "    t0 := clock_timestamp();",
                "    BEGIN",
                *([] if u.startswith(('clean', 'cost')) or u == 'set_same' else [f"      RAISE NOTICE 'MUTATION APPLIED {u}';"]),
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
            f"END\n$g4293p2{call}$;\n"]
    return '\n'.join(out)


def call_text(call):
    muts = mutations()
    cost = call == 'k'
    units = [u for u, _ in units_of(call)]
    store = {'m1': (G1.MIGRATION, '$m$'), 'l1': (P1_LEDGER, '$m$'), 'm2': (MIGRATION, '$m$'), 'rb': (ROLLBACK, '$r$')}
    store.update({k: (v, '$m$') for k, v in ISO.items()})
    if cost:
        store['set'] = (SET_SQL, '$m$')
    fns = ''
    for u, fams in units_of(call):
        if u not in muts:
            fns += unit_fn(u, 'set', SET_LIVE, 'rb', [], fams) if u == 'set_same' else unit_fn(u, None, 'true', 'rb', [], fams)
            continue
        extra, rbt, red, _, live = muts[u]
        rbkey = 'rb'
        if rbt != ROLLBACK:
            rbkey = 'rb:' + u
            store[rbkey] = (rbt, '$r$')
        ek = None
        if extra:
            ek = 'x:' + u
            store[ek] = (''.join(extra), '$m$')
        fns += unit_fn(u, ek, live, rbkey, red, fams)
    rows = [f"('{k}', {arr(statements(v), tag)})" for k, (v, tag) in store.items()]
    sql = ("CREATE TEMP TABLE t_sql (k text PRIMARY KEY, v text[]) ON COMMIT DROP;\n"
           "INSERT INTO pg_temp.t_sql (k, v) VALUES\n" + ',\n'.join(rows) + ";\n")
    fx = ("INSERT INTO pg_temp.t_probe (k, v) VALUES ('t_fx0', extract(epoch FROM clock_timestamp()));\n" + G1.fixtures() + fixtures2()
          + "INSERT INTO pg_temp.t_probe (k, v) VALUES ('t_fx1', extract(epoch FROM clock_timestamp()));\n")
    if cost:
        pre = ''
        body = check_body(k_phases())
    else:
        pre = baseline_block()
        body = check_body()
    pre += "INSERT INTO pg_temp.t_probe (k, v) VALUES ('t_b1', extract(epoch FROM clock_timestamp()));\n"
    if cost:   # p2_explain (it reads the kit's table as the API role) is replaced; the other files keep it, uncalled
        a = HELPERS2.index('-- p2_explain:')
        helpers = HELPERS2[:a] + K_HELPERS + HELPERS2[HELPERS2.index('-- the catalog facts the rollback must restore', a):]
        fn = checks_fn(body).replace('DECLARE r jsonb; x text; ', 'DECLARE r jsonb; x text; y text; ')
        return head(call) + G1.HELPERS + helpers + sql + fx + pre + fn + fns + main_block(call, units, k_pre())
    return head(call) + G1.HELPERS + HELPERS2 + sql + fx + pre + checks_fn(body) + fns + main_block(call, units)


HFILES = {c: f'{REL}/{CALLS[c][2]}' for c in CALLS}


def all_files():
    out = {MIG: MIGRATION, APPLY_P: APPLY, RB_P: ROLLBACK}
    for c in CALLS:
        out[HFILES[c]] = call_text(c)
    return out


# ================================================================================================ static rules
NEVER = G1.NEVER
FN_RE = G1.FN_RE


def migration_problems(mig):
    bad = []
    if not (RANGE[0] <= V <= RANGE[1]):
        bad.append(f'migration: version {V} outside the reserved range {RANGE}')
    body = re.sub(r'--[^\n]*', '', mig)
    for w in NEVER:
        if w in body:
            bad.append(f'migration: names {w} (pinned elsewhere: wrap, never edit)')
    created = FN_RE.findall(mig)
    if sorted(created) != sorted(s.split('(')[0] for s in SIGS.values()) or len(set(created)) != len(created):
        bad.append(f'migration: creates {created}, declared {list(SIGS)}')
    for n in SRC:
        want = fstmt(*NEW[n])
        if want not in mig:
            bad.append(f'migration: {n} is not its last definition with exactly the declared edits')
        i = mig.find(f'CREATE OR REPLACE FUNCTION public.{n}(')
        if i >= 0:
            s = mig[i:mig.index('\n$fn$;\n', i)]
            if s.count('can_review_submission_of(') != 1 or 'public.can_review_submission(' in s:
                bad.append(f'migration: {n}: the gate is not exactly one call of the predicate')
            if s[:s.index('$fn$')] != NEW[n][0] + 'AS ':
                bad.append(f'migration: {n}: header (mode, search_path, arguments) changed')
    for k, (old, new) in POLS.items():
        if new not in mig:
            bad.append(f'migration: the {k} policy is not the declared text')
    alters = re.findall(r'^ALTER POLICY [^\n]*', mig, re.M)
    if len(alters) != 3 or any(' TO ' in a for a in alters):
        bad.append(f'migration: ALTER POLICY lines are not the three expression changes: {alters}')
    upd = mig[mig.find('ALTER POLICY transaction_submissions_update_public'):]
    upd = upd[:upd.find('\n  );\n') + 6] if upd else ''
    if upd.count(f'{PRED}(organization_id, submitted_by)') != 2:
        bad.append('migration: update policy: the predicate is not ANDed into both reviewer arms')
    if upd.count("ARRAY['broker'::character varying, 'admin'::character varying]") != 2 or 'it_admin' in upd:
        bad.append('migration: update policy: the broker / admin role list is not kept in both arms (IT admins must not approve)')
    att = mig[mig.find('ALTER POLICY submission_attempts_select'):]
    if REPORT_ARM not in att[:att.find('\n  );\n') + 6]:
        bad.append('migration: attempts policy: the report-access arm is not a separate OR')
    for w in ('CREATE POLICY', 'DROP ', 'GRANT ', 'REVOKE ', 'INSERT INTO', 'UPDATE public.', 'DELETE FROM', 'TRUNCATE ', 'CREATE TABLE', 'CREATE TRIGGER',
              'DISABLE ROW LEVEL SECURITY'):
        outside = re.sub(r'\$fn\$.*?\$fn\$', '', body, flags=re.S)
        if w in outside:
            bad.append(f'migration: {w.strip()} outside a function body (P2 changes three policy expressions and five bodies only)')
    if "SET LOCAL lock_timeout = '3s';" not in mig:
        bad.append('migration: no lock_timeout')
    try:
        last_fn = body.rindex('\n$fn$;\n')
        if not (body.index('$pre4293p2$;') < body.index('CREATE OR REPLACE FUNCTION') and last_fn < body.index('ALTER POLICY') < body.index('DO $post4293p2$')):
            bad.append('migration: order is not pre-check, functions, policies (last), post-check')
    except ValueError:
        bad.append('migration: a section is missing')
    if f"'ledger {P1V} present'" not in mig:
        bad.append(f'migration: the pre-check does not require {P1V}')
    for k, v in G1.PINNED.items():
        if mig.count(lit(v)) < 2:
            bad.append(f'migration: {k} not pinned in both the pre-check and the post-check')
    return bad


def rollback_problems(rb):
    bad = []
    for n in SRC:
        if fstmt(*OLD[n]) not in rb:
            bad.append(f'rollback: does not restore {n} verbatim')
    for k, (old, _) in POLS.items():
        if old not in rb:
            bad.append(f'rollback: does not restore the {k} policy verbatim')
    if 'can_review_submission_of(' in re.sub(r'\(\'[^\n]*', '', re.sub(r'DO \$\w+\$.*?\$\w+\$;', '', rb, flags=re.S)):
        bad.append('rollback: names the predicate outside its checks')
    if f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';" not in rb:
        bad.append('rollback: no ledger delete')
    if 'CASCADE' in re.sub(r'--[^\n]*', '', rb) or 'DROP ' in re.sub(r'--[^\n]*', '', rb):
        bad.append('rollback: DROP or CASCADE (P2 created nothing to drop)')
    return bad


TABLE_RE = G1.TABLE_RE
ALLOWED_WRITES = G1.ALLOWED_WRITES | {'public.transaction_submissions', 'public.submission_checklists', 'public.submission_checklist_items',
                                      'public.submission_attempts', 'public.organization_plans'}


def role_problems(o, call):
    """while a helper runs as an API role it may not touch the kit: the role has no privilege on the temporary tables, and a
    pg_temp function it calls would run with its rights too (the 42501 of 2026-12-24). A helper nobody calls is not a finding."""
    bad = []
    for m in re.finditer(r'CREATE FUNCTION pg_temp\.(\w+)\(.*?\$h\$(.*?)\$h\$;', o, re.S):
        name, body = m.group(1), re.sub(r'--[^\n]*', '', m.group(2))
        if o.count(f'pg_temp.{name}(') < 2:
            continue
        for r in re.finditer(r"SET LOCAL ROLE\b.*?(?=RESET ROLE|RAISE EXCEPTION|EXCEPTION\s+WHEN|\Z)", body, re.S):
            hit = re.search(r"pg_temp\.\w+|\bt_(?:fx|sql|base|res|probe)\b", r.group(0))
            if hit:
                bad.append(f'{call}: pg_temp.{name} touches {hit.group(0)} while it runs as an API role')
    # a query handed to a probe is text for the API role: pg_temp may appear only in the text p2_as runs after RESET ROLE
    for t in re.findall(r"'((?:[^']|'')*)'", re.sub(r'--[^\n]*', '', o[o.rfind('CREATE FUNCTION pg_temp.checks('):])):
        if 'pg_temp.' in t and t.replace("''", "'") != UPD_POST:
            bad.append(f'{call}: a query text names pg_temp: {t[:60]}')
    return bad


def set_problems(sql):
    """the repo's rules for new functions, on the set form"""
    bad = []
    for n in SETF:
        i = sql.find(f'CREATE OR REPLACE FUNCTION public.{n}()')
        t = sql[i:sql.find('CREATE OR REPLACE FUNCTION', i + 10) if sql.find('CREATE OR REPLACE FUNCTION', i + 10) > 0 else sql.find('ALTER POLICY')]
        for need in ('STABLE SECURITY DEFINER', "SET search_path = ''", '(SELECT auth.uid())', 'public.can_review_submission(',
                     f'REVOKE ALL ON FUNCTION public.{n}() FROM PUBLIC, anon, authenticated, service_role;\nGRANT EXECUTE ON FUNCTION public.{n}() TO authenticated;\n'):
            if i < 0 or need not in t:
                bad.append(f'set form: {n} lacks {need[:60]}')
    if [l for l in sql.split('\n') if l.startswith('GRANT ') and not l.endswith(' TO authenticated;')] or sql.count('ALTER POLICY') != 3 or ' TO public' in sql:
        bad.append('set form: a grant or a policy role beyond the three expressions')
    return bad


def harness_one(text, call):
    bad = []
    o = G1.own(text)
    bad += role_problems(o, call)
    if call == 'k' and text.count(f"('set', {arr(statements(SET_SQL), '$m$')})") != 1:
        bad.append('k: the stored set form is not the generated one')
    for p in G1.FORBIDDEN:
        if re.search(p, o, re.I):
            bad.append(f'{call}: forbidden: {p}')
    if re.search(r'\bCOMMIT\b', re.sub(r'ON COMMIT DROP', '', re.sub(r'--[^\n]*', '', o))):
        bad.append(f'{call}: COMMIT')
    end = f"  RAISE EXCEPTION '{MARK} %', fin;\nEND\n$g4293p2{call}$;"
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
    if re.search(r'\b(CREATE|ALTER|DROP)\s+(OR\s+REPLACE\s+)?(FUNCTION|TABLE|POLICY|INDEX)\s+public\.', o, re.I) or re.search(r'\b(CREATE|ALTER|DROP)\s+POLICY\b', o, re.I):
        bad.append(f'{call}: DDL on a public object in the call text (only the stored statements may)')
    if re.search(r"set_config\(\s*'session_replication_role'", o, re.I):
        bad.append(f'{call}: session_replication_role set by set_config()')
    for fm in re.finditer(r'CREATE FUNCTION pg_temp\.(\w+)\((.*?)\$h\$(.*?)\$h\$;', o, re.S):
        if 'session_replication_role' in fm.group(3):
            bad.append(f'{call}: pg_temp.{fm.group(1)} sets session_replication_role inside a function')
        if 'LANGUAGE sql' in fm.group(2) and re.search(r'organization_group|can_review_submission_of|_org_group_', fm.group(3)):
            bad.append(f'{call}: LANGUAGE sql helper pg_temp.{fm.group(1)} names an object a migration adds later in the call')
    for k, t in (('m1', G1.MIGRATION), ('m2', MIGRATION)):
        if text.count(f"('{k}', {arr(statements(t), '$m$')})") != 1:
            bad.append(f'{call}: the stored {k} is not the committed migration')
    if text.count(f"('rb', {arr(statements(ROLLBACK), '$r$')})") != 1:
        bad.append(f'{call}: the stored rollback is not the committed one')
    fx = o[o.index('DO $fx$'):o.index('$fx$;')] if 'DO $fx$' in o else ''
    fx2 = o[o.index('DO $fx2$'):o.index('$fx2$;')] if 'DO $fx2$' in o else ''
    if f'NOT {G1.ledger(P1V)}' not in fx or G1.ledger(G1.PREV) not in fx or f'NOT {G1.ledger(V)}' not in fx2:
        bad.append(f'{call}: the fixture does not refuse unless {G1.PREV} is applied and {P1V}, {V} are not')
    lost = [k for k, (o_, s_, sk) in ATTEMPTS.items() if f"(pg_temp.f('{k}'), pg_temp.f('{sk}'), " not in fx2]
    if lost:
        bad.append(f'{call}: attempts not inserted under the id of their key (the probe would never see them): {lost[:3]}')
    if f'precondition {G1.Q30} (BACKLOG-4276 q30) in the ledger' not in fx or G1.ledger(G1.Q30) not in fx:
        bad.append(f'{call}: the fixture does not refuse unless {G1.Q30} (q30) is in the ledger')
    for u in re.findall(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}', o):
        if u != '00000000-0000-0000-0000-000000000000':
            bad.append(f'{call}: a UUID literal other than the all-zero one: {u}')
    if re.search(r'@(?!example\.test)[a-z0-9.-]+\.[a-z]{2,}', o, re.I):
        bad.append(f'{call}: an email address outside example.test')
    return bad


def static_problems(files):
    bad = migration_problems(files[MIG]) + rollback_problems(files[RB_P])
    if files[APPLY_P] != APPLY:
        bad.append('apply: not the migration text plus its ledger row')
    for c in CALLS:
        bad += harness_one(files[HFILES[c]], c)
    bad += set_problems(SET_SQL)
    names, cnames = check_names(), check_names(call='k')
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
        unrun = [k for k in red if k in names and k not in check_names(unit_families(red))]
        if unrun:
            bad.append(f'{u}: its probe families do not run {unrun}')
    if len(set(names)) != len(names) or len(set(cnames)) != len(cnames):
        bad.append('duplicate check names')
    return bad


# ================================================================================================ judge
extract = lambda text: G1.extract(text, MARK)


def kinds(r):
    """the failing checks of a unit by kind, e.g. 'ATT 54, B 17' (from the names shown when the answer has no counts)"""
    by = r.get('fail_by')
    if by is None:
        shown = [k.split('_')[0] for k in (r.get('fail') or {})]
        return f'of the {len(shown)} shown: ' + ', '.join(f'{k} {shown.count(k)}' for k in sorted(set(shown)))
    return ', '.join(f'{k} {v}' for k, v in sorted(by.items())) or 'none'


def cost_verdict(vals):
    """problems and lines of the measured cells K|form|size|viewer. A problem: a cell not measured, a wrong number of rows,
    rows not all judged, growth beyond linear, or the set form dearer than today. The migration as written gets a B1 line
    (OVER / within): it is the number the decision needs, not a defect of the kit."""
    probs, lines = [], []
    off = {k: v for k, v in vals.items() if v.get('ok') is not True}
    if off:
        errs = sorted({str(v.get('err')) for v in off.values()})
        probs.append(f'cost: {len(off)} of {len(vals)} measured cells failed: ' + ' / '.join(errs))
    keys = [f'K|{f}|{z}|{v}' for f in ('old', 'new', 'set') for z in SIZES for v in COSTV]
    lost = [k for k in keys if k not in vals]
    if lost:
        probs.append(f'cost: {len(lost)} of {len(keys)} cells missing: {lost[:3]}')
    if off or lost:
        return probs, lines
    ok_rows = sum(1 for k in FX_OG if ROWS[k][2] != 'uploading')
    for k in keys:
        _, f, z, v = k.split('|')
        c, n = vals[k], want_rows(f, z, v)
        judged = ok_rows + size_rows(z) - len(FX_OG)
        if c['rows'] != n:
            probs.append(f'cost: {k} returned {c["rows"]} rows, want {n}')
        if c['read_rows'] < judged:
            probs.append(f'cost: {k} read {c["read_rows"]} rows, fewer than the {judged} deals of the list')
    for v in COSTV:
        g = lambda f, z, x: float(vals[f'K|{f}|{z}|{v}'][x])
        for f in ('new', 'set'):
            if not g(f, '100x', 'hits') < LINEAR_MAX * g(f, '10x', 'hits'):
                probs.append(f'cost: {f} as {v} grows faster than linear: hits {g(f, "10x", "hits"):.0f} -> {g(f, "100x", "hits"):.0f} (limit x{LINEAR_MAX})')
        if g('set', '100x', 'exec_ms') > g('old', '100x', 'exec_ms') + SET_MS:
            probs.append(f'cost: the set form as {v} takes {g("set", "100x", "exec_ms"):.1f} ms at 100x, today {g("old", "100x", "exec_ms"):.1f} (limit +{SET_MS} ms)')
        for z in SIZES:
            n = ok_rows + size_rows(z) - len(FX_OG)
            lines.append(f'cost {v} {z} ({n} deals): ' + '; '.join(f'{f} {g(f, z, "exec_ms"):.2f} ms = {g(f, z, "exec_ms") / n:.4f} a deal, hits {g(f, z, "hits"):.0f}' for f in ('old', 'new', 'set')))
        n = ok_rows + size_rows('100x') - len(FX_OG)
        o, w = g('old', '100x', 'exec_ms'), g('new', '100x', 'exec_ms')
        lines.append(f'B1 {v}: the migration as written costs {w / n:.4f} ms a deal, today {o / n:.4f}: x{w / max(o, 0.001):.1f}, {"OVER" if w > B1_MAX * o else "within"} the x{B1_MAX} line')
    return probs, lines


def judge(text, want=None, green_ok=False):
    muts = mutations()
    got, probs = extract(text)
    lines = []
    for c in ([want] if want else list(CALLS)):
        a = got.get(c)
        if a is None:
            probs.append(f'{c}: no answer')
            continue
        meta = a.get('meta') or {}
        if meta.get('migration_md5') != MIG_MD5 or meta.get('p1_md5') != G1.MIG_MD5:
            probs.append(f'{c}: answered for migration md5 {meta.get("migration_md5")} / {meta.get("p1_md5")}, not {MIG_MD5} / {G1.MIG_MD5}')
        if meta.get('can_review_md5') != G1.PINNED['public.can_review_submission(uuid)']:
            probs.append(f'{c}: can_review_submission is not at the pinned body')
        if a.get('main_err'):
            probs.append(f'{c}: main block error: {a["main_err"]}')
        units = a.get('units') or {}
        todo = units_of(c)
        # a clean unit under another name (an answer of an earlier kit) is judged too, never passed over
        todo += [(u, 'other') for u in units if u.startswith(('clean', 'cost')) and u not in dict(todo)]
        for u, fams in todo:
            r = units.get(u)
            if not isinstance(r, dict):
                probs.append(f'{c}/{u}: {r if r is not None else "missing"}')
                continue
            for k in ('T_applied', 'T_live'):
                if r.get(k) != 'PASS':
                    probs.append(f'{c}/{u}: {k} {r.get(k)}')
            if u not in muts:
                want_n = r.get('n') if fams == 'other' else len(check_names(fams, c))
                if fams == 'other' or r.get('n') != want_n or r.get('nfail') != 0:
                    probs.append(f'{c}/{u}: {r.get("n")} checks (want {want_n}), {r.get("nfail")} not PASS'
                                 + f' ({kinds(r)}): ' + ', '.join(f'{k}={v}' for k, v in list((r.get('fail') or {}).items())[:12]))
                lines.append(f'{c}/{u}: {(r.get("n") or 0) - (r.get("nfail") or 0)}/{want_n} PASS' + (f'; ms {json.dumps(r["ms"])}' if r.get('ms') else ''))
            else:
                need = muts[u][2]
                named = r.get('named') or {}
                want_n = len(check_names(unit_families(need)))
                if r.get('n') != want_n:
                    probs.append(f'{c}/{u}: {r.get("n")} checks (want {want_n})')
                missing = [k for k in need if k not in named]
                green = [k for k in need if named.get(k) == 'PASS']
                if missing:
                    probs.append(f'{c}/{u}: named checks missing: {missing}')
                if green and not green_ok:
                    probs.append(f'{c}/{u}: the mutation stays green on {green}')
                other = {k: v for k, v in (r.get('fail_by') or {}).items() if k not in {x.split('_')[0] for x in need}}
                lines.append(f'{c}/{u}: red on {[k for k in need if k in named and named[k] != "PASS"]}' + (f'; also red, by kind: {json.dumps(other)}' if other else ''))
        if c == 'k':
            vals = {k: v for r in units.values() if isinstance(r, dict) for k, v in (r.get('cost') or {}).items()}
            p_, l_ = cost_verdict(vals)
            probs += p_
            lines += l_ + ([] if p_ else ['cost: measured'])
        if c == 'c2' and meta.get('anon_select_priv') == 'false':
            probs.append('c2: anon holds no SELECT on transaction_submissions: M_select_to_public cannot be told from clean (read A_anon_select)')
    return probs, lines


# ================================================================================================ selftest
def planted_cost(new_ms=0.6, set_ms=0.004, quad=False):
    """planted cells: linear, today 0.2 ms a deal"""
    out = {}
    for f, ms in (('old', 0.2), ('new', new_ms), ('set', set_ms)):
        for z in SIZES:
            for v in COSTV:
                n = size_rows(z)
                out[f'K|{f}|{z}|{v}'] = {'ok': True, 'exec_ms': round(1 + ms * n * (n / 220 if quad else 1), 3), 'hits': round(40 + 6 * n * (n / 220 if quad else 1)),
                                         'rows': want_rows(f, z, v), 'read_rows': n}
    return out


def planted():
    muts = mutations()
    out = {}
    for c, (us, _, _) in CALLS.items():
        units = {first: {'T_applied': 'PASS', 'T_live': 'PASS', 'n': len(check_names(fams, c)), 'nfail': 0, 'fail': {}, 'named': {},
                         'cost': planted_cost() if first == 'cost_100x' else None} for first, fams in units_of(c) if first not in muts}
        for u in us:
            units[u] = {'T_applied': 'PASS', 'T_live': 'PASS', 'n': len(check_names(unit_families(muts[u][2]))), 'nfail': len(muts[u][2]),
                        'fail': {k: 'FAIL: x' for k in muts[u][2]}, 'named': {k: 'FAIL: x' for k in muts[u][2]}}
        out[c] = {'meta': {'call': c, 'migration_md5': MIG_MD5, 'p1_md5': G1.MIG_MD5, 'can_review_md5': G1.PINNED['public.can_review_submission(uuid)'],
                           'anon_select_priv': 'true', 'total_s': 5}, 'main_err': None, 'units': units}
    return out


wrap = lambda answers: '\nkt-sql: HTTP 400\n'.join(f'ERROR: P0001: {MARK} ' + json.dumps(a) for a in answers.values())
mutate = G1.mutate


def static_plants():
    base = all_files()
    sub = lambda k, old, new: {**base, k: edit(base[k], old, new, 'plant')}
    h = HFILES['c1']
    tail = f"  RAISE EXCEPTION '{MARK} %', fin;"
    cut_ = base[h].rindex('CREATE FUNCTION pg_temp.checks(')
    at, ck = base[h][:cut_], base[h][cut_:]
    pred_check = f"        AND (NOT public.org_billing_service_off(organization_id))\n        AND {PRED}(organization_id, submitted_by))\n  );"
    return [
        ('the predicate missing from WITH CHECK', 'both reviewer arms', sub(MIG, pred_check, "        AND (NOT public.org_billing_service_off(organization_id)))\n  );")),
        ('IT admin added to the role list', 'role list is not kept', sub(MIG, "(ARRAY['broker'::character varying, 'admin'::character varying])::text[]))\n             AND public.member_status_grants_access((reviewer_using",
                                                                         "(ARRAY['broker'::character varying, 'admin'::character varying, 'it_admin'::character varying])::text[]))\n             AND public.member_status_grants_access((reviewer_using")),
        ('the select policy re-targeted TO public', 'ALTER POLICY lines', sub(MIG, 'ALTER POLICY transaction_submissions_select_public ON public.transaction_submissions\n',
                                                                            'ALTER POLICY transaction_submissions_select_public ON public.transaction_submissions TO public\n')),
        ('the report arm dropped', 'report-access arm', sub(MIG, REPORT_ARM, '')),
        ('a function body edited beyond the declared edits', 'exactly the declared edits', sub(MIG, "RAISE EXCEPTION 'checklist_removed' USING ERRCODE = '42501';", "RETURN NULL;")),
        ('a gate left brokerage-wide', 'exactly the declared edits', sub(MIG, f'NOT {PRED}(v_rm.organization_id, v_rm.submitted_by)', 'NOT public.can_review_submission(v_rm.organization_id)')),
        ('a pinned body redefined', 'pinned elsewhere', sub(MIG, 'SET LOCAL lock_timeout', 'CREATE OR REPLACE FUNCTION public.can_review_submission(p uuid) RETURNS boolean LANGUAGE sql AS $x$ SELECT true $x$;\nSET LOCAL lock_timeout')),
        ('a grant added', 'outside a function body', sub(MIG, 'SET LOCAL lock_timeout', 'GRANT EXECUTE ON FUNCTION public.can_review_submission_of(uuid, uuid) TO anon;\nSET LOCAL lock_timeout')),
        ('a policy before the functions', 'order is not', sub(MIG, '-- ============================================================================ functions\n',
                                                           '-- ============================================================================ functions\nALTER POLICY x ON public.y USING (true);\n')),
        ('rollback keeps a new body', 'does not restore restore_submission_checklist_at_review', sub(RB_P, fstmt(*OLD['restore_submission_checklist_at_review']), '')),
        ('rollback keeps the new update policy', 'does not restore the update policy', sub(RB_P, UPD_OLD, UPD_NEW)),
        ('rollback with a DROP', 'DROP or CASCADE', sub(RB_P, "SET LOCAL lock_timeout = '3s';", "SET LOCAL lock_timeout = '3s';\nDROP FUNCTION public.x();")),
        ('harness: a COMMIT', ': COMMIT', sub(h, tail, '  COMMIT;\n' + tail)),
        ('harness: pg_sleep', 'pg_sleep', sub(h, tail, '  PERFORM pg_sleep(1);\n' + tail)),
        ('harness: the answer RAISE made a NOTICE', 'unconditional answer RAISE', sub(h, tail, tail.replace('RAISE EXCEPTION', 'RAISE NOTICE'))),
        ('harness: a write outside the footprint', 'outside the footprint', sub(h, tail, '  INSERT INTO public.org_deals (organization_id) VALUES (NULL);\n' + tail)),
        ('harness: DDL in the call text', 'DDL on a public object', sub(h, tail, "  ALTER POLICY transaction_submissions_select_public ON public.transaction_submissions TO public;\n" + tail)),
        ('harness: a real-looking UUID', 'UUID literal', sub(h, tail, "  PERFORM '12345678-1234-1234-1234-123456789abc'::uuid;\n" + tail)),
        ('harness: an email outside example.test', 'email address', sub(h, tail, "  PERFORM 'someone@keepr.example.com';\n" + tail)),
        ('harness: the P2 fixture precondition dropped', 'fixture does not refuse', sub(h, f'    NOT {G1.ledger(V)}\n', '    true\n')),
        ('harness: the q30 precondition dropped', 'unless 20261229100000 (q30)', sub(h, f"    {G1.ledger(G1.Q30)}, NULL);\n", "    true, NULL);\n")),
        ('harness: an attempt inserted under a random id', 'under the id of their key', sub(h, "(pg_temp.f('T_OG_SA'), pg_temp.f('S_OG_SA'), ", "(gen_random_uuid(), pg_temp.f('S_OG_SA'), ")),
        ('harness: the cost probe reads the kit table as the API role', 'while it runs as an API role', sub(HFILES['k'], "|| q INTO j;", "|| pg_temp.k_list() INTO j;")),
        ('harness: a probe query that names pg_temp', 'a query text names pg_temp', {**base, h: at + ck.replace('SELECT coalesce(jsonb_agg(s.id)', 'SELECT pg_temp.keys(jsonb_agg(s.id)', 1)}),
        ('harness: the stored set form edited', 'stored set form', {**base, HFILES['k']: base[HFILES['k']].replace('AND g.archived_at IS NULL\n     AND public.can_review_submission(r.organization_id)', 'AND public.can_review_submission(r.organization_id)')}),
        ('harness: statement_timeout 120s', 'statement_timeout', sub(h, f"SET LOCAL statement_timeout = '{TIMEOUT}';", "SET LOCAL statement_timeout = '120s';")),
        ('harness: the stored P2 migration edited', 'stored m2', sub(h, "OR public.can_review_submission_of(organization_id, submitted_by));$m$", "OR true);$m$")),
    ]


def selftest(green_ok=False):
    names = check_names()
    muts = mutations()
    good = planted()
    J = lambda text, want=None: judge(text, want, green_ok)[0]
    first = CALLS['c1'][0][0]
    cases = [
        ('six good answers', good, None, False),
        ('only s0, judged as s0', {'s0': good['s0']}, 's0', False),
        ('s0 alone judged as all calls', {'s0': good['s0']}, None, True),
        ('another migration md5', mutate(good, ['c2', 'meta', 'migration_md5'], '0' * 32), None, True),
        ('another P1 md5', mutate(good, ['c3', 'meta', 'p1_md5'], '0' * 32), None, True),
        ('can_review_submission not at its pin', mutate(good, ['c1', 'meta', 'can_review_md5'], '0' * 32), None, True),
        ('a clean check red', mutate(mutate(good, ['c1', 'units', 'clean', 'nfail'], 1), ['c1', 'units', 'clean', 'fail'], {'SEL_OG_BA_S_OG_SA': 'FAIL: x'}), None, True),
        ('a clean check missing', mutate(good, ['s0', 'units', 'clean_groups', 'n'], 1), 's0', True),
        ('half of the clean matrix missing', mutate(good, ['s0', 'units', 'clean_zero'], KeyError), 's0', True),
        ('the set form differs in one cell', mutate(mutate(good, ['k', 'units', 'set_same', 'nfail'], 1), ['k', 'units', 'set_same', 'fail'], {'SP_BA': 'FAIL: 1'}), 'k', True),
        ('a cost cell not measured', mutate(good, ['k', 'units', 'cost_100x', 'cost', 'K|new|100x|BA'], {'ok': False, 'err': 'SKIPPED for time'}), 'k', True),
        ('a cost cell missing', mutate(good, ['k', 'units', 'cost_100x', 'cost', 'K|set|10x|AD'], KeyError), 'k', True),
        ('the set form returns another number of rows', mutate(good, ['k', 'units', 'cost_100x', 'cost', 'K|set|1x|BN', 'rows'], 99), 'k', True),
        ('the list did not read every deal', mutate(good, ['k', 'units', 'cost_100x', 'cost', 'K|new|100x|AD', 'read_rows'], 1000), 'k', True),
        ('quadratic growth', mutate(good, ['k', 'units', 'cost_100x', 'cost'], planted_cost(quad=True)), 'k', True),
        ('the set form dearer than today', mutate(good, ['k', 'units', 'cost_100x', 'cost'], planted_cost(set_ms=0.3)), 'k', True),
        ('the migration as written over the B1 line (reported, not a failure)', mutate(good, ['k', 'units', 'cost_100x', 'cost'], planted_cost(new_ms=2.0)), 'k', False),
        ('a mutation that stays green', mutate(good, ['c1', 'units', first, 'named', muts[first][2][0]], 'PASS'), None, True),
        ('a mutation not live', mutate(good, ['c1', 'units', first, 'T_live'], 'FAIL: x'), None, True),
        ('a mutation that did not apply', mutate(good, ['c2', 'units', 'M_trg_orgwide', 'T_applied'], 'FAIL: ERR'), None, True),
        ('a mutation unit that recorded too few checks', mutate(good, ['c3', 'units', 'M_add_orgwide', 'n'], 3), None, True),
        ('a named check missing', mutate(good, ['c3', 'units', 'M_add_orgwide', 'named'], {}), None, True),
        ('a unit errored', mutate(good, ['c3', 'units', 'M_tick_orgwide'], 'ERROR 42601 x'), None, True),
        ('a unit skipped for time', mutate(good, ['c4', 'units', 'M_rb_keeps_select'], 'SKIPPED: the call has run 22.4 s'), None, True),
        ('a main-block error', mutate(good, ['c1', 'main_err'], 'ERROR 42501 x'), None, True),
        ('anon holds no SELECT (c2 control vacuous)', mutate(good, ['c2', 'meta', 'anon_select_priv'], 'false'), None, True),
        ('a missing call', mutate(good, ['k'], KeyError), None, True),
        ('no answer', None, None, True),
    ]
    wrong = 0
    for what, answers, want, expect_bad in cases:
        got = bool(J('kt-sql: HTTP 200' if answers is None else wrap(answers), want))
        ok = got == expect_bad
        wrong += 0 if ok else 1
        print(('ok  ' if ok else 'BAD ') + what + (' (problems found)' if got else ' (clean)'))
    # the real s0 answer of 2026-12-24 (pm_comments 399f8314), exactly as kt-sql saved it: read raw, one clear verdict
    real = G1.real_answer('p2-s0-2026-12-24.raw', [('96d77ec8cf87ca389565b261e45b94ca', MIG_MD5), ('8346b93290d0f8e0a7e05dd117980f0b', G1.MIG_MD5)])
    probs = J(real, 's0')
    ok = any(x.startswith('s0/clean: 2081 checks') and '71 not PASS (of the 40 shown: ATT 40)' in x for x in probs) and not any('unreadable' in x or 'no answer' in x for x in probs)
    wrong += 0 if ok else 1
    print(('ok  ' if ok else 'BAD ') + f'the real saved s0 file, read raw: {next((x for x in probs if "71 not" in x), "(no verdict)")[:120]}')
    # what broke that run: attempts under random ids. The model of it predicts the 71 red checks of the real answer
    red71 = {f'ATT_{o}_{v}_{k}' for o in ORGS3 for v in SELV[o] for k in exp_att(o, v)} | {f'B_ATT_{o}_{v}' for o in ORGS3 for v in SELV[o] if exp_att(o, v, False)}
    shown = set(extract(real)[0]['s0']['units']['clean']['fail'])
    ok = len(red71) == 71 and len(shown) == 40 and shown <= red71
    wrong += 0 if ok else 1
    print(('ok  ' if ok else 'BAD ') + f'the 71 red checks of the real answer are the attempts probes that expect a row ({len(red71)}; {len(shown)} shown)')
    # the first green s0 and the cost call that measured nothing (both 2026-12-24, pm_comments e4bb8150), as saved
    today = [('96d77ec8cf87ca389565b261e45b94ca', MIG_MD5), ('8346b93290d0f8e0a7e05dd117980f0b', G1.MIG_MD5)]
    probs = J(G1.real_answer('p2b-s0-2026-12-24.raw', today), 's0')
    wrong += 1 if probs else 0
    print(('BAD ' if probs else 'ok  ') + f'the real green s0 file: {probs[0][:120] if probs else "structure OK"}')
    probs = J(G1.real_answer('p2b-cost-2026-12-24.raw', today), 'k')
    say = next((x for x in probs if x.startswith('cost: 12 of 12 measured cells failed: ERR 42501 permission denied for table t_fx')), None)
    wrong += 0 if say else 1
    print(('ok  ' if say else 'BAD ') + f'the real cost file: {say}')
    b1 = [[x for x in judge(wrap({'k': mutate(good, ['k', 'units', 'cost_100x', 'cost'], planted_cost(new_ms=m))['k']}), 'k')[1] if x.startswith('B1 BA')][0] for m in (0.25, 2.0)]
    ok = 'within' in b1[0] and 'OVER' in b1[1]
    wrong += 0 if ok else 1
    print(('ok  ' if ok else 'BAD ') + 'the B1 line: ' + ' | '.join(b1))
    call_of = {u: c for c, (us, _, _) in CALLS.items() for u in us}
    one = [(u, k) for u, m in muts.items() for k in m[2]]
    missed = [f'{u}: only {k} stays green' for u, k in one if not J(wrap(mutate(good, [call_of[u], 'units', u, 'named', k], 'PASS')))]
    wrong += len(missed)
    print(f'ok  each named check alone staying green is caught ({len(one)} plants)' if not missed else 'BAD ' + '; '.join(missed))
    import difflib
    for u, (extra, rbt, red, why, live) in muts.items():
        text = ''.join(extra)
        if text:
            base_stmt = None
            m = FN_RE.match(text)
            if m:
                fname = m.group(1).split('.')[1]   # P2's function, or P1's (the own-submission arm)
                base_stmt = fstmt(*NEW[fname]) if fname in NEW else G1.fn_only(G1.Q.F[fname][1]) + '\n'
            else:
                for _, new in POLS.values():
                    if text.split('\n')[0] == new.split('\n')[0]:
                        base_stmt = new
            if base_stmt is None:
                diff = [l for l in text.split('\n') if l.strip() and l not in MIGRATION.split('\n')]
            else:
                diff = [l[1:] for l in difflib.ndiff(base_stmt.split('\n'), text.split('\n')) if l[:1] in '+-' and l[1:].strip()]
            if text in MIGRATION:
                diff = []
        else:
            diff = [l[1:] for l in difflib.ndiff(ROLLBACK.split('\n'), rbt.split('\n')) if l[:1] in '+-' and l[1:].strip()]
        if not diff or not red:
            wrong += 1
            print(f'BAD {u}: the mutation did not apply')
            continue
        print(f'MUTATION APPLIED {u}: {diff[0].strip()[:100]}  ({len(diff)} line(s) changed; md5 {md5(text or rbt)[:8]})  -> red {", ".join(red)} ({why})')
    for what, rule, plant in static_plants():
        got = [p for p in static_problems(plant) if rule in p]
        ok = bool(got)
        wrong += 0 if ok else 1
        print(('STATIC RED ' if ok else 'BAD static rule did not fire: ') + what + (f': {got[0][:100]}' if got else f' (wanted: {rule})'))
    full = [k for u, f in clean_units('s0').items() for k in check_names(f)]
    ok = set(full) == set(names) and all(set(muts[u][2]) <= set(check_names(clean_units(c)['clean'])) for c in ('c1', 'c2', 'c3', 'c4') for u in CALLS[c][0]) \
        and set(muts['M_sel_orgwide'][2]) <= set(full)
    wrong += 0 if ok else 1
    print(('ok  ' if ok else 'BAD ') + 'the clean units of s0 together run every check; each call runs clean every check its mutation units name')
    print('checks per unit: ' + '; '.join(f'{c} ' + ', '.join(f'{u} {len(check_names(f, c))}' for u, f in units_of(c)) for c in CALLS))
    print(f'checks in all: {len(names)}; mutation units: {len(muts)}; calls: {", ".join(CALLS)}')
    print('selftest: ' + ('OK' if not wrong else f'{wrong} misjudged'))
    return 1 if wrong else 0


def footprint():
    text = '\n'.join(call_text(c) for c in CALLS)
    o = G1.own(text)
    ins = sorted({m.group(1) for m in re.finditer(r'\bINSERT\s+INTO\s+' + TABLE_RE, o)})
    upd = sorted({m.group(1) for m in re.finditer(r'\bUPDATE\s+' + TABLE_RE, o)})
    dele = sorted({m.group(1) for m in re.finditer(r'\bDELETE\s+FROM\s+' + TABLE_RE, o)})
    return '\n'.join([
        f'calls: {len(CALLS)} (' + ', '.join(f'{c} {CALLS[c][2]} ~{CALLS[c][1]} s' for c in CALLS) + '); each ends in RAISE (rolled back)',
        'harness writes (INSERT): ' + ', '.join(ins) + '; UPDATE (always undone in its own block): ' + ', '.join(upd) + '; DELETE: ' + ', '.join(dele),
        'fixture (P1 fixture + P2 rows), triggers off: auth.users, public.users, public.organizations, public.organization_members, public.organization_plans,'
        ' public.transaction_submissions, public.submission_checklists, public.submission_checklist_items, public.submission_attempts',
        'per unit, undone with the unit: P1 (SHARE ROW EXCLUSIVE on organizations, organization_members), P1 ledger row, P2 (ACCESS EXCLUSIVE on'
        ' transaction_submissions and submission_attempts until the unit ends), the mutation, group rows through P1 functions, the rollback under test',
        'UPDATE probes as authenticated: SET property_city (no WHERE: every row the UPDATE policy admits; scans the table), review_notes / status on one'
        ' fixture row; each inside a block that is always undone',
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
                bad.append(f'{p} differs from what gen_p2.py writes')
        bad += static_problems(files)
        print('\n'.join(bad) if bad else f'all generated files match; static rules OK ({len(files)} files)')
        return 1 if bad else 0
    if cmd == 'bodies':
        for n in SRC:
            print(f'{n:42s} {OLD_PINS[n]} -> {NEW_PINS[n]}')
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
        if probs and want == 's0':
            print('s0: structure RED')
        if probs and want == 'k':
            print('cost: RED')
        print('\n'.join(probs) if probs else ('s0: structure OK' if want == 's0' else f'P2 {want or "controls"}: OK'))
        return 1 if probs else 0
    if cmd == 'selftest':
        return selftest(green_ok='--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
