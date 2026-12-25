#!/usr/bin/env python3
"""BACKLOG-4293 P2b: migration 20270102100000 (one function, public.group_review_scope_for), its apply, rollback and
post-check files, and its rolled-back hosted-test calls (WRITTEN, NOT SENT). Stacks on P1 (../backlog-4293/gen.py) and P2
(../backlog-4293/gen_p2.py), which this generator imports and never writes.

Writes (python3 -I gen_p2b.py):
  supabase/migrations/20270102100000_backlog_4293_review_scope_for.sql   the migration
  supabase/tests/backlog-4293-p2b/apply-20270102100000.sql               the migration text unchanged, then its ledger row
  supabase/tests/backlog-4293-p2b/rollback-20270102100000.sql            drops the function, deletes the ledger row
  supabase/tests/backlog-4293-p2b/postcheck-20270102100000.sql           read-only, one row, after the apply commits
  supabase/tests/backlog-4293-p2b/harness-4293p2b-s0-structure.sql       rolled-back calls: s0 first (structure, every
  supabase/tests/backlog-4293-p2b/harness-4293p2b-controls-{1,2}.sql     mechanism once), then c1, c2 (the controls)

  python3 -I gen_p2b.py                 write the files
  python3 -I gen_p2b.py check           regenerate in memory; fail if any written file differs or a static rule is red
  python3 -I gen_p2b.py bodies          the function body md5 and the file md5s
  python3 -I gen_p2b.py footprint       what the harness calls write and lock, for the send note
  python3 -I gen_p2b.py judge <answers> [call]   verdict on the file kt-sql saved (all calls, or one)
  python3 -I gen_p2b.py selftest [--control-green-ok]

The expected answers come from a model that is checked at generation time against P2's model of the predicate (gen_p2.pred,
itself checked against P1's specification). They are not evidence until the calls are sent and judged.
"""
import difflib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'backlog-4293'))
import gen_p2 as G2  # noqa: E402
from gen_p2 import G1, arr, statements  # noqa: E402

md5, lit, rd, edit, ledger, proc = G1.md5, G1.lit, G1.rd, G1.edit, G1.ledger, G1.proc
REPO = G1.REPO
REL = 'supabase/tests/backlog-4293-p2b'
V = '20270102100000'                 # claimed: pm_comments 3d2fb784
NAME = 'backlog_4293_review_scope_for'
P1V, P2V = G1.V, G2.V
KNOWN_LATER = {'20261231100000': 'the web wrappers', '20270101100000': 'the master switch'}   # on the test database, not on this base
MIG = f'supabase/migrations/{V}_{NAME}.sql'
APPLY_P, RB_P, PC_P = f'{REL}/apply-{V}.sql', f'{REL}/rollback-{V}.sql', f'{REL}/postcheck-{V}.sql'
FN = 'group_review_scope_for'
SIG = f'public.{FN}(uuid,uuid)'
MARK = 'GROUPSCOPE-ANSWER'
TIMEOUT = '30s'
SKIP_AFTER_S = 22

# ================================================================================================ the function
FUNC = r"""CREATE OR REPLACE FUNCTION public.group_review_scope_for(p_viewer uuid, p_org uuid)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$
DECLARE
  v_member boolean;
  v_groups boolean;
  v_whole  boolean;
  v_subs   uuid[];
  v_read   boolean := false;
BEGIN
  IF auth.role() IS DISTINCT FROM 'service_role' THEN                                              /*RS:caller*/
    RETURN jsonb_build_object('ok', false, 'reason', 'not_service_role');
  END IF;
  IF p_viewer IS NULL OR p_org IS NULL THEN
    RETURN jsonb_build_object('ok', false, 'reason', 'missing_argument');
  END IF;
  -- The two sets answer for auth.uid(). Inside this block the request claims name the viewer; the block always ends in an
  -- exception, so the claims of the caller are back on every path. One statement: one snapshot.
  BEGIN
    PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', p_viewer, 'role', 'authenticated')::text, true);
    PERFORM set_config('request.jwt.claim.sub', p_viewer::text, true);
    PERFORM set_config('request.jwt.claim.role', 'authenticated', true);
    IF auth.uid() IS DISTINCT FROM p_viewer THEN                                                   /*RS:claims*/
      RAISE EXCEPTION 'the request claims do not name the viewer';
    END IF;
    SELECT EXISTS (SELECT 1 FROM public.organization_members m
                    WHERE m.organization_id = p_org AND m.user_id = p_viewer),                     /*RS:member*/
           EXISTS (SELECT 1 FROM public.organization_groups g
                    WHERE g.organization_id = p_org AND g.archived_at IS NULL),                    /*RS:groups*/
           p_org IN (SELECT public.my_fully_reviewed_organizations()),                             /*RS:whole*/
           ARRAY(SELECT DISTINCT s.submitter_id FROM public.my_reviewable_submitters() s
                  WHERE s.organization_id = p_org ORDER BY s.submitter_id)                         /*RS:submitters*/
      INTO v_member, v_groups, v_whole, v_subs;
    v_read := true;
    RAISE EXCEPTION USING ERRCODE = 'GS000', MESSAGE = 'scope read';                               /*RS:undo*/
  EXCEPTION
    WHEN SQLSTATE 'GS000' THEN NULL;
    WHEN OTHERS THEN
      v_read := false;                                                                             /*RS:error*/
      RAISE WARNING 'group_review_scope_for: unreadable, SQLSTATE %', SQLSTATE;
  END;
  IF v_read IS NOT TRUE OR v_groups IS NULL OR v_whole IS NULL OR v_subs IS NULL THEN
    RETURN jsonb_build_object('ok', false, 'reason', 'unreadable');                                /*RS:unreadable*/
  END IF;
  IF v_member IS NOT TRUE THEN
    RETURN jsonb_build_object('ok', false, 'reason', 'not_a_member');
  END IF;
  RETURN jsonb_build_object('ok', true, 'has_groups', v_groups, 'whole_org', v_whole, 'submitters', to_jsonb(v_subs));
END
$fn$;
"""
REVOKE = f'REVOKE ALL ON FUNCTION public.{FN}(uuid, uuid) FROM PUBLIC, anon, authenticated, service_role;\n'
GRANT = f'GRANT EXECUTE ON FUNCTION public.{FN}(uuid, uuid) TO service_role;\n'
FUNCS = FUNC + REVOKE + GRANT
PIN = md5(G1.prosrc(FUNC))


# ================================================================================================ pins, migration, files
def last_body(name, src, tag='$function$'):
    """the body of public.<name> as migration <src> wrote it; the generator refuses if a later migration on this base redefines it"""
    d = os.path.join(REPO, 'supabase', 'migrations')
    hits = [f for f in sorted(os.listdir(d)) if f.endswith('.sql')
            and re.search(rf'CREATE (?:OR REPLACE )?FUNCTION public\.{name}\(', open(os.path.join(d, f), encoding='utf-8').read())]
    assert hits and hits[-1] == src, (name, 'last defined in', hits[-1:], 'not', src)
    t = rd('supabase/migrations/' + src)
    i = t.index(tag, t.rindex(f'FUNCTION public.{name}(p_')) + len(tag)
    return t[i:t.index(tag, i)]


# what the function stands on. NEAR: asserted by the migration itself; DEEP: below them, asserted by the harness
NEAR = {**{G2.SET_SIGS[n]: (G2.SET_PINS[n], True) for n in G2.SETF},
        'public.can_review_submission(uuid)': (G1.PINNED['public.can_review_submission(uuid)'], True)}
DEEP = {'public.org_billing_service_off(uuid)': md5(last_body('org_billing_service_off', '20261104210000_org_billing_state_functions_caller_check.sql')),
        'public._org_billing_state_visible(uuid)': md5(last_body('_org_billing_state_visible', '20261104210000_org_billing_state_functions_caller_check.sql')),
        'public.member_status_grants_access(text)': md5(last_body('member_status_grants_access', '20261014002359_backlog_3917_member_status_allow_list.sql')),
        **{G1.SIGS[n]: G1.PINS[n] for n in G1.PINS}}
short = lambda sig: sig.split('(')[0][7:]
fnmd5 = lambda sig: f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {proc(sig)})"
facts = lambda sig, vol: (f"(SELECT pg_catalog.pg_get_userbyid(p.proowner) = 'postgres' AND p.prosecdef AND p.provolatile = '{vol}' AND p.proconfig = ARRAY['search_path=\"\"']"
                          f" FROM pg_catalog.pg_proc p WHERE p.oid = {proc(sig)}) IS TRUE")


def pin_rows():
    return [f"    ('pinned {short(k)}', {fnmd5(k)} IS NOT DISTINCT FROM {lit(v)} AND {facts(k, 's')})" for k, (v, _) in NEAR.items()]


def pre_rows():
    return ([f"    ('ledger {P1V} present', {ledger(P1V)})", f"    ('ledger {P2V} present', {ledger(P2V)})", f"    ('ledger {V} absent', NOT {ledger(V)})",
             f"    ('{FN} absent', NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname = '{FN}'))",
             "    ('group tables present', pg_catalog.to_regclass('public.organization_groups') IS NOT NULL AND pg_catalog.to_regclass('public.organization_group_members') IS NOT NULL)"]
            + pin_rows())


def post_rows():
    return ([f"    ('{FN} body', {fnmd5(SIG)} IS NOT DISTINCT FROM {lit(PIN)})", f"    ('{FN} owner mode config', {facts(SIG, 'v')})",
             f"    ('{FN} returns jsonb, one overload', (SELECT count(*) = 1 AND bool_and(p.prorettype = 'jsonb'::regtype AND NOT p.proretset) FROM pg_catalog.pg_proc p"
             f" WHERE p.pronamespace = 'public'::regnamespace AND p.proname = '{FN}'))"]
            + [f"    ('{FN} execute {r}', has_function_privilege('{r}', {proc(SIG)}, 'EXECUTE') = {str(r == 'service_role').lower()})" for r in G1.ROLES]
            + pin_rows())


HEADER = f"""-- ============================================================================
-- Migration {V}: brokerage groups, the review scope of one member (BACKLOG-4293 P2b)
--
-- Adds one function (nothing existing changes):
--   public.{FN}(p_viewer uuid, p_org uuid) RETURNS jsonb
--     what p_viewer may review in brokerage p_org, for a server-side caller. EXECUTE service_role only; the function
--     also checks auth.role() itself.
--     {{ok: true, has_groups, whole_org, submitters}}
--       has_groups   the brokerage has a group that is not archived
--       whole_org    the viewer reviews every submission of the brokerage (submitters is then not the full list)
--       submitters   the people whose submissions the viewer reviews, sorted; the viewer's own id when he reviews his own
--     {{ok: false, reason}}: not_service_role | missing_argument | not_a_member | unreadable
--   The answer is read from public.my_fully_reviewed_organizations() and public.my_reviewable_submitters()
--   ({P2V}) with the request claims set to the viewer; the claims of the caller come back on every path.
-- Locks: none on a table.
-- Needs {P1V} and {P2V} in the ledger. Order: pre-check; function, revoke, grant; post-check.
-- Rollback: {RB_P}
-- Generated by {REL}/gen_p2b.py; do not hand-edit.
-- ============================================================================

SET LOCAL lock_timeout = '3s';
"""
PRE = G1.check_block('pre4293p2b', pre_rows(), f'MIGRATION {V} REFUSED, nothing changed')
POST = G1.check_block('post4293p2b', post_rows(), f'POST-CHECK {V} FAILED')
BAR = '-- ============================================================================ '
MIGRATION = HEADER + '\n' + PRE + '\n' + BAR + 'function\n' + FUNCS + '\n' + BAR + 'post-check\n' + POST
MIG_MD5 = md5(MIGRATION)
LEDGER_ROW = ("INSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
              f"VALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")
APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen_p2b.py; do not hand-edit) marker: pre4293g3\n"
         f"-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n"
         "-- Re-run: the pre-check refuses (the ledger row and the function are present).\n\n" + MIGRATION + '\n' + LEDGER_ROW)
DROP = f'DROP FUNCTION public.{FN}(uuid, uuid);\n'
LATER_ROW = f"    ('no later version in the ledger', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}'))"


def rollback(drop=DROP):
    pre = G1.check_block('pre4293p2brb', [f"    ('ledger {V} present', {ledger(V)})", f"    ('{FN} at this migration''s body', {fnmd5(SIG)} IS NOT DISTINCT FROM {lit(PIN)})",
                                          LATER_ROW], f'ROLLBACK {V} REFUSED, nothing changed')
    post = G1.check_block('post4293p2brb', [f"    ('{FN} gone', {proc(SIG)} IS NULL)", f"    ('no ledger row', NOT {ledger(V)})"] + pin_rows(),
                          f'POST-CHECK ROLLBACK {V} FAILED')
    return (f"-- rollback-{V}.sql (generated by {REL}/gen_p2b.py; do not hand-edit)\n"
            f"-- Undoes {MIG}: drops public.{FN} and deletes the ledger row. No row of any\n"
            "-- other table changes. Pre-check: the ledger row, the function at the body this migration wrote, no later version in\n"
            "-- the ledger. Else nothing changes.\n"
            "SET LOCAL lock_timeout = '3s';\n" + pre + '\n' + drop
            + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';\n\n" + post)


ROLLBACK = rollback()
PC_ROWS = post_rows() + [f"    ('ledger {v} present', {ledger(v)})" for v in (P1V, P2V, V)] + [
    f"    ('{FN} exact grants', {G1.exact_acl('f', SIG, ['service_role:EXECUTE'])})"]
PC_SELECT = ("SELECT bool_and(c.ok IS TRUE) AS all_ok,\n  count(*) AS checks,\n"
             "  coalesce(array_agg(c.k ORDER BY c.k) FILTER (WHERE c.ok IS NOT TRUE), ARRAY[]::text[]) AS failed\n"
             "FROM (VALUES\n" + ',\n'.join(PC_ROWS) + "\n) c(k, ok)")
POSTCHECK = (f"-- postcheck-{V}.sql (generated by {REL}/gen_p2b.py; do not hand-edit). Read-only; run right after apply-{V}.sql commits.\n"
             f"-- One row. Pass: all_ok = true, checks = {len(PC_ROWS)}, failed = {{}}.\n" + PC_SELECT + ';\n')

# ================================================================================================ the model
# This kit's own people, on top of P2's: OM and ON are two brokerages with one live group each (GM, GN). BM reviews both; ZM
# is an agent in OM and reviews GN in ON. Added to P2's model in this process only, so that gen_p2.pred judges them too.
TWO_ORGS = [('OM', 'AM', 'admin'), ('OM', 'BM', 'broker'), ('OM', 'SM', 'agent'), ('OM', 'ZM', 'agent'),
            ('ON', 'AN', 'admin'), ('ON', 'BM', 'broker'), ('ON', 'SQ', 'agent'), ('ON', 'ZM', 'broker')]
TWO_GROUPS = {'GM': ('OM', 'AM', 'Group M', [('BM', 'broker'), ('SM', 'agent')]),
              'GN': ('ON', 'AN', 'Group N', [('BM', 'broker'), ('ZM', 'broker'), ('SQ', 'agent')])}
assert not {x for o, u, _ in TWO_ORGS for x in (o, u)} & {x for k in G2.MEM for x in k}, 'a key is taken'
G2.MEM.update({(o, u): (role, 'active') for o, u, role in TWO_ORGS})
G2.LIVE.update(TWO_GROUPS)
G2.GROUP_ROWS.update({g: ms for g, (_, _, _, ms) in TWO_GROUPS.items()})
G2.GROUP_ORG.update({g: o for g, (o, _, _, _) in TWO_GROUPS.items()})
MEM = G2.MEM                                                # (org, person) -> (org role, licence status)
PEOPLE = sorted({u for _, u in MEM} | {'SL'})                # SL has a user row and no membership
ORGS = sorted({o for o, _ in MEM})
KEYS = PEOPLE + ORGS + ['XX', 'XO']                          # XX, XO: ids no row has
WIDE = ('admin', 'it_admin')


def scope_of(o, v, groups):
    """(live group in o, whole_org, submitters) for v by the P1/P2 rule; nothing for a person who is no member"""
    live = [g for g in G2.LIVE if G2.GROUP_ORG[g] == o] if groups else []
    g = G2.gate(o, v)
    whole = bool(g and (MEM[(o, v)][0] in WIDE or not live))
    subs = {v} if g else set()
    for x in live:
        if g and any(u == v and r in ('broker', 'admin') for u, r in G2.GROUP_ROWS[x]):
            subs |= {u for u, _ in G2.GROUP_ROWS[x]}
    if (o, v) in MEM:
        for s in sorted({u for oo, u in MEM if oo == o} | {'SL'}):   # P2's model of the row predicate must agree, person by person
            assert G2.pred(o, v, s, groups) == (whole or s in subs), ('the model disagrees with gen_p2.pred', o, v, s, groups)
    return bool(live), whole, subs


tail_ = lambda whole, subs: f"whole={str(bool(whole)).lower()} [{','.join(sorted(subs))}]"
line_ = lambda has, whole, subs: f'groups={str(bool(has)).lower()} {tail_(whole, subs)}'


def answer(o, v, groups):
    return line_(*scope_of(o, v, groups)) if (o, v) in MEM else 'refused not_a_member'


OUTSIDE = {'OG': ['ADZ', 'BZ', 'AZ', 'PA', 'SL', 'XX'], 'OZ': ['AD', 'SL', 'XX'], 'OE': ['AD', 'XX'], 'OV': ['AD', 'XX'],
           'OM': ['AN', 'SQ'], 'ON': ['AM', 'SM']}
VIEWERS = {o: sorted(u for oo, u in MEM if oo == o) + OUTSIDE[o] for o in OUTSIDE}
CELLS = {}      # name -> (prefix, org, viewer, wanted)
for _v in VIEWERS['OG']:
    CELLS[f'Z_OG_{_v}'] = ('Z', 'OG', _v, answer('OG', _v, False))        # OG before any group exists
for _o, _vs in VIEWERS.items():
    for _v in _vs:
        CELLS[f'T_{_o}_{_v}'] = ('T', _o, _v, answer(_o, _v, True))
CELLS['T_XO_AD'] = ('T', 'XO', 'AD', 'refused not_a_member')               # a brokerage id no row has
# the table of pm_comments 3048bb6e, spelled out: the model may not drift from what the portal's parser was told
SPEC = {'T_OG_AD': 'groups=true whole=true [AD]', 'T_OG_IT': 'groups=true whole=true [IT]',
        'T_OG_BA': 'groups=true whole=false [AG,AGB,BA,BAG,BS,BXA,BXI,BXP,S2,SA]', 'T_OG_BB': 'groups=true whole=false [BB,S2,SB]',
        'T_OG_BN': 'groups=true whole=false [BN]', 'T_OG_BAG': 'groups=true whole=false [BAG]', 'T_OG_BC': 'groups=true whole=false [BC]',
        'T_OG_SA': 'groups=true whole=false []', 'T_OG_AGB': 'groups=true whole=false []', 'T_OG_BS': 'groups=true whole=false []',
        'T_OG_ADS': 'groups=true whole=false []', 'T_OG_BZ': 'refused not_a_member', 'T_OG_XX': 'refused not_a_member',
        'T_OE_BE': 'groups=false whole=true [BE]', 'T_OE_AE': 'groups=false whole=false []', 'T_OZ_BZ': 'groups=false whole=true [BZ]',
        'T_OV_DV': 'groups=false whole=false []', 'T_OV_BV': 'groups=false whole=false []', 'Z_OG_AD': 'groups=false whole=true [AD]',
        'Z_OG_IT': 'groups=false whole=true [IT]', 'Z_OG_BA': 'groups=false whole=true [BA]', 'Z_OG_SA': 'groups=false whole=false []',
        'T_OM_BM': 'groups=true whole=false [BM,SM]', 'T_ON_BM': 'groups=true whole=false [BM,SQ,ZM]',
        'T_OM_ZM': 'groups=true whole=false []', 'T_ON_ZM': 'groups=true whole=false [BM,SQ,ZM]', 'T_OM_SQ': 'refused not_a_member',
        'Z_OG_BS': 'groups=false whole=false []', 'Z_OG_XX': 'refused not_a_member'}
for _k, _w in SPEC.items():
    assert CELLS[_k][3] == _w, ('the contract row disagrees with the model', _k, CELLS[_k][3], _w)

# ================================================================================================ the harness
HELPERS = r"""-- P2b helpers (plpgsql; the new function is named only inside query text: nothing resolves before the unit has applied it)
CREATE TEMP TABLE t_res (k text PRIMARY KEY, v text NOT NULL) ON COMMIT DROP;
CREATE FUNCTION pg_temp.rec(name text, c boolean, detail text) RETURNS void LANGUAGE plpgsql AS $h$
BEGIN
  INSERT INTO pg_temp.t_res VALUES (name, pg_temp.pass(c, detail));
END $h$;
-- names: a submitters array as fixture keys, 'NOT SORTED' when it is not sorted and distinct
CREATE FUNCTION pg_temp.names(a jsonb) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE raw text[]; srt text[]; out text;
BEGIN
  SELECT coalesce(array_agg(e.x ORDER BY e.n), '{}') INTO raw FROM jsonb_array_elements_text(a) WITH ORDINALITY e(x, n);
  SELECT coalesce(array_agg(DISTINCT e.x COLLATE "C" ORDER BY e.x COLLATE "C"), '{}') INTO srt FROM jsonb_array_elements_text(a) e(x);
  SELECT coalesce(string_agg(coalesce(t.k, 'UNKNOWN'), ',' ORDER BY t.k COLLATE "C"), '') INTO out
    FROM unnest(raw) e(x) LEFT JOIN pg_temp.t_fx t ON t.v::text = e.x;
  RETURN '[' || out || ']' || CASE WHEN raw IS DISTINCT FROM srt THEN ' NOT SORTED' ELSE '' END;
END $h$;
-- shape: an answer of the function in one line; anything but the two agreed shapes, key for key, is 'BAD SHAPE ...'
CREATE FUNCTION pg_temp.shape(x text) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE a jsonb := pg_temp.j(x); ks text;
BEGIN
  IF x LIKE 'ERR %' THEN RETURN x; END IF;
  IF jsonb_typeof(a) IS DISTINCT FROM 'object' THEN RETURN 'BAD SHAPE ' || left(coalesce(x, '-'), 200); END IF;
  SELECT string_agg(k, ',' ORDER BY k COLLATE "C") INTO ks FROM jsonb_object_keys(a) k;
  IF ks = 'has_groups,ok,submitters,whole_org' AND a -> 'ok' = 'true'::jsonb AND jsonb_typeof(a -> 'has_groups') = 'boolean'
     AND jsonb_typeof(a -> 'whole_org') = 'boolean' AND jsonb_typeof(a -> 'submitters') = 'array' THEN
    RETURN 'groups=' || (a ->> 'has_groups') || ' whole=' || (a ->> 'whole_org') || ' ' || pg_temp.names(a -> 'submitters');
  ELSIF ks = 'ok,reason' AND a -> 'ok' = 'false'::jsonb AND jsonb_typeof(a -> 'reason') = 'string' THEN
    RETURN 'refused ' || (a ->> 'reason');
  END IF;
  RETURN 'BAD SHAPE ' || left(x, 200);
END $h$;
CREATE FUNCTION pg_temp.qscope(v text, o text) RETURNS text LANGUAGE plpgsql AS $h$
BEGIN
  RETURN format('SELECT public.group_review_scope_for(%L::uuid, %L::uuid)', pg_temp.s(v), pg_temp.s(o));
END $h$;
-- scope: the function as service_role (role and claims, as the portal's service client has them)
CREATE FUNCTION pg_temp.scope(v text, o text) RETURNS text LANGUAGE plpgsql AS $h$
BEGIN
  RETURN pg_temp.shape(pg_temp.call_as(NULL, pg_temp.qscope(v, o), 'service_role'));
END $h$;
-- mine: what the two P2 sets answer for the same brokerage when the viewer himself is signed in
CREATE FUNCTION pg_temp.mine(v text, o text) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE x text; a jsonb;
BEGIN
  x := pg_temp.call_as(pg_temp.f(v), format('SELECT jsonb_build_object(''w'', %1$L::uuid IN (SELECT public.my_fully_reviewed_organizations()),'
         ' ''s'', to_jsonb(ARRAY(SELECT s.submitter_id FROM public.my_reviewable_submitters() s WHERE s.organization_id = %1$L::uuid ORDER BY 1)))',
         pg_temp.s(o)), 'authenticated');
  IF x LIKE 'ERR %' THEN RETURN x; END IF;
  a := pg_temp.j(x);
  RETURN 'whole=' || (a ->> 'w') || ' ' || pg_temp.names(a -> 's');
END $h$;
-- cell: two checks for one viewer and brokerage: the wanted answer, and (E_) the same scope the viewer has when signed in
CREATE FUNCTION pg_temp.cell(name text, v text, o text, want text) RETURNS void LANGUAGE plpgsql AS $h$
DECLARE x text := pg_temp.scope(v, o); m text := pg_temp.mine(v, o);
BEGIN
  PERFORM pg_temp.rec(name, x = want, coalesce(x, '-') || ' / wanted ' || want);
  PERFORM pg_temp.rec('E_' || name, CASE WHEN x LIKE 'groups=%' THEN substr(x, strpos(x, ' ') + 1) = m
                                         WHEN x = 'refused not_a_member' THEN m = 'whole=false []' ELSE false END,
                      coalesce(x, '-') || ' / signed in ' || coalesce(m, '-'));
END $h$;
-- inside: query q run as the function owner (what a SECURITY DEFINER caller runs as) with the request claims of person k in role r
-- (r NULL: no claims at all); the answer, and whether the three claim settings are the same afterwards
CREATE FUNCTION pg_temp.inside(k text, r text, q text) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE j jsonb; b text; a text; out text;
BEGIN
  IF r IS NOT NULL THEN
    PERFORM pg_temp.api_claims(CASE WHEN k IS NULL THEN NULL ELSE pg_temp.f(k) END, r);
  END IF;
  b := concat_ws('|', current_setting('request.jwt.claims', true), current_setting('request.jwt.claim.sub', true), current_setting('request.jwt.claim.role', true));
  BEGIN
    EXECUTE q INTO j;
    a := concat_ws('|', current_setting('request.jwt.claims', true), current_setting('request.jwt.claim.sub', true), current_setting('request.jwt.claim.role', true));
    out := pg_temp.shape(coalesce(j::text, 'null')) || CASE WHEN a = b THEN ' / claims kept' ELSE ' / CLAIMS CHANGED' END;
  EXCEPTION WHEN OTHERS THEN
    out := 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200);
  END;
  PERFORM set_config('request.jwt.claims', '', true);
  PERFORM set_config('request.jwt.claim.sub', '', true);
  PERFORM set_config('request.jwt.claim.role', '', true);
  RETURN out;
END $h$;
-- json_only: query q with request.jwt.claims alone set, {"role": r}, the two per-claim settings empty: how PostgREST calls. as_role:
-- also as database role service_role. (Set once in a session, a setting reads '' and not NULL when it is empty.)
CREATE FUNCTION pg_temp.json_only(r text, q text, as_role boolean) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE j jsonb; b text := json_build_object('role', r)::text; out text;
BEGIN
  PERFORM set_config('request.jwt.claims', b, true);
  PERFORM set_config('request.jwt.claim.sub', '', true);
  PERFORM set_config('request.jwt.claim.role', '', true);
  BEGIN
    IF as_role THEN SET LOCAL ROLE service_role; END IF;
    EXECUTE q INTO j;
    RESET ROLE;
    out := pg_temp.shape(coalesce(j::text, 'null'))
        || CASE WHEN current_setting('request.jwt.claims', true) = b AND coalesce(current_setting('request.jwt.claim.sub', true), '') = ''
                 AND coalesce(current_setting('request.jwt.claim.role', true), '') = '' THEN ' / claims kept' ELSE ' / CLAIMS CHANGED' END;
  EXCEPTION WHEN OTHERS THEN
    out := 'ERR ' || SQLSTATE || ' ' || left(SQLERRM, 200);
  END;
  PERFORM set_config('request.jwt.claims', '', true);
  PERFORM set_config('request.jwt.claim.sub', '', true);
  PERFORM set_config('request.jwt.claim.role', '', true);
  RETURN out;
END $h$;
-- broken: the same as inside() for service_role while one of the two sets raises, in a block that is always undone
CREATE FUNCTION pg_temp.broken(k text, q text) RETURNS text LANGUAGE plpgsql AS $h$
DECLARE out text; ap text;
BEGIN
  BEGIN
    ap := pg_temp.run((SELECT v FROM pg_temp.t_sql WHERE t_sql.k = 'broken'));
    IF ap <> 'ok' THEN out := 'the break did not apply: ' || ap;
    ELSE out := pg_temp.inside(k, 'service_role', q); END IF;
    RAISE EXCEPTION USING ERRCODE = 'MC094', MESSAGE = 'undo';
  EXCEPTION WHEN SQLSTATE 'MC094' THEN NULL;
  END;
  RETURN out;
END $h$;
"""
BROKEN = G2.SETF['my_reviewable_submitters'].split('$fn$')[0] + '$fn$\n  SELECT (1 / 0)::text::uuid, NULL::uuid\n$fn$;\n'


def P(name, cond, detail='NULL'):
    return f"  PERFORM pg_temp.rec('{name}', {cond}, {detail});\n"


def cells(prefix):
    return ''.join(f"  PERFORM pg_temp.cell('{n}', '{v}', '{o}', {lit(w)});\n" for n, (p, o, v, w) in CELLS.items() if p == prefix)


DENIED = lit(f'ERR 42501 permission denied for function {FN}%')
GROUP_MEMBER = {'OG': 'AD', 'OZ': 'ADZ', 'OE': 'AE', 'OV': 'DV'}


def check_body():
    q = "pg_temp.qscope('AD', 'OG')"
    out = "  -- OG before any group exists\n" + cells('Z')
    out += G2.SETUP + "  -- OM and ON: one live group each\n"
    for g, (o, who, name, ms) in TWO_GROUPS.items():
        out += f"  r := pg_temp.w('{who}', {G1.cr(o, name)});\n" + P(f'W_create_{g}', G1.ok_(), 'r::text')
        out += f"  PERFORM pg_temp.put('{g}', CASE WHEN r ->> 'group_id' ~ '^[0-9a-f-]{{36}}$' THEN (r ->> 'group_id')::uuid END);\n"
        out += f"  r := pg_temp.w('{who}', {G1.sm(g, ','.join(f'{u}:{role}' for u, role in ms))});\n"
        out += P(f'W_set_{g}', G1.ok_() + f" AND (r ->> 'members')::int = {len(ms)}", 'r::text')
    out += "  -- groups A and B live, C archived (OG); Z archived (OZ); OE never had one; OV's service is off\n" + cells('T')
    out += "  -- has_groups against the rule's own no-groups term: P1's clause for a person who is nobody\n"
    for o, v in GROUP_MEMBER.items():
        out += (f"  x := pg_temp.scope('{v}', '{o}');\n  r := pg_temp.q1(format('SELECT to_jsonb(NOT public._org_group_clause(%L::uuid, %L::uuid, NULL))', pg_temp.s('XX'), pg_temp.s('{o}')));\n"
                + P(f'H_{o}', "x LIKE 'groups=' || (r #>> '{}') || ' %'", "x || ' / clause ' || (r #>> '{}')"))
    out += "  -- who may ask\n"
    out += f"  x := pg_temp.call_as(NULL, {q}, 'anon');\n" + P('R_anon', f'x LIKE {DENIED}', 'x')
    out += f"  x := pg_temp.call_as(pg_temp.f('AD'), {q}, 'authenticated');\n" + P('R_authenticated', f'x LIKE {DENIED}', 'x')
    for n, k, r in (('R_inside_authenticated', "'AD'", "'authenticated'"), ('R_inside_anon', 'NULL', "'anon'"), ('R_inside_no_claims', 'NULL', 'NULL')):
        out += f"  x := pg_temp.inside({k}, {r}, {q});\n" + P(n, "x = 'refused not_service_role / claims kept'", 'x')
    for n, a in (('R_no_viewer', "NULL::uuid, %L::uuid)', pg_temp.s('OG'))"), ('R_no_org', "%L::uuid, NULL::uuid)', pg_temp.s('AD'))")):
        out += f"  x := pg_temp.inside(NULL, 'service_role', format('SELECT public.{FN}({a});\n" + P(n, "x = 'refused missing_argument / claims kept'", 'x')
    out += "  -- the JSON claims alone, as the portal's requests carry them: the same answer as with all three settings\n"
    for n, v in (('J_ok', 'BA'), ('J_refused', 'XX')):
        out += (f"  x := pg_temp.json_only('service_role', pg_temp.qscope('{v}', 'OG'), true);\n"
                + P(n, f"x = {lit(CELLS['T_OG_' + v][3] + ' / claims kept')} AND x = pg_temp.scope('{v}', 'OG') || ' / claims kept'", 'x'))
    out += "  x := pg_temp.json_only('authenticated', pg_temp.qscope('AD', 'OG'), false);\n" + P('J_authenticated', "x = 'refused not_service_role / claims kept'", 'x')
    out += "  -- the caller's claims afterwards (they carry a person here, so a loss shows), and a set that cannot be read\n"
    out += f"  x := pg_temp.inside('BN', 'service_role', {q});\n" + P('C_kept_ok', f"x = {lit(CELLS['T_OG_AD'][3] + ' / claims kept')}", 'x')
    out += "  x := pg_temp.inside('BN', 'service_role', pg_temp.qscope('XX', 'OG'));\n" + P('C_kept_refused', "x = 'refused not_a_member / claims kept'", 'x')
    out += "  x := pg_temp.broken('BN', pg_temp.qscope('BA', 'OG'));\n" + P('U_unreadable', "x = 'refused unreadable / claims kept'", 'x')
    out += "  -- catalog\n"
    out += P('G_body', f"{fnmd5(SIG)} = {lit(PIN)}", fnmd5(SIG)) + P('G_facts', facts(SIG, 'v')) + P('G_grants', G1.exact_acl('f', SIG, ['service_role:EXECUTE']))
    pins = {**{k: v for k, (v, _) in NEAR.items()}, **DEEP}
    for k, v in pins.items():
        out += P(f'G_pin_{short(k)}', f"{fnmd5(k)} = {lit(v)}", fnmd5(k))
    out += f"  r := pg_temp.q1('SELECT to_jsonb(t) FROM (' || (SELECT v[1] FROM pg_temp.t_sql WHERE k = 'pc') || ') t');\n"
    out += P('G_postcheck', f"r ->> 'all_ok' = 'true' AND r ->> 'checks' = '{len(PC_ROWS)}'", 'r::text')
    out += "  -- a second run refuses; the rollback under test\n"
    out += "  x := pg_temp.run((SELECT v FROM pg_temp.t_sql WHERE k = 'mig'));\n" + P('RB_second_run_refused', f"x LIKE 'ERR P0001 MIGRATION {V} REFUSED%'", 'x')
    rows = "(SELECT count(*) FROM public.organization_group_members m WHERE m.organization_id = pg_temp.f('OG'))"
    out += f"  n := {rows};\n"
    out += "  x := pg_temp.run((SELECT v FROM pg_temp.t_sql WHERE k = rbkey));\n" + P('RB_ran', "x = 'ok'", 'x')
    out += P('RB_gone', f"{proc(SIG)} IS NULL") + P('RB_ledger', f"NOT {ledger(V)} AND {ledger(P2V)}")
    out += P('RB_group_rows_kept', f'n > 0 AND n = {rows}', 'n::text')
    out += P('RB_pins', ' AND '.join(f"{fnmd5(k)} = {lit(v)}" for k, (v, _) in NEAR.items()))
    return out


BODY = check_body()


def check_names():
    out = []
    for n in re.findall(r"PERFORM pg_temp\.(?:rec|cell)\('(\w+)'", BODY):
        out += [n, 'E_' + n] if n in CELLS else [n]
    return out


NAMES = check_names()


def fixtures():
    keys, people = G2.qarr(KEYS), G2.qarr(PEOPLE)
    pins = '\n'.join(f"    AND {fnmd5(k)} IS NOT DISTINCT FROM {lit(v)}" for k, (v, _) in NEAR.items())
    owner = ' '.join(f"WHEN {lit(o)} THEN pg_temp.f({lit(u)})" for o, u in G1.PERSONAL.items())
    mem = ', '.join(f"(ARRAY[{lit(o)}, {lit(u)}, {lit(r)}, {lit(st)}])" for (o, u), (r, st) in MEM.items())
    return f"""DO $fx$
BEGIN
  -- fixed fixture ids 00000000-0000-4293-8003-<n>, one per key
  PERFORM pg_temp.put(x.k, format('00000000-0000-4293-8003-%s', lpad(to_hex(x.n::int), 12, '0'))::uuid)
     FROM unnest({keys}) WITH ORDINALITY x(k, n);
  PERFORM pg_temp.fx_check('precondition {P1V} and {P2V} in the ledger, {V} not, the helpers at their pinned bodies',
    {ledger(P1V)}
    AND {ledger(P2V)}
    AND NOT {ledger(V)}
    AND {proc(SIG)} IS NULL
{pins},
    NULL);
  PERFORM pg_temp.fx_check('fixture ids unused',
    NOT EXISTS (SELECT 1 FROM auth.users u WHERE u.id IN (SELECT v FROM pg_temp.t_fx))
    AND NOT EXISTS (SELECT 1 FROM public.organizations o WHERE o.id IN (SELECT v FROM pg_temp.t_fx)), NULL);
  -- DIRECT (GoTrue, the portal and the billing flows write these): users, brokerages, members, one canceled deal; triggers off
  -- while they are written
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  SELECT pg_temp.f(u), 'fx4293p2b-' || lower(u) || '@example.test', 'authenticated', 'authenticated',
         '00000000-0000-0000-0000-000000000000', '{{"provider":"email"}}', '{{}}', now(), now()
    FROM unnest({people}) u;
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  SELECT pg_temp.f(u), 'fx4293p2b-' || lower(u) || '@example.test', 'email', pg_temp.s(u), 'Fixture 4293 ' || u
    FROM unnest({people}) u ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug, personal_owner_user_id)
  SELECT pg_temp.f(o), 'Fixture 4293 ' || o, 'fx4293p2b-' || lower(o), CASE o {owner} END
    FROM unnest({G2.qarr(ORGS)}) o;
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status, created_at)
  SELECT gen_random_uuid(), pg_temp.f(m[1]), pg_temp.f(m[2]), m[3], m[4], now() - interval '10 days'
    FROM (VALUES {mem}) x(m);
  INSERT INTO public.org_deals (organization_id, stripe_mode, seats, status) VALUES (pg_temp.f('OV'), 'test', 3, 'canceled');
  SET LOCAL session_replication_role = origin;
  PERFORM pg_temp.fx_check('members', (SELECT count(*) FROM public.organization_members m
                                        WHERE m.organization_id IN (SELECT v FROM pg_temp.t_fx)) = {len(MEM)}, NULL);
  PERFORM pg_temp.fx_check('nobody is a reviewer of OV: its service is off; BN is one of OG',
    pg_temp.crs('DV', 'OV') = 'false' AND pg_temp.crs('BV', 'OV') = 'false' AND pg_temp.crs('BN', 'OG') = 'true', NULL);
END
$fx$;
"""


# ------------------------------------------------------------------------------------------------ mutations
def mutations():
    """unit -> (extra statements after the migration, rollback, checks that must go red, checks that must stay green, why, live)"""
    e = lambda old, new: edit(FUNC, old, new, 'mutation')
    WHOLE = '           p_org IN (SELECT public.my_fully_reviewed_organizations()),                             /*RS:whole*/\n'
    SUBS = ("           ARRAY(SELECT DISTINCT s.submitter_id FROM public.my_reviewable_submitters() s\n"
            "                  WHERE s.organization_id = p_org ORDER BY s.submitter_id)                         /*RS:submitters*/\n")
    CALLER = "  IF auth.role() IS DISTINCT FROM 'service_role' THEN                                              /*RS:caller*/\n"
    MEMBER = '                    WHERE m.organization_id = p_org AND m.user_id = p_viewer),                     /*RS:member*/\n'
    member_role = 'SELECT 1 FROM public.organization_members x WHERE x.organization_id = p_org AND x.user_id = p_viewer'
    nonreviewer = edit(e(WHOLE, f"           p_org IN (SELECT public.my_fully_reviewed_organizations())\n             OR NOT EXISTS ({member_role} AND x.role IN ('broker', 'admin', 'it_admin')),\n"),
                       MEMBER, '                    WHERE m.organization_id = p_org),                     /*RS:member*/\n', 'mutation')
    m = {
        'M_whole_for_group_broker': (e(WHOLE, "           p_org IN (SELECT public.my_fully_reviewed_organizations())\n             OR EXISTS (SELECT 1 FROM public.organization_group_members x"
                                              " WHERE x.organization_id = p_org AND x.user_id = p_viewer AND x.group_role IN ('broker', 'admin')),\n"),
                                     ['T_OG_BA', 'T_OG_BB', 'E_T_OG_BA'], ['T_OG_BN', 'T_OG_AD', 'T_OG_SA'], 'whole_org true for a group broker'),
        'M_whole_for_nonreviewer': (nonreviewer, ['T_OG_SA', 'T_OG_BZ', 'T_OG_XX', 'T_OE_AE', 'E_T_OG_SA', 'E_T_OG_BZ'], ['T_OG_BA', 'T_OG_BN', 'T_OG_AD', 'T_OE_BE'],
                                    'right for brokers, the whole brokerage for an agent or an outsider'),
        'M_submitters_ignore_groups': (e(SUBS, "           ARRAY(SELECT x.user_id FROM public.organization_members x WHERE x.organization_id = p_org\n"
                                               "                    AND EXISTS (SELECT 1 FROM public.my_reviewable_submitters() s WHERE s.organization_id = p_org) ORDER BY x.user_id)\n"),
                                       ['T_OG_BA', 'T_OG_BN', 'E_T_OG_BN'], ['T_OG_SA', 'T_OG_BZ'], 'submitters ignore group membership'),
        'M_clause_alone': (e(WHOLE, '           public._org_group_clause(p_viewer, p_org, NULL),\n'),
                           ['T_OE_AE', 'T_OG_ADS', 'T_OV_BV', 'E_T_OE_AE'], ['T_OG_BA', 'T_OG_BN', 'T_OE_BE'], 'whole_org from the group clause without the reviewer gate'),
        'M_role_check_removed': (e(CALLER, '  IF false THEN\n'), ['R_inside_authenticated', 'R_inside_anon', 'R_inside_no_claims'], ['R_authenticated', 'R_anon', 'T_OG_BA'],
                                 'no check of the request role inside'),
        'M_role_check_null_unsafe': (e(CALLER, "  IF auth.role() <> 'service_role' THEN\n"), ['R_inside_no_claims'], ['R_inside_authenticated', 'R_inside_anon'],
                                     'a call without claims passes the role check'),
        'M_grant_authenticated': (f'GRANT EXECUTE ON FUNCTION public.{FN}(uuid, uuid) TO authenticated;\n', ['R_authenticated', 'G_grants', 'G_postcheck'],
                                  ['R_inside_authenticated', 'R_anon', 'G_body'], 'EXECUTE for authenticated'),
        'M_member_check_dropped': (e(MEMBER, '                    WHERE m.organization_id = p_org),                     /*RS:member*/\n'),
                                   ['T_OG_BZ', 'T_OG_XX', 'T_OG_SL', 'C_kept_refused'], ['T_OG_SA', 'T_OG_BA'], 'an outsider gets a silent empty answer'),
        'M_error_is_empty': (e("    RETURN jsonb_build_object('ok', false, 'reason', 'unreadable');                                /*RS:unreadable*/\n",
                               "    RETURN jsonb_build_object('ok', true, 'has_groups', false, 'whole_org', false, 'submitters', '[]'::jsonb);\n"),
                             ['U_unreadable'], ['T_OG_BA', 'T_OG_BZ'], 'a failed read answers ok with nothing in it'),
        'M_claims_left': (e("    RAISE EXCEPTION USING ERRCODE = 'GS000', MESSAGE = 'scope read';                               /*RS:undo*/\n", '    NULL;\n'),
                          ['C_kept_ok', 'C_kept_refused'], ['T_OG_BA', 'R_inside_authenticated'], "the viewer's claims stay on the caller's request"),
        'M_claims_not_set': (e("    PERFORM set_config('request.jwt.claim.sub', p_viewer::text, true);\n", "    PERFORM set_config('request.jwt.claim.sub', '', true);\n").replace(
            "jsonb_build_object('sub', p_viewer, 'role', 'authenticated')::text", "jsonb_build_object('role', 'authenticated')::text"),
                             ['T_OG_AD', 'T_OG_BA', 'C_kept_ok'], ['R_no_viewer', 'R_inside_authenticated'], 'the claims do not name the viewer: refused, never an empty scope'),
        'M_own_lost': (e('                  WHERE s.organization_id = p_org ORDER BY s.submitter_id)', '                  WHERE s.organization_id = p_org AND s.submitter_id <> p_viewer ORDER BY s.submitter_id)'),
                       ['T_OG_BN', 'T_OG_BC', 'E_T_OG_BN'], ['T_OG_SA'], "the viewer's own deals lost"),
        'M_submitters_any_org': (e('                  WHERE s.organization_id = p_org ORDER BY s.submitter_id)', '                  ORDER BY s.submitter_id)'),
                                 ['T_OM_BM', 'T_ON_BM', 'T_OM_ZM', 'E_T_OM_BM', 'E_T_ON_BM', 'E_T_OM_ZM'], ['T_OM_SM', 'T_OM_SQ', 'T_OG_BA', 'T_OG_BXA'],
                                 "submitters of the viewer's other brokerage"),
        'M_role_from_claim_only': (e(CALLER, "  IF nullif(current_setting('request.jwt.claim.role', true), '') IS DISTINCT FROM 'service_role' THEN\n"),
                                   ['J_ok', 'J_refused'], ['T_OG_BA', 'R_inside_authenticated', 'J_authenticated'], 'the role read from the per-claim setting only: refuses every portal call'),
        'M_archived_counts': (e(' AND g.archived_at IS NULL)', ')'), ['T_OZ_BZ', 'H_OZ'], ['T_OG_BA', 'T_OE_BE', 'H_OG'], 'an archived group counts as a group'),
        'M_rb_keeps_fn': (None, ['RB_gone', 'RB_ran'], ['T_OG_BA', 'G_postcheck'], 'the rollback leaves the function'),
    }
    out = {}
    for u, (text, red, stay, why) in m.items():
        if text is None:
            out[u] = ('', rollback(''), red, stay, why, 'true')
        elif text.startswith('GRANT'):
            out[u] = (text, ROLLBACK, red, stay, why, f"has_function_privilege('authenticated', {proc(SIG)}, 'EXECUTE')")
        else:
            out[u] = (text, ROLLBACK, red, stay, why, f"{fnmd5(SIG)} = {lit(md5(G1.prosrc(text)))}")
    return out


MUTS = mutations()


# ------------------------------------------------------------------------------------------------ what each mutant must change
def outcomes(**b):
    """every behaviour cell (not the md5 pins) as this build of the function answers it. A knob replaces one part of the shipped
    behaviour: has / whole / subs (o, v, groups) -> value, member (o, v) -> bool, role, undone, claims, error, grant, drop"""
    has = b.get('has', lambda o, v, g: scope_of(o, v, g)[0])
    whole = b.get('whole', lambda o, v, g: scope_of(o, v, g)[1])
    subs = b.get('subs', lambda o, v, g: scope_of(o, v, g)[2])
    member = b.get('member', lambda o, v: (o, v) in MEM)
    role = b.get('role', 'jwt')

    def read(o, v, g=True):
        if not b.get('claims', True):
            return 'refused unreadable'
        return line_(has(o, v, g), whole(o, v, g), subs(o, v, g)) if member(o, v) else 'refused not_a_member'

    def ask(o, v, json_role, claim_role):
        """a call that passed EXECUTE: the role check on the request claims, then the read, then the caller's claims"""
        seen = claim_role if role == 'claim_only' else claim_role or json_role
        if role != 'none' and not (role == 'null_unsafe' and seen is None) and seen != 'service_role':
            return 'refused not_service_role / claims kept'
        return read(o, v) + (' / claims kept' if b.get('undone', True) else ' / CLAIMS CHANGED')

    out = {}
    for n, (p, o, v, _) in CELLS.items():
        x = out[n] = read(o, v, p == 'T')
        _, w, s = scope_of(o, v, p == 'T')
        out['E_' + n] = (x.split(' ', 1)[1] == tail_(w, s)) if x.startswith('groups=') else x == 'refused not_a_member' and not w and not s
    for o, v in GROUP_MEMBER.items():
        out[f'H_{o}'] = read(o, v).split(' ')[0] == f'groups={str(scope_of(o, v, True)[0]).lower()}'
    out['R_anon'] = 'denied'
    out['R_authenticated'] = ask('OG', 'AD', 'authenticated', 'authenticated') if b.get('grant') else 'denied'
    out['R_inside_authenticated'] = ask('OG', 'AD', 'authenticated', 'authenticated')
    out['R_inside_anon'] = ask('OG', 'AD', 'anon', 'anon')
    out['R_inside_no_claims'] = ask('OG', 'AD', None, None)
    out['R_no_viewer'] = out['R_no_org'] = 'refused missing_argument / claims kept'
    out['J_ok'], out['J_refused'] = ask('OG', 'BA', 'service_role', None), ask('OG', 'XX', 'service_role', None)
    out['J_authenticated'] = ask('OG', 'AD', 'authenticated', None)
    out['C_kept_ok'], out['C_kept_refused'] = ask('OG', 'AD', 'service_role', 'service_role'), ask('OG', 'XX', 'service_role', 'service_role')
    out['U_unreadable'] = b.get('error', 'refused unreadable') + ' / claims kept'
    out['G_grants'] = out['G_postcheck'] = 'service_role only' if not b.get('grant') else 'authenticated too'
    out['RB_ran'] = out['RB_gone'] = b.get('drop', True)
    return out


def listed(o, v, groups):
    return groups and any(u == v and r in ('broker', 'admin') for g, ms in G2.GROUP_ROWS.items() if G2.GROUP_ORG[g] == o for u, r in ms)


some_member = lambda o, v: any(oo == o for oo, _ in MEM)
org_role = lambda o, v: MEM.get((o, v), ('', ''))[0]
KNOBS = {   # the same wrong build as the mutated SQL, in the model
    'M_whole_for_group_broker': {'whole': lambda o, v, g: scope_of(o, v, g)[1] or listed(o, v, g)},
    'M_whole_for_nonreviewer': {'whole': lambda o, v, g: scope_of(o, v, g)[1] or org_role(o, v) not in ('broker', 'admin', 'it_admin'), 'member': some_member},
    'M_submitters_ignore_groups': {'subs': lambda o, v, g: {u for oo, u in MEM if oo == o} if scope_of(o, v, g)[2] else set()},
    'M_clause_alone': {'whole': lambda o, v, g: org_role(o, v) in WIDE or not scope_of(o, v, g)[0]},
    'M_role_check_removed': {'role': 'none'},
    'M_role_check_null_unsafe': {'role': 'null_unsafe'},
    'M_role_from_claim_only': {'role': 'claim_only'},
    'M_grant_authenticated': {'grant': True},
    'M_member_check_dropped': {'member': some_member},
    'M_error_is_empty': {'error': 'groups=false whole=false []'},
    'M_claims_left': {'undone': False},
    'M_claims_not_set': {'claims': False},
    'M_own_lost': {'subs': lambda o, v, g: scope_of(o, v, g)[2] - {v}},
    'M_submitters_any_org': {'subs': lambda o, v, g: set().union(*(scope_of(oo, v, g)[2] for oo in ORGS))},
    'M_archived_counts': {'has': lambda o, v, g: g and o in G2.GROUP_ORG.values()},
    'M_rb_keeps_fn': {'drop': False},
}
SHIPPED = outcomes()
for _n, (_, _, _, _w) in CELLS.items():
    assert SHIPPED[_n] == _w and SHIPPED['E_' + _n] is True, ('the model of the shipped function is not the wanted answer', _n)


def changed(knobs):
    got = outcomes(**knobs)
    return {k for k in got if got[k] != SHIPPED[k]}


def model_problems(knobs=None):
    """every mutant changes at least one behaviour cell in the model, exactly where its named checks say. The pins (G_body, and the
    checks that go red with it) do not count: they go red on any edit, whether or not a wrong answer would be seen"""
    bad = []
    knobs = knobs or KNOBS
    if set(knobs) != set(MUTS):
        bad.append(f'model: mutants without a model, or models without a mutant: {sorted(set(knobs) ^ set(MUTS))}')
    for u in set(knobs) & set(MUTS):
        ch, (red, stay) = changed(knobs[u]), MUTS[u][2:4]
        if not ch:
            bad.append(f'{u}: 0 cells change: no check of the kit can see this build')
        if set(red) - ch:
            bad.append(f'{u}: named red, but unchanged in the model: {sorted(set(red) - ch)}')
        if (set(stay) & ch) | {k for k in stay if k not in SHIPPED and k != 'G_body' and not k.startswith('G_')}:
            bad.append(f'{u}: named green, but changed in the model: {sorted(set(stay) & ch)}')
    return sorted(bad)


CALLS = {   # call -> (mutation units after clean, file)
    's0': (['M_whole_for_nonreviewer'], 'harness-4293p2b-s0-structure.sql'),
    'c1': (['M_whole_for_group_broker', 'M_submitters_ignore_groups', 'M_clause_alone', 'M_role_check_removed', 'M_role_check_null_unsafe',
            'M_grant_authenticated', 'M_member_check_dropped'], 'harness-4293p2b-controls-1.sql'),
    'c2': (['M_error_is_empty', 'M_claims_left', 'M_claims_not_set', 'M_own_lost', 'M_submitters_any_org',
            'M_role_from_claim_only', 'M_archived_counts', 'M_rb_keeps_fn'], 'harness-4293p2b-controls-2.sql'),
}
HFILES = {c: f'{REL}/{f}' for c, (_, f) in CALLS.items()}


def head(call):
    return (f"-- (generated by {REL}/gen_p2b.py; do not hand-edit). Many statements sent as one call (one transaction). Ends in RAISE: nothing persists.\n"
            "-- A call that answers HTTP 200 COMMITTED: stop and report.\n"
            f"-- BACKLOG-4293 P2b, call {call} (send order s0, c1, c2; stop unless s0 is OK). Time unmeasured; limit 30 s.\n"
            f"-- Needs: {P1V} and {P2V} APPLIED, {V} NOT applied. Test database only, never production.\n"
            f"-- Units: {', '.join(['clean'] + CALLS[call][0])}. Migration {V} md5 {MIG_MD5}.\n"
            f"-- Answer: ERROR P0001 {MARK} <json>; read it with: python3 -I {REL}/gen_p2b.py judge <saved answers> [call]\n"
            f"SET LOCAL statement_timeout = '{TIMEOUT}';\n"
            "SET LOCAL lock_timeout = '3s';\n"
            "SET LOCAL idle_in_transaction_session_timeout = '60s';\n"
            "CREATE TEMP TABLE t_probe (k text PRIMARY KEY, v numeric) ON COMMIT DROP;\n"
            "INSERT INTO pg_temp.t_probe (k, v) VALUES ('t_start', extract(epoch FROM clock_timestamp()));\n")


def unit_fn(u, extra_key, live, rbkey, named):
    m = "(SELECT v FROM pg_temp.t_sql WHERE k = 'mig') || (SELECT v FROM pg_temp.t_sql WHERE k = 'led')"
    m += f" || (SELECT v FROM pg_temp.t_sql WHERE k = '{extra_key}')" if extra_key else ''
    return (f"CREATE FUNCTION pg_temp.u_{u.lower()}() RETURNS jsonb LANGUAGE plpgsql AS $h$\n"
            "DECLARE res jsonb := '{}'; applied text; ok boolean;\n"
            "BEGIN\n"
            f"  applied := pg_temp.run({m});\n"
            "  res := res || jsonb_build_object('T_applied', pg_temp.pass(applied = 'ok', applied));\n"
            "  IF applied <> 'ok' THEN RETURN res; END IF;\n"
            f"  EXECUTE {lit('SELECT ' + live)} INTO ok;\n"
            "  res := res || jsonb_build_object('T_live', pg_temp.pass(ok, 'the mutation is not in place'));\n"
            "  IF ok IS NOT TRUE THEN RETURN res; END IF;\n"
            f"  PERFORM pg_temp.checks({lit(rbkey)});\n"
            "  -- compact answer: the count, the failing checks (first 60), the named ones\n"
            "  RETURN res || jsonb_build_object('n', (SELECT count(*) FROM pg_temp.t_res),\n"
            "    'nfail', (SELECT count(*) FROM pg_temp.t_res e WHERE e.v <> 'PASS'),\n"
            "    'fail', coalesce((SELECT jsonb_object_agg(f.k, f.v) FROM (SELECT e.k, e.v FROM pg_temp.t_res e\n"
            "                       WHERE e.v <> 'PASS' ORDER BY e.k LIMIT 60) f), '{}'::jsonb),\n"
            f"    'named', coalesce((SELECT jsonb_object_agg(e.k, e.v) FROM pg_temp.t_res e WHERE e.k = ANY ({G2.qarr(named)})), '{{}}'::jsonb));\n"
            "END $h$;\n")


def main_block(call, units):
    out = [f"DO $g4293p2b{call}$",
           "DECLARE res jsonb := '{}'; um jsonb := '{}'; meta jsonb; main_err text; fin text; started numeric; t0 timestamptz;",
           "BEGIN",
           "  SELECT v INTO started FROM pg_temp.t_probe WHERE k = 't_start';",
           f"  meta := jsonb_build_object('call', '{call}', 'migration_md5', '{MIG_MD5}', 'rollback_md5', '{md5(ROLLBACK)}',",
           "    -- which versions above P2 the ledger holds: read by the judge and printed as the mode",
           f"    'later_versions', (SELECT coalesce(jsonb_agg(m.version ORDER BY m.version), '[]'::jsonb) FROM supabase_migrations.schema_migrations m WHERE m.version > '{P2V}'),",
           "    'auth_uid_md5', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('auth.uid()')),",
           "    'auth_role_md5', (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('auth.role()')),",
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
            f"END\n$g4293p2b{call}$;\n"]
    return '\n'.join(out)


def call_text(call):
    store = {'mig': (statements(MIGRATION), '$m$'), 'led': (statements(LEDGER_ROW), '$m$'), 'rb': (statements(ROLLBACK), '$r$'),
             'broken': (statements(BROKEN), '$m$'), 'pc': ([PC_SELECT], '$m$')}
    fns = unit_fn('clean', None, 'true', 'rb', [])
    for u in CALLS[call][0]:
        extra, rbt, red, stay, _, live = MUTS[u]
        rbkey = 'rb'
        if rbt != ROLLBACK:
            rbkey = 'rb:' + u
            store[rbkey] = (statements(rbt), '$r$')
        ek = None
        if extra:
            ek = 'x:' + u
            store[ek] = (statements(extra), '$m$')
        fns += unit_fn(u, ek, live, rbkey, red + stay)
    sql = ("CREATE TEMP TABLE t_sql (k text PRIMARY KEY, v text[]) ON COMMIT DROP;\n"
           "INSERT INTO pg_temp.t_sql (k, v) VALUES\n" + ',\n'.join(f"('{k}', {arr(v, tag)})" for k, (v, tag) in store.items()) + ";\n")
    probe = lambda k: f"INSERT INTO pg_temp.t_probe (k, v) VALUES ('{k}', extract(epoch FROM clock_timestamp()));\n"
    checks = ("CREATE FUNCTION pg_temp.checks(rbkey text) RETURNS void LANGUAGE plpgsql AS $h$\n"
              "DECLARE r jsonb; x text; n bigint;\nBEGIN\n" + BODY + "END $h$;\n")
    return (head(call) + G1.HELPERS + HELPERS + sql + probe('t_fx0') + fixtures() + probe('t_fx1') + checks + fns + main_block(call, ['clean'] + CALLS[call][0]))


def all_files():
    return {MIG: MIGRATION, APPLY_P: APPLY, RB_P: ROLLBACK, PC_P: POSTCHECK, **{HFILES[c]: call_text(c) for c in CALLS}}


# ================================================================================================ static rules
RULE_WORDS = ('can_review_submission', 'member_status_grants_access', 'license_status', 'group_role', 'it_admin', 'organization_group_members',
              'org_billing', '_org_group_clause')


def migration_problems(mig):
    bad = []
    body = re.sub(r'--[^\n]*', '', mig)
    if re.findall(r'CREATE (?:OR REPLACE )?FUNCTION ([\w.]+)\(', body) != [f'public.{FN}']:
        bad.append(f'migration: creates a function other than public.{FN}, or not exactly one')
    m = re.search(r'CREATE OR REPLACE FUNCTION public\.\w+\(.*?\n\$fn\$;\n((?:(?:REVOKE|GRANT) [^\n]*\n)*)', mig, re.S)
    if not m or m.group(1) != REVOKE + GRANT or len(re.findall(r'^\s*(?:GRANT|REVOKE)\b', body, re.M)) != 2:
        bad.append('migration: the REVOKE and GRANT lines are not exactly: revoke from all four, execute to service_role')
    fn = m.group(0) if m else ''
    header, _, rest = fn.partition('$fn$')
    rest = rest.split('$fn$')[0]
    if 'SECURITY DEFINER' not in header or "SET search_path = ''" not in header:
        bad.append('migration: not SECURITY DEFINER with an empty search_path')
    code = re.sub(r'--[^\n]*|/\*.*?\*/', '', rest)
    if not re.match(r"\s*DECLARE.*?\bBEGIN\s+IF auth\.role\(\) IS DISTINCT FROM 'service_role' THEN\s+RETURN jsonb_build_object\('ok', false, 'reason', 'not_service_role'\);", code, re.S):
        bad.append('migration: the first statement is not the null-safe check of the request role')
    copied = [w for w in RULE_WORDS if w in code]
    if copied:
        bad.append(f'migration: a second copy of the rule: the body names {copied}')
    if ('ARRAY(SELECT DISTINCT s.submitter_id FROM public.my_reviewable_submitters() s\n                  WHERE s.organization_id = p_org ORDER BY s.submitter_id)') not in code:
        bad.append('migration: submitters are not limited to the brokerage asked for')
    if [code.count(f'public.{n}()') for n in G2.SETF] != [1, 1]:
        bad.append('migration: the body does not read each of the two sets once')
    if "ERRCODE = 'GS000'" not in code or "WHEN SQLSTATE 'GS000' THEN NULL;" not in code:
        bad.append('migration: the block that sets the claims is not always undone')
    if re.search(r'\b(INSERT|UPDATE|DELETE|TRUNCATE|EXECUTE)\b', code):
        bad.append('migration: the function writes, or runs dynamic SQL')
    outside = re.sub(r'\$fn\$.*?\$fn\$', '', re.sub(r"'(?:[^']|'')*'", "''", re.sub(r'\$fn\$.*?\$fn\$', '$fn$$fn$', body, flags=re.S)), flags=re.S)
    for w in ('INSERT INTO', 'UPDATE ', 'DELETE FROM', 'DROP ', 'TRUNCATE', 'ALTER ', 'CREATE TABLE', 'CREATE POLICY', 'CREATE TRIGGER', 'CREATE INDEX', 'LOCK '):
        if w in outside:
            bad.append(f'migration: {w.strip()} outside the function (it only adds the function)')
    if not re.sub(r'(?m)^\s*(--.*)?\n', '', mig).startswith("SET LOCAL lock_timeout = '3s';\nDO $pre4293p2b$"):
        bad.append('migration: does not start with lock_timeout and the pre-check')
    pre, post = mig.split('$pre4293p2b$;')[0], mig[mig.rfind('DO $post4293p2b$'):]
    for w in (ledger(P1V), ledger(P2V), f'NOT {ledger(V)}'):
        if w not in pre:
            bad.append(f'migration: the pre-check lacks {w[:110]}')
    for k, (v, _) in NEAR.items():
        if lit(v) not in pre or lit(v) not in post:
            bad.append(f'migration: {short(k)} not pinned in both checks')
    if fn and f"('{FN} body', {fnmd5(SIG)} IS NOT DISTINCT FROM {lit(md5(G1.prosrc(fn)))})" not in post:
        bad.append('migration: the post-check does not pin the body the migration writes')
    return bad


def rollback_problems(rb):
    bad = []
    plain = re.sub(r'--[^\n]*', '', rb)
    if re.findall(r'^DROP [^\n]*\n', plain, re.M) != [DROP] or plain.count('DROP ') != 1 or 'CASCADE' in plain:
        bad.append('rollback: does not drop exactly this function, without CASCADE')
    if re.findall(r'^DELETE [^\n]*', plain, re.M) != [f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';"]:
        bad.append('rollback: deletes other than its own ledger row')
    pre = rb.split('$pre4293p2brb$;')[0]
    if LATER_ROW not in pre:
        bad.append('rollback: does not refuse when a later version is in the ledger')
    if lit(PIN) not in pre:
        bad.append("rollback: does not require the function at this migration's body")
    if re.search(r'^(CREATE|ALTER|GRANT|REVOKE|INSERT|UPDATE|TRUNCATE)\b', plain, re.M):
        bad.append('rollback: more than the drop and the ledger row')
    return bad


ALLOWED_WRITES = {'auth.users', 'public.users', 'public.organizations', 'public.organization_members', 'public.org_deals', 'public.organization_group_members'}


def harness_one(text, call):
    o = G1.own(text)
    bad = G2.role_problems(o, call)
    for p in G1.FORBIDDEN + [r'\bLOCK\s+TABLE\b', r'\bLOCK\s+(public|auth)\.']:
        if re.search(p, o, re.I):
            bad.append(f'{call}: forbidden: {p}')
    if re.search(r'\bCOMMIT\b', re.sub(r'ON COMMIT DROP', '', re.sub(r'--[^\n]*', '', o))):
        bad.append(f'{call}: COMMIT')
    if not o.rstrip().endswith(f"  RAISE EXCEPTION '{MARK} %', fin;\nEND\n$g4293p2b{call}$;") or len(re.findall(r'^DO \$g4293', o, re.M)) != 1:
        bad.append(f'{call}: does not end in one main block with the unconditional answer RAISE')
    if o.count("      RAISE EXCEPTION 'undo-unit';") != len(CALLS[call][0]) + 1:
        bad.append(f'{call}: a unit is not undone')
    first = '\n'.join(o.split('\n')[:12])
    for s in (f"SET LOCAL statement_timeout = '{TIMEOUT}';", "SET LOCAL lock_timeout = '3s';", "SET LOCAL idle_in_transaction_session_timeout = '60s';"):
        if s not in first:
            bad.append(f'{call}: {s} not set first')
    for m in re.finditer(r'\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+' + G1.TABLE_RE, o):
        if m.group(1) not in ALLOWED_WRITES:
            bad.append(f'{call}: writes {m.group(1)}, outside the footprint')
    if re.search(r'\b(CREATE|ALTER|DROP)\s+(OR\s+REPLACE\s+)?(FUNCTION|TABLE|POLICY|INDEX)\s+public\.', o, re.I) or re.search(r'\b(CREATE|ALTER|DROP)\s+POLICY\b', o, re.I):
        bad.append(f'{call}: DDL on a public object in the call text (only the stored statements may)')
    if re.search(r"set_config\(\s*'session_replication_role'", o, re.I):
        bad.append(f'{call}: session_replication_role set by set_config()')
    for fm in re.finditer(r'CREATE FUNCTION pg_temp\.(\w+)\((.*?)\$h\$(.*?)\$h\$;', o, re.S):
        if 'session_replication_role' in fm.group(3):
            bad.append(f'{call}: pg_temp.{fm.group(1)} sets session_replication_role inside a function')
        if 'LANGUAGE sql' in fm.group(2) and re.search(FN, fm.group(3)):
            bad.append(f'{call}: LANGUAGE sql helper pg_temp.{fm.group(1)} names the function the migration adds later in the call')
    for k, t, tag in (('mig', MIGRATION, '$m$'), ('led', LEDGER_ROW, '$m$'), ('rb', ROLLBACK, '$r$'), ('broken', BROKEN, '$m$')):
        if text.count(f"('{k}', {arr(statements(t), tag)})") != 1:
            bad.append(f'{call}: the stored {k} is not the committed text')
    fx = o[o.index('DO $fx$'):o.index('$fx$;')] if 'DO $fx$' in o else ''
    if not all(w in fx for w in (f'    {ledger(P1V)}\n    AND {ledger(P2V)}\n    AND NOT {ledger(V)}\n    AND {proc(SIG)} IS NULL\n', *(lit(v) for v, _ in NEAR.values()))):
        bad.append(f'{call}: the fixture does not refuse unless {P1V} and {P2V} are applied, {V} is not and the helpers are pinned')
    for u in re.findall(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}', o):
        if u != '00000000-0000-0000-0000-000000000000':
            bad.append(f'{call}: a UUID literal other than the all-zero one: {u}')
    if re.search(r'@(?!example\.test)[a-z0-9.-]+\.[a-z]{2,}', o, re.I):
        bad.append(f'{call}: an email address outside example.test')
    return bad


def static_problems(files):
    bad = migration_problems(files[MIG]) + rollback_problems(files[RB_P]) + G1.postcheck_problems(files[PC_P], files[MIG], V, 'post4293p2b')
    if files[APPLY_P] != APPLY:
        bad.append('apply: not the migration text plus its ledger row')
    for c in CALLS:
        bad += harness_one(files[HFILES[c]], c)
    bad += model_problems()
    placed = [u for us, _ in CALLS.values() for u in us]
    if sorted(placed) != sorted(MUTS) or len(set(placed)) != len(placed):
        bad.append('harness: every mutation must be placed in exactly one call')
    if len(set(NAMES)) != len(NAMES):
        bad.append('harness: duplicate check names')
    for u, (_, _, red, stay, _, _) in MUTS.items():
        for k in red + stay:
            if k not in NAMES:
                bad.append(f'{u}: names a check that does not exist: {k}')
        if not red or set(red) & set(stay):
            bad.append(f'{u}: no named red check, or a check named both red and green')
    return bad


# ================================================================================================ judge
def judge(text, want=None, green_ok=False):
    """text: the file kt-sql saved. One JSON line per call, then 'kt-sql: HTTP 400'. Any other HTTP status is a problem."""
    got, probs = G1.extract(text, MARK)
    http = re.findall(r'^kt-sql: HTTP (\d+)', text, re.M)
    if any(h == '200' for h in http):
        probs.append('HTTP 200: a call COMMITTED. Stop and report')
    odd = sorted({h for h in http if h not in ('200', '400')})
    if odd:
        probs.append(f'HTTP {", ".join(odd)}: not an answer of the kit')
    if text.count(MARK + ' {') > len(got):
        probs.append('more than one answer for the same call: save each send once')
    lines = []
    for c in [want] if want else list(CALLS):
        a = got.get(c)
        if a is None:
            probs.append(f'{c}: no answer')
            continue
        meta = a.get('meta') or {}
        for k, w in (('migration_md5', MIG_MD5), ('rollback_md5', md5(ROLLBACK))):
            if meta.get(k) != w:
                probs.append(f'{c}: answered for {k} {meta.get(k)}, not {w}')
        if a.get('main_err'):
            probs.append(f'{c}: main block error: {a["main_err"]}')
        later = meta.get('later_versions')
        if not isinstance(later, list):
            probs.append(f'{c}: the ledger state is missing from the answer')
        else:
            present = [f'{v} ({KNOWN_LATER[v]})' if v in KNOWN_LATER else v for v in later]
            absent = [f'{v} ({n})' for v, n in KNOWN_LATER.items() if v not in later]
            lines.append(f'{c}: MODE later versions present: {", ".join(present) or "none"}; absent: {", ".join(absent) or "none"}')
            for v in later:
                if v not in KNOWN_LATER:
                    probs.append(f'{c}: the ledger holds {v}, which this kit does not know: read that migration first')
        t = meta.get('total_s')
        lines.append(f"{c}: total {t} s, fixture {meta.get('fixture_ms')} ms, units {json.dumps(meta.get('unit_ms'))}")
        if not isinstance(t, (int, float)) or t >= 30:
            probs.append(f'{c}: total_s {t}: missing, or not under 30 s')
        for k in ('unit_ms', 'fixture_ms'):
            if not meta.get(k):
                probs.append(f'{c}: {k} missing')
        units = a.get('units') or {}
        for u in ['clean'] + CALLS[c][0]:
            r = units.get(u)
            if not isinstance(r, dict):
                probs.append(f'{c}/{u}: {r if r is not None else "missing"}')
                continue
            for k in ('T_applied', 'T_live'):
                if r.get(k) != 'PASS':
                    probs.append(f'{c}/{u}: {k} {r.get(k)}')
            if r.get('n') != len(NAMES):
                probs.append(f'{c}/{u}: {r.get("n")} checks recorded, {len(NAMES)} wanted')
            fail = r.get('fail') or {}
            if u == 'clean':
                if r.get('nfail') != 0 or fail:
                    probs.append(f'{c}/clean: {r.get("nfail")} checks not PASS: ' + ', '.join(f'{k}={v}' for k, v in list(fail.items())[:12]))
                lines.append(f'{c}/clean: {(r.get("n") or 0) - (r.get("nfail") or 0)}/{len(NAMES)} PASS')
                continue
            red, stay, named = MUTS[u][2], MUTS[u][3], r.get('named') or {}
            missing = [k for k in red + stay if k not in named]
            if missing:
                probs.append(f'{c}/{u}: named checks missing: {missing}')
            green = [k for k in red if named.get(k) == 'PASS']
            if green and not green_ok:
                probs.append(f'{c}/{u}: the mutation stays green on {green}')
            broke = [k for k in stay if k in named and named[k] != 'PASS']
            if broke:
                probs.append(f'{c}/{u}: red where it must stay green (the unit broke something else): {[(k, named[k][:80]) for k in broke]}')
            lines.append(f'{c}/{u}: red on {[k for k in red if named.get(k, "PASS") != "PASS"]}; {r.get("nfail")} red in all')
    return probs, lines


# ================================================================================================ selftest
def planted():
    out = {}
    for c, (us, _) in CALLS.items():
        base = {'T_applied': 'PASS', 'T_live': 'PASS', 'n': len(NAMES)}
        units = {'clean': {**base, 'nfail': 0, 'fail': {}, 'named': {}}}
        for u in us:
            red, stay = MUTS[u][2], MUTS[u][3]
            units[u] = {**base, 'nfail': len(red), 'fail': {k: 'FAIL: x' for k in red}, 'named': {**{k: 'FAIL: x' for k in red}, **{k: 'PASS' for k in stay}}}
        out[c] = {'meta': {'call': c, 'migration_md5': MIG_MD5, 'rollback_md5': md5(ROLLBACK), 'later_versions': sorted(KNOWN_LATER), 'total_s': 5.1,
                           'unit_ms': {u: 400.0 for u in units}, 'fixture_ms': 300.0}, 'main_err': None, 'units': units}
    return out


# the envelope of a real saved answer (../backlog-4293/answers), with this kit's marker and json in place of its own
REAL = open(os.path.join(G2.HERE, 'answers', 'p2b-s0-2026-12-24.raw'), encoding='utf-8').read()
_msg = json.loads(REAL.split('\n')[0])['message']
_i = _msg.index(G2.MARK + ' {')
_, _j = json.JSONDecoder().raw_decode(_msg[_i + len(G2.MARK) + 1:])
ENV = (_msg[:_i], _msg[_i + len(G2.MARK) + 1 + _j:])
TAIL = REAL[REAL.index('\n'):]
assert ENV[0].endswith('P0001: ') and ENV[1].startswith('\nCONTEXT') and TAIL.strip() == 'kt-sql: HTTP 400', (ENV, TAIL)


def saved(answers, tail=TAIL):
    return ''.join(json.dumps({'message': f'{ENV[0]}{MARK} {json.dumps(a)}{ENV[1]}'}) + tail.rstrip('\n') + '\n' for a in answers.values())


def static_plants():
    base = all_files()
    sub = lambda k, old, new: {**base, k: edit(base[k], old, new, 'plant')}
    h = HFILES['c1']
    tail = f"  RAISE EXCEPTION '{MARK} %', fin;"
    lock = "SET LOCAL lock_timeout = '3s';\n"
    pc_row = f",\n    ('{FN} exact grants', {G1.exact_acl('f', SIG, ['service_role:EXECUTE'])})"
    return [
        ('no REVOKE', 'REVOKE and GRANT lines', sub(MIG, REVOKE, '')),
        ('EXECUTE for authenticated too', 'REVOKE and GRANT lines', sub(MIG, GRANT, GRANT + GRANT.replace('service_role', 'authenticated'))),
        ('EXECUTE for authenticated, further down', 'REVOKE and GRANT lines', sub(MIG, '\n' + BAR + 'post-check\n', '\n' + GRANT.replace('service_role', 'authenticated') + BAR + 'post-check\n')),
        ('SECURITY INVOKER', 'not SECURITY DEFINER', sub(MIG, 'VOLATILE SECURITY DEFINER', 'VOLATILE SECURITY INVOKER')),
        ('no search_path', 'not SECURITY DEFINER', sub(MIG, " SET search_path = '' AS $fn$", ' AS $fn$')),
        ('no role check', 'null-safe check', sub(MIG, "IF auth.role() IS DISTINCT FROM 'service_role' THEN", 'IF false THEN')),
        ('a role check NULL passes', 'null-safe check', sub(MIG, "auth.role() IS DISTINCT FROM 'service_role'", "auth.role() <> 'service_role'")),
        ('the rule copied', 'second copy of the rule', sub(MIG, 'p_org IN (SELECT public.my_fully_reviewed_organizations())', 'public._org_group_clause(p_viewer, p_org, NULL)')),
        ('a set not read', 'each of the two sets', sub(MIG, 'p_org IN (SELECT public.my_fully_reviewed_organizations())', 'true')),
        ('submitters of every brokerage', 'not limited to the brokerage', {**base, MIG: edit(MIGRATION, 'WHERE s.organization_id = p_org ORDER BY', 'ORDER BY', 'plant').replace(
            PIN, md5(G1.prosrc(edit(FUNC, 'WHERE s.organization_id = p_org ORDER BY', 'ORDER BY', 'plant'))))}),
        ('the claims left behind', 'not always undone', sub(MIG, "RAISE EXCEPTION USING ERRCODE = 'GS000'", "RAISE NOTICE USING ERRCODE = 'GS001'")),
        ('a write in the function', 'writes, or runs dynamic', sub(MIG, '    v_read := true;\n', '    v_read := true;\n    DELETE FROM public.organization_groups;\n')),
        ('a second function', 'function other than', sub(MIG, lock, lock + 'CREATE OR REPLACE FUNCTION public.can_review_submission(p uuid) RETURNS boolean LANGUAGE sql AS $x$ SELECT true $x$;\n')),
        ('a table grant', 'REVOKE and GRANT lines', sub(MIG, '\n' + BAR + 'post-check\n', '\nGRANT SELECT ON public.organization_groups TO service_role;\n' + BAR + 'post-check\n')),
        ('a policy change', 'ALTER outside the function', sub(MIG, '\n' + BAR + 'post-check\n', '\nALTER POLICY p ON public.organization_groups USING (true);\n' + BAR + 'post-check\n')),
        ('no lock_timeout', 'does not start with lock_timeout', sub(MIG, lock, '')),
        ('P2 not required', 'pre-check lacks', sub(MIG, f"    ('ledger {P2V} present', {ledger(P2V)}),\n", '')),
        ('a helper unpinned', 'not pinned in both checks', {**base, MIG: MIGRATION.replace(lit(NEAR['public.can_review_submission(uuid)'][0]), lit('0' * 32))}),
        ('the body changed, the pin not', 'does not pin the body', sub(MIG, 'v_read   boolean := false;', 'v_read   boolean := NULL;')),
        ('apply: not the migration', 'apply: not the migration text', sub(APPLY_P, '-- Locks: none on a table.', '-- Locks: none.')),
        ('rollback keeps the function', 'exactly this function', sub(RB_P, DROP, '')),
        ('rollback with CASCADE', 'exactly this function', sub(RB_P, DROP, DROP.replace(';', ' CASCADE;'))),
        ('rollback drops a set too', 'exactly this function', sub(RB_P, DROP, DROP + 'DROP FUNCTION public.my_reviewable_submitters();\n')),
        ('rollback ignores later versions', 'later version is in the ledger', sub(RB_P, LATER_ROW, "    ('no later version in the ledger', true)")),
        ('rollback deletes another ledger row', 'its own ledger row', sub(RB_P, f"WHERE version = '{V}';", f"WHERE version >= '{P2V}';")),
        ('rollback of any body', "at this migration's body", sub(RB_P, lit(PIN), 'NULL')),
        ('postcheck: exact grants dropped', 'grants of public.', sub(PC_P, pc_row, '')),
        ('postcheck: a check altered', "lacks the migration's own check", sub(PC_P, f"has_function_privilege('anon', {proc(SIG)}, 'EXECUTE') = false", f"has_function_privilege('anon', {proc(SIG)}, 'EXECUTE') = true")),
        ('postcheck: a write', 'not read-only', sub(PC_P, 'SELECT bool_and(', 'SELECT 1 INTO x; SELECT bool_and(')),
        ('harness: a COMMIT', ': COMMIT', sub(h, tail, '  COMMIT;\n' + tail)),
        ('harness: pg_sleep', 'pg_sleep', sub(h, tail, '  PERFORM pg_sleep(1);\n' + tail)),
        ('harness: LOCK TABLE', 'LOCK', sub(h, tail, '  LOCK TABLE public.organizations;\n' + tail)),
        ('harness: the answer RAISE made a NOTICE', 'unconditional answer RAISE', sub(h, tail, tail.replace('EXCEPTION', 'NOTICE'))),
        ('harness: a unit not undone', 'a unit is not undone', {**base, h: base[h].replace("      RAISE EXCEPTION 'undo-unit';\n", '', 1)}),
        ('harness: a write outside the footprint', 'outside the footprint', sub(h, tail, '  DELETE FROM public.transaction_submissions;\n' + tail)),
        ('harness: DDL in the call text', 'DDL on a public object', sub(h, tail, "  CREATE OR REPLACE FUNCTION public.x() RETURNS int LANGUAGE sql AS 'SELECT 1';\n" + tail)),
        ('harness: a real-looking UUID', 'UUID literal', sub(h, tail, "  PERFORM '12345678-1234-1234-1234-123456789abc'::uuid;\n" + tail)),
        ('harness: an email outside example.test', 'email address', sub(h, tail, "  PERFORM 'someone@keepr.example.com';\n" + tail)),
        ('harness: statement_timeout 120s', 'statement_timeout', sub(h, f"SET LOCAL statement_timeout = '{TIMEOUT}';", "SET LOCAL statement_timeout = '120s';")),
        ('harness: the precondition inverted', 'fixture does not refuse', sub(h, f'    AND NOT {ledger(V)}\n', f'    AND {ledger(V)}\n')),
        ('harness: P2 not required', 'fixture does not refuse', sub(h, f'    AND {ledger(P2V)}\n    AND NOT', '    AND NOT')),
        ('harness: a stored migration edited', 'stored mig is not', {**base, h: base[h].replace("'not_a_member'", "'not_member'", 1)}),
        ('harness: a sql helper names the new function', 'LANGUAGE sql helper', sub(h, 'CREATE FUNCTION pg_temp.qscope(', f'CREATE FUNCTION pg_temp.ng() RETURNS jsonb LANGUAGE sql AS $h$ SELECT public.{FN}(NULL, NULL) $h$;\nCREATE FUNCTION pg_temp.qscope(')),
        ('harness: a helper reads the kit as an API role', 'as an API role', sub(h, "    EXECUTE q INTO j;\n    EXECUTE 'RESET ROLE';\n", "    EXECUTE q INTO j;\n    PERFORM pg_temp.f('AD');\n    EXECUTE 'RESET ROLE';\n")),
    ]


def selftest(green_ok=False):
    good = planted()
    first = CALLS['c1'][0][0]
    mut = G1.mutate
    J = lambda text, want=None: judge(text, want, green_ok)[0]
    cases = [
        ('three good answers', saved(good), None, False),
        ('c1 alone, judged alone', saved({'c1': good['c1']}), 'c1', False),
        ('s0 alone judged as all calls', saved({'s0': good['s0']}), None, True),
        ('no later version in the ledger', saved(mut(good, ['s0', 'meta', 'later_versions'], [])), None, False),
        ('an unknown later version', saved(mut(good, ['s0', 'meta', 'later_versions'], ['20261231100000', '20270101110000'])), None, True),
        ('the ledger state missing', saved(mut(good, ['s0', 'meta', 'later_versions'], KeyError)), None, True),
        ('a good answer beside an HTTP 200 line', saved(good) + 'kt-sql: HTTP 200\n', None, True),
        ('HTTP 200 in place of 400', saved(good, '\nkt-sql: HTTP 200\n'), None, True),
        ('HTTP 504', '{"message":"timeout"}\nkt-sql: HTTP 504\n', 's0', True),
        ('the same call answered twice, differently', saved(good) + saved({'s0': mut(good, ['s0', 'meta', 'total_s'], 6)['s0']}), None, True),
        ('another migration md5', saved(mut(good, ['c2', 'meta', 'migration_md5'], '0' * 32)), None, True),
        ('a clean check red', saved(mut(mut(good, ['c1', 'units', 'clean', 'nfail'], 1), ['c1', 'units', 'clean', 'fail'], {'T_OG_BA': 'FAIL: x'})), None, True),
        ('a clean check not recorded', saved(mut(good, ['c2', 'units', 'clean', 'n'], len(NAMES) - 1)), None, True),
        ('a mutation that did not apply', saved(mut(good, ['c1', 'units', first, 'T_applied'], 'FAIL: ERR')), None, True),
        ('a mutation not live', saved(mut(good, ['c1', 'units', first, 'T_live'], 'FAIL: x')), None, True),
        ('a unit errored', saved(mut(good, ['c1', 'units', first], 'ERROR 42601 x')), None, True),
        ('a unit skipped for time', saved(mut(good, ['c2', 'units', 'M_own_lost'], 'SKIPPED: the call has run 22.4 s')), None, True),
        ('a main-block error', saved(mut(good, ['c1', 'main_err'], 'ERROR 42501 x')), None, True),
        ('a call over 30 s', saved(mut(good, ['c1', 'meta', 'total_s'], 31.2)), None, True),
        ('no unit times', saved(mut(good, ['c1', 'meta', 'unit_ms'], KeyError)), None, True),
        ('another kit\'s real answer', REAL, 's0', True),
        ('no answer', 'kt-sql: HTTP 400\n', None, True),
    ]
    wrong = 0
    for what, text, want, expect_bad in cases:
        got = J(text, want)
        ok = bool(got) == expect_bad and not any('unreadable answer' in x for x in got)
        wrong += 0 if ok else 1
        print(('ok  ' if ok else 'BAD ') + what + (f' ({got[0][:110]})' if got else ' (clean)'))
    call_of = {u: c for c, (us, _) in CALLS.items() for u in us}
    n, missed = 0, []
    for u, m_ in MUTS.items():
        for k, v in [(k, 'PASS') for k in m_[2]] + [(k, 'FAIL: x') for k in m_[3]]:
            n += 1
            if not J(saved(mut(good, [call_of[u], 'units', u, 'named', k], v))):
                missed.append(f'{u}/{k}={v}')
    wrong += len(missed)
    print(f'ok  each named check alone judged wrong is caught ({n} plants)' if not missed else 'BAD not caught: ' + '; '.join(missed))
    seen = {FUNC}
    for u, (extra, rbt, red, stay, why, _) in MUTS.items():
        a, b = (FUNC, extra) if extra.startswith('CREATE') else (ROLLBACK, rbt) if not extra else ('', extra)
        diff = [l for l in difflib.ndiff(a.split('\n'), b.split('\n')) if l[:1] in '+-' and l[1:].strip()]
        if not diff or b in seen:
            wrong += 1
            print(f'BAD {u}: the mutation did not apply, or repeats another')
            continue
        seen.add(b)
        print(f'MUTATION APPLIED {u}: {diff[-1].strip()[:120]}  ({len(diff)} line(s))  -> red {", ".join(red)}; green {", ".join(stay)} ({why})')
    for what, rule, plant in static_plants():
        got = [p for p in static_problems(plant) if rule in p]
        wrong += 0 if got else 1
        print(('STATIC RED ' if got else 'BAD static rule did not fire: ') + what + (f': {got[0][:110]}' if got else f' (wanted: {rule})'))
    # the model rule itself: a mutant no cell can see must be reported, and the build the first version of this kit could not see
    blind = model_problems({**KNOBS, 'M_submitters_any_org': {}})
    ok = any('M_submitters_any_org: 0 cells change' in p for p in blind)
    wrong += 0 if ok else 1
    print(('MODEL RED ' if ok else 'BAD the model rule did not fire: ') + 'a mutant that changes no cell' + (f': {blind[0]}' if blind else ''))
    seen_by = changed(KNOBS['M_submitters_any_org'])
    ok = bool(seen_by) and all('_OM_' in k or '_ON_' in k for k in seen_by)
    wrong += 0 if ok else 1
    print(('ok  ' if ok else 'BAD ') + f'M_submitters_any_org is seen only through OM and ON (0 cells without them): {sorted(seen_by)}')
    for u in MUTS:
        ch = sorted(changed(KNOBS[u]))
        wrong += 0 if ch else 1
        print(('MODEL ' if ch else 'BAD ') + f'{u}: {len(ch)} cells change')
    print(f'checks per unit: {len(NAMES)} ({len(CELLS)} viewer cells, each also against the signed-in answer); mutation units: {len(MUTS)}; calls: {", ".join(CALLS)}')
    print('selftest: ' + ('OK' if not wrong else f'{wrong} misjudged'))
    return 1 if wrong else 0


def footprint():
    o = '\n'.join(G1.own(call_text(c)) for c in CALLS)
    ins = sorted({m.group(1) for m in re.finditer(r'\bINSERT\s+INTO\s+' + G1.TABLE_RE, o)})
    return '\n'.join([
        'calls: ' + ', '.join(f'{c} {f} ({len(us) + 1} units)' for c, (us, f) in CALLS.items()) + '; each ends in RAISE (rolled back)',
        'writes (INSERT, fixture rows only): ' + ', '.join(ins) + '; triggers off while the fixture is written',
        f'per unit, undone with it: the migration and its ledger row, group rows through the P1 functions (one written directly), public.my_reviewable_submitters replaced'
        ' and put back inside one probe, the rollback under test (DROP of the new function, its ledger row)',
        'locks: no LOCK TABLE, no DDL on a table or policy: ROW EXCLUSIVE on the tables written, row locks on fixture rows only, for the length of the call',
    ])


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'write'
    if cmd in ('write', 'check'):
        files = all_files()
        bad = []
        for p, t in files.items():
            fp = os.path.join(REPO, p)
            if cmd == 'write':
                with open(fp, 'w', encoding='utf-8') as f:
                    f.write(t)
                print(f'wrote {p} ({md5(t)})')
            elif not os.path.exists(fp) or open(fp, encoding='utf-8').read() != t:
                bad.append(f'{p} differs from what gen_p2b.py writes')
        bad += static_problems(files)
        print('\n'.join(bad) if bad else f'all generated files match; static rules OK ({len(files)} files)')
        return 1 if bad else 0
    if cmd == 'bodies':
        print(f'{FN:34s} {PIN}')
        for p, t in all_files().items():
            print(f'{md5(t)}  {p}')
        return 0
    if cmd == 'footprint':
        print(footprint())
        return 0
    if cmd == 'judge' and len(argv) in (3, 4) and (len(argv) == 3 or argv[3] in CALLS):
        want = argv[3] if len(argv) == 4 else None
        probs, lines = judge(open(argv[2], encoding='utf-8').read(), want)
        print('\n'.join(lines))
        print('\n'.join(probs) if probs else ('s0: structure OK' if want == 's0' else f'P2b {want or "all calls"}: OK'))
        return 1 if probs else 0
    if cmd == 'selftest':
        return selftest(green_ok='--control-green-ok' in argv)
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
