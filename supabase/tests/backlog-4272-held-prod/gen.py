#!/usr/bin/env python3
"""BACKLOG-4272: production check files for migration lines 8-20 of supabase/tests/backlog-4263-prod/apply-order.txt.

The eight files 20261112170000, 20261112180000, 20261112190000, 20261114110000, 20261114130000, 20261114140000,
20261116100000 and 20261116120000 each get a post-check and an apply wrapper; 20261117120000 gets an apply wrapper (its
post-check is supabase/tests/backlog-4257-prod/postcheck-20261117120000.sql). Expected values come from the migration
texts through the model in model.py / facts.py; nothing here reads a database.

Files written (do not hand-edit them):
  postcheck-<v>.sql      read-only, one SELECT: the state right after migration <v> (valid at that stage only)
  apply-<v>.sql          one call: transport lock_timeout, the pre-state guard, the migration text unchanged, its ledger
                         row, then the post-check (a MUST HOLD difference fails the call and nothing is kept)
  stage-<v>-nas.sql      DRY-RUN (NAS) DATABASE ONLY, at production's starting state: earlier lines through their
                         wrappers, two wrong pre-states refused, the wrapper, the post-check GREEN, each control RED,
                         the post-check GREEN again, the read-back of every predicted deparsed text; ends in RAISE
  stage-today-nas.sql    DRY-RUN (NAS) DATABASE ONLY, at the hosted layout (all 39 lines applied): every wrapper refused
                         as already applied, every post-check run, and the controls whose objects no later line changes
                         shown as exactly one more failing line each; ends in RAISE
  PREDICTIONS.txt        every predicted answer, written before any send
  MANIFEST.txt           every file a sitting or a run sends, with its md5
  README.md              what each file checks
The undo files (undo-<v>.sql) are written by hand and pinned here by md5; each is marked UNTESTED.

Usage:
  python3 gen.py                         write the files
  python3 gen.py check                   exit 1 when a written file differs, a pinned input moved, or a static rule fails
  python3 gen.py selftest                the answer reader and the static rules on fixed cases (positive and negative)
  python3 gen.py selftest --control-green-ok   the selftest's own control: one wrong case expects OK, so it must FAIL
  python3 gen.py report <answer file>    read a stage's answer; exit 0 only when it is exactly as predicted
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import model as M  # noqa: E402
import facts as F  # noqa: E402
import render as R  # noqa: E402

HERE, REPO = M.HERE, M.REPO
REL = 'supabase/tests/backlog-4272-held-prod'
md5, lit, C = M.md5, M.lit, M.C
P4257 = 'supabase/tests/backlog-4257-prod/postcheck-20261117120000.sql'
P4257_MD5 = '6d36eb76b6afa488668b6d229c58fea2'
DRYRUN_MARKER = 'bbde4ef0aae0710f8ce0c22454224882'
HOSTED_MARKER = '53a385187695375e2e8695625a20a77a'

# ------------------------------------------------------------------------------------------------ expected pre-state
# 247's production read (row b72b1b05 on BACKLOG-4272), each derived again from the last earlier migration text where
# the text determines it; a difference stops the generator.
E5 = {'public._org_feature_allowed(uuid,text)': 'fc1007396cdff5e197012dd542888a6a',
      'public.member_status_grants_access(text)': 'f9e7a2defaa0de6e96d4feee43527c3c',
      'public.org_billing_service_off(uuid)': '09acea5cad4bd6f7eacef272930096d4',
      'public.get_org_features(uuid)': 'ab7769fae1a97e4865a3522014b115b3',
      'public._sender_rule_set_invalid(jsonb)': '8cd72ab815f240b3dc5609ec960332a7',
      'public._learn_pilot_report_invalid(jsonb)': '44f347d28af224b4b9675beb1b422eb2',
      'public.snapshot_submission_checklists(uuid,jsonb)': '18168cc44ba03fadbd0de896e59806ea'}
# _sender_rule_set_invalid: the migration text (20261107235503) gives another body md5 than production's; production's
# read is the pre-state the wrapper requires, and the repo text's md5 is the one a database built from the migrations has
SENDER_REPO_MD5 = '3a462edfc7f468ef474f046088e29f00'


def last_body(name, argsig):
    out = None
    for v_, f in sorted((f[:14], f) for f in os.listdir(M.MIGDIR) if f.endswith('.sql')):
        if v_ >= '20261112170000' and v_ not in M.APPLIED4:
            continue
        t = open(os.path.join(M.MIGDIR, f), encoding='utf-8').read()
        for raw, code, spans in M.split(t):
            m = re.match(r'\s*CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+public\.' + re.escape(name) + r'\s*\(', code, re.I)
            if m:
                close = M.paren(code, m.end() - 1)
                if ','.join(t2 for _, t2, _ in M.parse_args(code[m.end():close])) == argsig:
                    a, b = next(sp for sp in spans if sp[0] > close)
                    out = (v_, md5(raw[a:b]))
    return out


DERIVED = {}
for _sig, _want in E5.items():
    _n, _a = re.match(r'public\.(\w+)\((.*)\)', _sig).groups()
    DERIVED[_sig] = last_body(_n, _a)
    if _sig == 'public._sender_rule_set_invalid(jsonb)':
        assert DERIVED[_sig][1] == SENDER_REPO_MD5, DERIVED[_sig]
    else:
        assert DERIVED[_sig] and DERIVED[_sig][1] == _want, ('pre-state pin not derivable from the migrations', _sig, DERIVED[_sig], _want)
assert M.SCIM_QUAL_OLD_MD5 == '650dd386970cc49956848392f8c5889f'


def body_is(sig, want):
    return f"(SELECT pg_catalog.md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(sig)})) IS NOT DISTINCT FROM {lit(want)}"


def no_fn_named(n):
    return f"NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname = {lit(n)})"


def no_rel(n):
    return f"pg_catalog.to_regclass({lit('public.' + n)}) IS NULL"


KEYS_ARR = "ARRAY['cloud_autosave', 'cloud_autosave_assignable', 'beta_updates']"


def pre_checks(v):
    """[(id, SQL true when the pre-state holds)] for the wrapper of v (the own ledger row is checked first, apart)"""
    i = M.VERSIONS39.index(v)
    out = []
    # present: every earlier line and the four lines production already has (three of them sort after 170000-190000);
    # absent: every later line that is not one of those four
    for u in M.VERSIONS39:
        if u != v and (u in M.APPLIED4 or M.VERSIONS39.index(u) < i):
            out.append((f'ledger {u} absent', f"EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = {lit(u)})"))
    for u in M.VERSIONS39[i + 1:]:
        if u not in M.APPLIED4:
            out.append((f'ledger {u} present', f"NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = {lit(u)})"))
    out.append(('server version below 160000', "pg_catalog.current_setting('server_version_num')::integer >= 160000"))
    if v in M.HELD:
        per = M.PER[v]
        st = M.live_state(v)
        new_fn_names = C({st['fn'][s]['name'] for s in per['fn'] if s not in F.PRE_EXISTING})
        for n in new_fn_names:
            out.append((f'function public.{n} exists', no_fn_named(n)))
        for t in per['tables'] + per['seq'] + per['idx']:
            if t in st['tables'] and st['tables'][t].get('created_in_file', True) and t not in sum((M.PER[u]['tables'] for u in M.HELD[:M.HELD.index(v)]), []):
                out.append((f'relation public.{t} exists', no_rel(t)))
            elif t not in st['tables']:
                out.append((f'relation public.{t} exists', no_rel(t)))
        for key in per['pol']:
            sch, t, name = key.split('.', 2)
            if key != 'public.scim_tokens.IT admins can manage SCIM tokens':
                out.append((f'policy {key} exists', f"NOT EXISTS (SELECT 1 FROM pg_catalog.pg_policy y WHERE y.polrelid = pg_catalog.to_regclass({lit(sch + '.' + t)}) AND y.polname = {lit(name)})"))
        for k in per['keys']:
            out.append((f'feature {k} exists', f"NOT EXISTS (SELECT 1 FROM public.feature_definitions fd WHERE fd.key = {lit(k)})"))
        if per['keys']:
            out.append(('organization overrides name a new key', f"NOT EXISTS (SELECT 1 FROM public.organization_plans op WHERE op.feature_overrides ?| {KEYS_ARR})"))
    if v == '20261112170000':
        out += [('role mcp_reader exists', "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles r WHERE r.rolname = 'mcp_reader')"),
                ('type public.mcp_gate exists', "pg_catalog.to_regtype('public.mcp_gate') IS NULL"),
                ('applying role cannot create roles', "(SELECT r.rolcreaterole OR r.rolsuper FROM pg_catalog.pg_roles r WHERE r.rolname = current_user)"),
                ('relation public.impersonation_sessions missing', "pg_catalog.to_regclass('public.impersonation_sessions') IS NOT NULL")]
    if v == '20261112190000':
        out += [('bucket cloud-deal-files exists', "NOT EXISTS (SELECT 1 FROM storage.buckets b WHERE b.id = 'cloud-deal-files')"),
                ('relation public.organization_members missing', "pg_catalog.to_regclass('public.organization_members') IS NOT NULL"),
                ('relation public.organizations missing', "pg_catalog.to_regclass('public.organizations') IS NOT NULL")]
        for sig in ('public._org_feature_allowed(uuid,text)', 'public.member_status_grants_access(text)', 'public.org_billing_service_off(uuid)'):
            out.append((f'fn {sig} body', body_is(sig, E5[sig])))
    if v == '20261114140000':
        out.append(('fn public.get_org_features(uuid) body', body_is('public.get_org_features(uuid)', E5['public.get_org_features(uuid)'])))
    if v == '20261116100000':
        out.append(('fn public._sender_rule_set_invalid(jsonb) body', body_is('public._sender_rule_set_invalid(jsonb)', E5['public._sender_rule_set_invalid(jsonb)'])))
    if v == '20261116120000':
        pol = "pg_catalog.pg_policy y WHERE y.polrelid = pg_catalog.to_regclass('public.scim_tokens') AND y.polname = 'IT admins can manage SCIM tokens'"
        out += [('policy scim_tokens count', f"(SELECT count(*) FROM {pol}) = 1"),
                ('policy scim_tokens command or roles', f"(SELECT y.polcmd = '*' AND y.polroles = ARRAY[(SELECT r.oid FROM pg_catalog.pg_roles r WHERE r.rolname = 'authenticated')] FROM {pol})"),
                ('policy scim_tokens using', f"(SELECT pg_catalog.md5(pg_catalog.pg_get_expr(y.polqual, y.polrelid)) = {lit(M.SCIM_QUAL_OLD_MD5)} AND y.polwithcheck IS NULL FROM {pol})")]
    if v == M.NINTH:
        out += [('fn public._learn_pilot_report_invalid(jsonb) body', body_is('public._learn_pilot_report_invalid(jsonb)', E5['public._learn_pilot_report_invalid(jsonb)'])),
                ('function public._learn_pilot_signals_invalid exists', no_fn_named('_learn_pilot_signals_invalid')),
                ('relation public.learn_pilot_reports missing', "pg_catalog.to_regclass('public.learn_pilot_reports') IS NOT NULL"),
                ('fn public.learn_pilot_report_submit(jsonb) missing', "pg_catalog.to_regprocedure('public.learn_pilot_report_submit(jsonb)') IS NOT NULL")]
        for s in ('public._sender_rule_set_keys_exact(jsonb,text[])', 'public._learn_pilot_int_ok(jsonb)', 'public._learn_pilot_counts_ok(jsonb,text[])',
                  'public._learn_pilot_census_invalid(jsonb)'):
            out.append((f'fn {s} missing', f"pg_catalog.to_regprocedure({lit(s)}) IS NOT NULL"))
    ids = [x for x, _ in out]
    assert len(ids) == len(set(ids)), ('duplicate guard ids', v)
    return out


def next_pending(v):
    """the next line of apply-order.txt after v that production does not have"""
    return next(u for u in M.VERSIONS39[M.VERSIONS39.index(v) + 1:] if u not in M.APPLIED4)


def differs_ids(v, variant):
    """what the guard of v lists in the stage's second probe (the next pending line's ledger row present); on a database
    whose _sender_rule_set_invalid body is the repository text the 4212 guard also lists that body"""
    ids = [f'ledger {next_pending(v)} present']
    if v == '20261116100000' and variant == 'repo_body':
        ids.append('fn public._sender_rule_set_invalid(jsonb) body')
    return C(ids)


def refuse_already(v):
    return f'apply-{v} refused: already applied (ledger row {v} present); nothing was changed'


def refuse_differs(v, ids=None):
    head = f'apply-{v} refused: pre-state differs: '
    return head + '%; nothing was changed' if ids is None else head + '; '.join(C(ids)) + '; nothing was changed'


# ------------------------------------------------------------------------------------------------ the files
def pc_header(v, rows):
    n_must = sum(1 for r in rows if r[1])
    return (f"-- postcheck-{v}.sql  (generated by {REL}/gen.py; do not hand-edit)\n"
            f"-- State right after migration supabase/migrations/{M.FILE[v]}\n"
            f"--   (migration file md5 {M.FILE_MD5[v]}), before the next line of apply-order.txt. Valid at that stage only.\n"
            f"-- Read-only: one SELECT over the catalogue, storage.buckets, the feature tables, the new tables' row counts and\n"
            f"--   supabase_migrations.schema_migrations.\n"
            f"-- Returns one row (postcheck, report_only). postcheck = 'ok' when every MUST HOLD assertion holds; report_only lists the\n"
            f"--   differences of the REPORT ONLY assertions ('' when none). A MUST HOLD difference fails with:\n"
            f"--   invalid input syntax for type integer: \"POSTCHECK {v} FAILED: <id>: want <x>, got <y> | ... || REPORT ONLY: ...\"\n"
            f"-- Assertions: {n_must} MUST HOLD, {len(rows) - n_must} REPORT ONLY. {README_LINE[v]}\n")


README_LINE = {
    '20261112170000': 'The role mcp_reader (attributes, memberships and their options), the type mcp_gate, 9 tables, 1 sequence, 7 indexes, 25 functions, the two seeded tables, schema CREATE gone.',
    '20261112180000': 'The two feature definitions and their plan rows, every plan off.',
    '20261112190000': '9 tables with 11 policies, 17 indexes, 22 functions (13 earlier signatures absent), the private bucket and its two storage.objects policies.',
    '20261114110000': '14 functions and the two widened CHECKs of mcp_call_log.',
    '20261114130000': 'cloud_list_install_rows.',
    '20261114140000': 'The beta_updates feature definition and its plan rows, every plan off.',
    '20261116100000': '_sender_rule_set_invalid(jsonb): body, attributes, grants, comment.',
    '20261116120000': 'The scim_tokens policy: command, roles, USING text.',
}
ROWS = {v: F.rows_for(v) for v in M.HELD}
POSTCHECK = {v: R.postcheck(v, ROWS[v], pc_header(v, ROWS[v])) for v in M.HELD}
POSTCHECK[M.NINTH] = M.rd(P4257)
assert md5(POSTCHECK[M.NINTH]) == P4257_MD5, 'the 20261117120000 post-check moved (re-run every file that embeds it)'
PC_PATH = {**{v: f'{REL}/postcheck-{v}.sql' for v in M.HELD}, M.NINTH: P4257}

GUARD = {v: R.guard(v, pre_checks(v), refuse_already(v), refuse_differs(v)) for v in M.WRAPPED}
LEDGER = lambda v: f"INSERT INTO supabase_migrations.schema_migrations (version, name, statements)\nVALUES ('{v}', '{M.NAME[v]}', ARRAY[]::text[]);\n"
TRANSPORT = "SET LOCAL lock_timeout = '3s';"
for _v in M.WRAPPED:
    assert f'{_v} | {M.FILE[_v]} | {M.FILE_MD5[_v]} | transport_lock_timeout: true |' in M.rd(M.APPLY_ORDER), _v


def wrapper(v):
    head = (f"-- apply-{v}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
            f"-- Migration: supabase/migrations/{M.FILE[v]}  file md5 {M.FILE_MD5[v]}\n"
            f"-- One call, one transaction: the transport lock_timeout, the pre-state guard, the migration text unchanged, its\n"
            f"--   ledger row, then {PC_PATH[v]} (md5 {md5(POSTCHECK[v])}).\n"
            f"--   Any failure rolls the whole call back; the answer of a good apply is the post-check's row.\n"
            f"-- Guard: '{refuse_already(v)}' when the ledger row exists;\n"
            f"--   otherwise '{refuse_differs(v, ['<id>'])}' naming every pre-state check that fails.\n\n")
    return head + TRANSPORT + '\n\n' + GUARD[v] + '\n' + M.TEXT[v] + '\n' + LEDGER(v) + '\n' + POSTCHECK[v]


APPLY = {v: wrapper(v) for v in M.WRAPPED}


# ------------------------------------------------------------------------------------------------ the controls
def fn_stmt(v, sig):
    """the raw CREATE statement of sig in migration v"""
    for raw, code, spans in M.split(M.TEXT[v]):
        m = re.match(r'\s*CREATE\s+OR\s+REPLACE\s+FUNCTION\s+public\.(\w+)\s*\(', code, re.I)
        if m:
            close = M.paren(code, m.end() - 1)
            if M.sig_of(m.group(1), [t for _, t, _ in M.parse_args(code[m.end():close])]) == sig:
                a, b = next(sp for sp in spans if sp[0] > close)
                return raw.strip(), raw[a:b]
    raise AssertionError(('no CREATE statement', v, sig))


def replace_once(text, old, new):
    assert text.count(old) == 1, ('a control edit that would not apply exactly once', old[:80], text.count(old))
    return text.replace(old, new)


VARIANT_PREFIX = "\n-- stage-4272 variant: this body is not the migration's\n"


def m_body(v, sig):
    stmt, body = fn_stmt(v, sig)
    nb = VARIANT_PREFIX + body
    def tr(st):
        st['fn'][sig]['md5'] = md5(nb)
    return {'name': f'body of {sig} changed', 'sql': replace_once(stmt, body, nb) + '\n', 'tr': tr, 'later': [re.escape(sig.split('(')[0][7:])]}


def m_grant(sig, role='anon', verb='GRANT'):
    def tr(st):
        (st['fn'][sig]['execute'].add if verb == 'GRANT' else st['fn'][sig]['execute'].discard)(role)
    word = 'TO' if verb == 'GRANT' else 'FROM'
    name = sig.split('(')[0][7:]
    args = sig[sig.index('('):]
    return {'name': f'EXECUTE on {sig} {"granted to" if verb == "GRANT" else "revoked from"} {role}',
            'sql': f'{verb} EXECUTE ON FUNCTION public.{name}{args} {word} {role};\n', 'tr': tr, 'later': [re.escape(name)]}


def m_coldefault(t, col, new_src, new_text):
    def tr(st):
        for c in st['tables'][t]['cols']:
            if c['name'] == col:
                assert c['default'] != new_text
                c['default'] = new_text
    return {'name': f'default of {t}.{col} changed', 'sql': f'ALTER TABLE public.{t} ALTER COLUMN {col} SET DEFAULT {new_src};\n', 'tr': tr,
            'later': [rf'ALTER TABLE (?:IF EXISTS )?public\.{t}\b']}


def m_argdefault(v, sig, old, new, new_text):
    stmt, _ = fn_stmt(v, sig)
    def tr(st):
        args = st['fn'][sig]['args']
        hit = [i for i, a in enumerate(args) if a[2] is not None]
        assert len(hit) == 1
        n, t, _ = args[hit[0]]
        args[hit[0]] = (n, t, new_text)
    return {'name': f'argument default of {sig} changed', 'sql': replace_once(stmt, old, new) + '\n', 'tr': tr,
            'later': [re.escape(sig.split('(')[0][7:])]}


def m_policy(key, clause, src, new_text, roles=None):
    sch, t, name = key.split('.', 2)
    def tr(st):
        if roles:
            st['pol'][key]['roles'] = roles
        else:
            st['pol'][key]['qual' if clause == 'USING' else 'check'] = new_text
    q = f'"{name}"' if not re.fullmatch(r'\w+', name) else name
    sql = f'ALTER POLICY {q} ON {sch}.{t} ' + (f'TO {src};\n' if roles else f'{clause} ({src});\n')
    return {'name': f'policy {key} ' + ('roles changed' if roles else f'{clause} changed'), 'sql': sql, 'tr': tr, 'later': [re.escape(name)]}


def m_sql(name, sql, tr, later):
    return {'name': name, 'sql': sql, 'tr': tr, 'later': later}


def _tr_plan_on(key):
    def tr(st):
        st.setdefault('mut', {})[f'plan_on {key}'] = 1
    return tr


def _tr_feature(key, field, val):
    def tr(st):
        st['keys'][key][field] = val
    return tr


def _tr_tablegrant(t, role, priv):
    def tr(st):
        st['tables'][t]['privs'].setdefault(role, set()).add(priv)
    return tr


def _tr_role(field, val):
    def tr(st):
        st['role'][field] = val
    return tr


def _tr_members_inherit(st):
    st['members'] = {(m, r, 'inherit' if (m, r) == ('postgres', 'mcp_reader') else i, s) for m, r, i, s in st['members']}


def _tr_bucket(st):
    st['bucket']['public'] = 'true'


def _tr_mcp_on(st):
    st.setdefault('mut', {})['mcp_on'] = 1


def _tr_con(t, n, expr):
    def tr(st):
        st['tables'][t]['cons'][n] = ('c', expr, None)
    return tr


def _tr_comment(sig, text):
    def tr(st):
        st['comments'][sig] = md5(text)
    return tr


_OLD_SCIM_SRC = ("EXISTS (SELECT 1 FROM public.organization_members token_manager WHERE token_manager.organization_id = scim_tokens.organization_id "
                 "AND token_manager.user_id = (SELECT auth.uid()) AND token_manager.role = 'it_admin' "
                 "AND public.member_status_grants_access(token_manager.license_status))")
_TOOL_3 = "tool IS NULL OR tool IN ('get_status', 'list_deals', 'get_deal')"
CONTROLS = {
    '20261112170000': [
        m_grant('public._mcp_secret_ok(text)'),
        m_body('20261112170000', 'public._mcp_refuse(text)'),
        m_coldefault('mcp_settings', 'enabled', 'true', 'true'),
        m_sql('mcp_settings.enabled switched on', 'UPDATE public.mcp_settings SET enabled = true;\n', _tr_mcp_on, [r'\bmcp_settings\b']),
        m_sql('role mcp_reader can log in', 'ALTER ROLE mcp_reader LOGIN;\n', _tr_role('login', 'true'), [r'ALTER ROLE mcp_reader']),
        m_sql('postgres inherits mcp_reader', 'GRANT mcp_reader TO postgres WITH INHERIT TRUE;\n', _tr_members_inherit, [r'GRANT mcp_reader TO', r'REVOKE mcp_reader FROM']),
        m_sql('SELECT on mcp_tokens granted to authenticated', 'GRANT SELECT ON TABLE public.mcp_tokens TO authenticated;\n', _tr_tablegrant('mcp_tokens', 'authenticated', 'SELECT'),
              [r'ON (?:TABLE )?public\.mcp_tokens\b', r'ALTER TABLE public\.mcp_tokens\b']),
    ],
    '20261112180000': [
        m_sql('a cloud_autosave plan row switched on',
              "UPDATE public.plan_features SET enabled = true, value = 'true' WHERE ctid = (SELECT pf.ctid FROM public.plan_features pf JOIN public.feature_definitions fd "
              "ON fd.id = pf.feature_id WHERE fd.key = 'cloud_autosave' ORDER BY pf.plan_id LIMIT 1);\n", _tr_plan_on('cloud_autosave'), [r"'cloud_autosave'"]),
        m_sql('cloud_autosave default value changed', "UPDATE public.feature_definitions SET default_value = 'true' WHERE key = 'cloud_autosave';\n",
              _tr_feature('cloud_autosave', 'default_value', 'true'), [r"'cloud_autosave'"]),
    ],
    '20261112190000': [
        m_grant('public.cloud_autosave_entitled()'),
        m_body('20261112190000', 'public._cloud_autosave_license(uuid)'),
        m_coldefault('cloud_autosave_settings', 'enabled', 'true', 'true'),
        m_argdefault('20261112190000', 'public.set_my_cloud_autosave(uuid,boolean,integer)', 'p_notice_version integer DEFAULT NULL',
                     'p_notice_version integer DEFAULT 1', '1'),
        m_policy('storage.objects.Cloud deal files: owner reads live blob', 'USING', "bucket_id = 'cloud-deal-files'", "(bucket_id = 'cloud-deal-files'::text)"),
        m_sql('bucket cloud-deal-files made public', "UPDATE storage.buckets SET public = true WHERE id = 'cloud-deal-files';\n", _tr_bucket, [r'storage\.buckets']),
        m_sql('INSERT on member_addons granted to authenticated', 'GRANT INSERT ON TABLE public.member_addons TO authenticated;\n',
              _tr_tablegrant('member_addons', 'authenticated', 'INSERT'), [r'ON (?:TABLE )?public\.member_addons\b', r'ALTER TABLE public\.member_addons\b']),
    ],
    '20261114110000': [
        m_grant('public._mcp_ign()'),
        m_body('20261114110000', 'public._mcp_mask(text)'),
        m_grant('public._mcp_strip(text)', 'mcp_reader', 'REVOKE'),
        m_sql('mcp_call_log_tool_check narrowed',
              f'ALTER TABLE public.mcp_call_log DROP CONSTRAINT mcp_call_log_tool_check;\nALTER TABLE public.mcp_call_log ADD CONSTRAINT mcp_call_log_tool_check CHECK ({_TOOL_3});\n',
              _tr_con('mcp_call_log', 'mcp_call_log_tool_check', f'({_TOOL_3})'), [r'mcp_call_log_tool_check']),
    ],
    '20261114130000': [
        m_grant('public.cloud_list_install_rows(uuid,uuid,text,uuid,integer)'),
        m_body('20261114130000', 'public.cloud_list_install_rows(uuid,uuid,text,uuid,integer)'),
        m_grant('public.cloud_list_install_rows(uuid,uuid,text,uuid,integer)', 'authenticated', 'REVOKE'),
    ],
    '20261114140000': [
        m_sql('a beta_updates plan row switched on',
              "UPDATE public.plan_features SET enabled = true, value = 'true' WHERE ctid = (SELECT pf.ctid FROM public.plan_features pf JOIN public.feature_definitions fd "
              "ON fd.id = pf.feature_id WHERE fd.key = 'beta_updates' ORDER BY pf.plan_id LIMIT 1);\n", _tr_plan_on('beta_updates'), [r"'beta_updates'"]),
        m_sql('beta_updates category changed', "UPDATE public.feature_definitions SET category = 'sync' WHERE key = 'beta_updates';\n",
              _tr_feature('beta_updates', 'category', 'sync'), [r"'beta_updates'"]),
    ],
    '20261116100000': [
        m_grant('public._sender_rule_set_invalid(jsonb)'),
        m_body('20261116100000', 'public._sender_rule_set_invalid(jsonb)'),
        m_sql('comment of _sender_rule_set_invalid changed', "COMMENT ON FUNCTION public._sender_rule_set_invalid(jsonb) IS 'stage-4272 variant';\n",
              _tr_comment('public._sender_rule_set_invalid(jsonb)', 'stage-4272 variant'), [r'_sender_rule_set_invalid']),
    ],
    '20261116120000': [
        m_policy('public.scim_tokens.IT admins can manage SCIM tokens', 'USING', _OLD_SCIM_SRC, M.SCIM_QUAL_OLD),
        m_policy('public.scim_tokens.IT admins can manage SCIM tokens', 'USING', 'authenticated, anon', None, roles='anon,authenticated'),
    ],
}


def facts_of(v, st):
    """{id: (must, want)} with the controls' data overrides applied"""
    rows = F.rows_for(v, st)
    out = {i: (m, w) for i, m, k, a, b, w in rows}
    mut = st.get('mut', {})
    for k, n in mut.items():
        if k.startswith('plan_on '):
            key = k.split(' ', 1)[1]
            out[f'feature {key} plans seeded false'] = (True, str(n))
            out['dark plan_features rows on'] = (True, str(n))
        elif k == 'mcp_on':
            out['dark mcp_settings.enabled'] = (True, 'true')
            row = dict(st['data']['mcp_settings_row'])
            row['enabled'] = True
            out['data mcp_settings row'] = (True, F.mcp_settings_json_from(row))
    return out


def predicted_lines(v, ctl):
    """the MUST HOLD lines and REPORT ONLY lines the post-check prints under the control (want = the green value)"""
    base = facts_of(v, M.live_state(v))
    st = M.live_state(v)
    ctl['tr'](st)
    mut = facts_of(v, st)
    assert set(base) == set(mut), ('a control changes which assertions exist', ctl['name'])
    diff = [i for i in base if base[i][1] != mut[i][1]]
    assert diff, ('a control the model sees no difference for', ctl['name'])
    must = [f'{i}: want {base[i][1]}, got {mut[i][1]}' for i in C(diff) if base[i][0]]
    rep = [f'{i}: want {base[i][1]}, got {mut[i][1]}' for i in C(diff) if not base[i][0]]
    assert must, ('a control that fails no MUST HOLD line', ctl['name'])
    return must, rep


ERR_HEAD = 'invalid input syntax for type integer: "POSTCHECK {v} FAILED: '


def red_text(v, must, green_rep):
    return ERR_HEAD.format(v=v) + ' | '.join(must) + ' || REPORT ONLY: ' + (green_rep or 'none') + '"'


for _v in M.HELD:
    for _c in CONTROLS[_v]:
        _c['must'], _c['rep'] = predicted_lines(_v, _c)
        assert not _c['rep'], ('a control that also moves a REPORT ONLY line', _c['name'])


# ------------------------------------------------------------------------------------------------ survivors (today's NAS)
def later_code(v):
    """top-level code of every line after v (comments and function bodies blanked; DO bodies kept)"""
    out = []
    for u in M.VERSIONS39[M.VERSIONS39.index(v) + 1:]:
        for raw, code, spans in M.split(M.TEXT[u]):
            s = code
            if not re.match(r'\s*DO\b', code, re.I):
                for a, b in spans:
                    s = s[:a] + ' ' * (b - a) + s[b:]
            else:
                s = raw
            out.append((u, M.ws(s)))
    return out


LATER = {v: later_code(v) for v in M.HELD}


def survivor(v, ctl):
    hits = [(u, p) for p in ctl['later'] for u, s in LATER[v] if re.search(p, s)]
    return not hits, hits[:3]


for _v in M.HELD:
    for _c in CONTROLS[_v]:
        _c['survives'], _c['why_not'] = survivor(_v, _c)


# ------------------------------------------------------------------------------------------------ stages
def dq(tag, text):
    assert f'${tag}$' not in text, ('dollar tag collides', tag)
    return f'${tag}${text}${tag}$'


def strip_stmt(sql):
    body = sql.rstrip()
    assert body.endswith(';') and not re.search(r';\n', body[:-1]), 'one statement, ending in one ;'
    return body[:-1] + '\n'


REFUSE = {
    'tracker': 'stage-4272 refuses to run: TEST DATABASE ONLY (production tracker rows present)',
    'hosted': 'stage-4272 refuses to run: the hosted test database (its marker is present); this stage is for the dry-run database only',
    'marker': 'stage-4272 refuses to run: DRY-RUN DATABASE ONLY (dry-run database marker absent)',
    'state': 'stage-4272 refuses: unexpected state ',
    'prereq': 'stage-4272: prerequisite failed ',
}
RESULT_TAG = 'STAGE4272_RESULT '
UNDO = 'stage-4272 undo'

GUARD_SQL = f"""SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '3s';
DO $guard4272s$
DECLARE n bigint := 0;
BEGIN
  IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
    EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
  END IF;
  IF n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100 THEN
    RAISE EXCEPTION '{REFUSE['tracker']}';
  END IF;
  IF EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = ('53a38518' || '7695375e2e8695625a20a77a')) THEN
    RAISE EXCEPTION '{REFUSE['hosted']}';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = '{DRYRUN_MARKER}') THEN
    RAISE EXCEPTION '{REFUSE['marker']}';
  END IF;
END
$guard4272s$;
SET LOCAL statement_timeout = '600s';
CREATE TEMP TABLE s4272_out (k text PRIMARY KEY, v jsonb) ON COMMIT DROP;
CREATE TEMP TABLE s4272_txt (k text PRIMARY KEY, t text) ON COMMIT DROP;
"""
assert ('53a38518' + '7695375e2e8695625a20a77a') == HOSTED_MARKER


def run_pc(key, pc_key):
    """plpgsql: run the post-check stored as pc_key; store {"row": ...} or {"error": ...} under key"""
    return f"""  BEGIN
    EXECUTE 'SELECT pg_catalog.row_to_json(q)::text FROM (' || (SELECT t FROM s4272_txt WHERE k = {lit(pc_key)}) || ') q' INTO r;
    INSERT INTO s4272_out VALUES ({lit(key)}, pg_catalog.jsonb_build_object('row', r::jsonb));
  EXCEPTION WHEN OTHERS THEN
    INSERT INTO s4272_out VALUES ({lit(key)}, pg_catalog.jsonb_build_object('error', SQLERRM));
  END;
"""


def measure_rows(v):
    """the rows whose wanted text is a prediction of PostgreSQL's deparse (MEASURE ON NAS), plus the raw policy texts"""
    out = []
    for r in ROWS[v]:
        i = r[0]
        if r[2] == 'col' and ' default ' in r[5] and "'" in r[5]:
            out.append(r)
        elif r[2] == 'fn' and r[4] in ('arguments', 'result') and (' DEFAULT ' in r[5] or r[5].startswith('TABLE(')):
            out.append(r)
        elif r[2] == 'idx' and 'pred=none' not in r[5]:
            out.append(r)
        elif r[2] == 'rel' and r[4] == 'constraints':
            out.append(r)
        elif r[2] == 'con' and r[1] and (re.search(r"\[[^\]]*\d\d:\d\d", r[5])):
            out.append(r)
        elif r[2] == 'col' and ' default ' in r[5]:
            out.append(r)
    st = M.live_state(v)
    for key in M.PER[v]['pol']:
        sch, t, name = key.split('.', 2)
        for attr, which in (('qual text', 'qual'), ('with check text', 'check')):
            out.append((f'policy {key} {attr}', True, 'polraw', f'{sch}.{t}', f'{name}|{attr}', st['pol'][key][which]))
    return out


MEASURE_READER = R.READER.replace(
    "        WHEN 'with check md5' THEN coalesce(pg_catalog.md5(pg_catalog.pg_get_expr(y.polwithcheck, y.polrelid)), '(none)')\n",
    "        WHEN 'with check md5' THEN coalesce(pg_catalog.md5(pg_catalog.pg_get_expr(y.polwithcheck, y.polrelid)), '(none)')\n"
    "        WHEN 'qual text' THEN coalesce(pg_catalog.pg_get_expr(y.polqual, y.polrelid), '(none)')\n"
    "        WHEN 'with check text' THEN coalesce(pg_catalog.pg_get_expr(y.polwithcheck, y.polrelid), '(none)')\n").replace(
    "    WHEN 'pol' THEN", "    WHEN 'pol' THEN").replace("  SELECT w.id, w.must, w.want, CASE w.kind\n", "  SELECT w.id, w.must, w.want, CASE replace(w.kind, 'polraw', 'pol')\n")
assert MEASURE_READER != R.READER and MEASURE_READER.count("'qual text'") == 1


def measure_sql(v):
    rows = measure_rows(v)
    if not rows:
        return "SELECT '{}'::jsonb::text\n"
    wv = ',\n'.join(f"    ({lit(i)}, {str(m).lower()}, {lit(k)}, {lit(a)}, {lit(b)}, {lit(w)})" for i, m, k, a, b, w in rows)
    return ('WITH w(id, must, kind, a, b, want) AS (VALUES\n' + wv + '),\nchecks AS (\n' + MEASURE_READER.replace("'{SWEEP}'", lit(F.SWEEP_RE))
            + ')\nSELECT pg_catalog.jsonb_object_agg(c.id, c.got)::text FROM checks c\n')


MEASURED_PRED = {v: {r[0]: r[5] for r in measure_rows(v)} for v in M.HELD}


def stage(v):
    i = M.HELD.index(v)
    prev = M.HELD[:i]
    nxt = next_pending(v)
    led39 = 'ARRAY[' + ', '.join(lit(x) for x in M.VERSIONS39) + ']'
    applied4 = 'ARRAY[' + ', '.join(lit(x) for x in M.APPLIED4) + ']::text[]'
    texts = [(f'mig-{u}', TRANSPORT + '\n' + M.TEXT[u] + '\n' + LEDGER(u)) for u in prev] + [(f'apply-{v}', APPLY[v]), ('pc', strip_stmt(POSTCHECK[v])), ('measure', measure_sql(v))]
    if v == '20261116100000':
        texts.append(('guard', GUARD[v]))
    tx = ''.join(f"INSERT INTO s4272_txt VALUES ({lit(k)}, {dq(f't4272_{n}', t)});\n" for n, (k, t) in enumerate(texts))
    fp = ', '.join(f"{lit(s)}, (SELECT pg_catalog.md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(s)}))" for s in E5)
    fp += (", 'scim_tokens policy USING md5', (SELECT pg_catalog.md5(pg_catalog.pg_get_expr(y.polqual, y.polrelid)) FROM pg_catalog.pg_policy y "
           "WHERE y.polrelid = pg_catalog.to_regclass('public.scim_tokens') AND y.polname = 'IT admins can manage SCIM tokens')"
           ", 'server_version_num', pg_catalog.current_setting('server_version_num')"
           ", 'role mcp_reader', EXISTS (SELECT 1 FROM pg_catalog.pg_roles r WHERE r.rolname = 'mcp_reader')"
           ", 'bucket cloud-deal-files', EXISTS (SELECT 1 FROM storage.buckets b WHERE b.id = 'cloud-deal-files')")
    pre = ''.join(f"""  BEGIN
    EXECUTE (SELECT t FROM s4272_txt WHERE k = {lit('mig-' + u)});
  EXCEPTION WHEN OTHERS THEN
    RAISE EXCEPTION '{REFUSE['prereq']}{u}: %', SQLERRM;
  END;
""" for u in prev)
    sender = v == '20261116100000'
    pre = pre or '  NULL;\n'
    variant_expr = ("CASE WHEN fp->>'public._sender_rule_set_invalid(jsonb)' = " + lit(SENDER_REPO_MD5) + " THEN 'repo_body' ELSE 'production_body' END"
                    if sender else "'production_body'::text")
    cond = "(SELECT v #>> '{}' FROM s4272_out WHERE k = 'variant') = 'repo_body'" if sender else 'false'
    apply_block = f"""  IF {cond} THEN
    -- the database's body is the migration text's, not production's: the guard refuses (recorded above); the rest of
    -- the wrapper (everything after the guard) is applied so the post-check and the controls still run
    w := (SELECT t FROM s4272_txt WHERE k = {lit('apply-' + v)});
    g := (SELECT t FROM s4272_txt WHERE k = 'guard');
    IF pg_catalog.length(w) - pg_catalog.length(pg_catalog.replace(w, g, '')) <> pg_catalog.length(g) THEN
      RAISE EXCEPTION 'stage-4272: the guard is not exactly once in the wrapper';
    END IF;
    EXECUTE pg_catalog.replace(w, g, '');
  ELSE
    EXECUTE (SELECT t FROM s4272_txt WHERE k = {lit('apply-' + v)});
  END IF;
"""
    ctl = ''
    for n, c in enumerate(CONTROLS[v]):
        ctl += f"""  got := NULL;
  BEGIN
    BEGIN
      EXECUTE {dq(f'c4272_{n}', c['sql'])};
    EXCEPTION WHEN OTHERS THEN
      got := pg_catalog.jsonb_build_object('control_failed', SQLERRM);
      RAISE EXCEPTION '{UNDO}';
    END;
    BEGIN
      EXECUTE 'SELECT pg_catalog.row_to_json(q)::text FROM (' || (SELECT t FROM s4272_txt WHERE k = 'pc') || ') q' INTO r;
      got := pg_catalog.jsonb_build_object('row', r::jsonb);
    EXCEPTION WHEN OTHERS THEN
      got := pg_catalog.jsonb_build_object('error', SQLERRM);
    END;
    RAISE EXCEPTION '{UNDO}';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> '{UNDO}' THEN RAISE; END IF;
  END;
  INSERT INTO s4272_out VALUES ({lit(f'control {n + 1}')}, got);
"""
    sql = f"""-- stage-{v}-nas.sql (generated by {REL}/gen.py; do not hand-edit)
-- DRY-RUN (NAS) DATABASE ONLY, at production's starting state: the migration ledger holds exactly the four lines
--   production has of apply-order.txt ({', '.join(M.APPLIED4)}) and none of the other 35; anything else refuses.
-- ONE call that ends in RAISE: the transaction rolls back and nothing persists. An answer that is not an error COMMITTED:
--   stop and report. Read with: python3 {REL}/gen.py report <answer>   (predictions: {REL}/PREDICTIONS.txt)
-- Order: guard -> state reader (records the pre-state fingerprints) -> the earlier pending lines, each as its migration
--   text and ledger row ({', '.join(prev) or 'none'}) -> two wrong pre-states, each refused by apply-{v}.sql with its exact text and
--   undone (the own ledger row present; the ledger row of {nxt} present) -> apply-{v}.sql -> the post-check GREEN ->
--   {len(CONTROLS[v])} controls, each applied, the post-check RED, undone -> the post-check GREEN again -> the deparsed texts
--   read back -> RAISE '{RESULT_TAG.strip()} <json>'.
-- Embeds, byte for byte: apply-{v}.sql (md5 {md5(APPLY[v])}); postcheck-{v}.sql (md5 {md5(POSTCHECK[v])});
--   the migration texts of {', '.join(f'{u} (md5 {M.FILE_MD5[u]})' for u in prev) or 'no earlier line'}.
{GUARD_SQL}{tx}DO $read4272s$
DECLARE led text[]; fp jsonb;
BEGIN
  led := ARRAY(SELECT m.version FROM supabase_migrations.schema_migrations m WHERE m.version = ANY ({led39}) ORDER BY m.version);
  fp := pg_catalog.jsonb_build_object({fp});
  IF led IS DISTINCT FROM {applied4} THEN
    RAISE EXCEPTION '{REFUSE['state']}%', pg_catalog.jsonb_build_object('ledger', led, 'fingerprints', fp)::text;
  END IF;
  INSERT INTO s4272_out VALUES ('fingerprints', fp);
  INSERT INTO s4272_out VALUES ('variant', pg_catalog.to_jsonb({variant_expr}));
END
$read4272s$;
DO $prereq4272s$
BEGIN
{pre}END
$prereq4272s$;
DO $probe4272s$
DECLARE e text; led boolean;
BEGIN
  e := NULL;
  BEGIN
    INSERT INTO supabase_migrations.schema_migrations (version, name, statements) VALUES ({lit(v)}, 'stage-4272 probe', ARRAY[]::text[]);
    BEGIN
      EXECUTE (SELECT t FROM s4272_txt WHERE k = {lit('apply-' + v)});
      e := 'NOT REFUSED';
    EXCEPTION WHEN OTHERS THEN
      e := SQLERRM;
    END;
    RAISE EXCEPTION '{UNDO}';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> '{UNDO}' THEN RAISE; END IF;
  END;
  INSERT INTO s4272_out VALUES ('refused_already', pg_catalog.to_jsonb(e));
  e := NULL;
  BEGIN
    INSERT INTO supabase_migrations.schema_migrations (version, name, statements) VALUES ({lit(nxt)}, 'stage-4272 probe', ARRAY[]::text[]);
    BEGIN
      EXECUTE (SELECT t FROM s4272_txt WHERE k = {lit('apply-' + v)});
      e := 'NOT REFUSED';
    EXCEPTION WHEN OTHERS THEN
      e := SQLERRM;
    END;
    RAISE EXCEPTION '{UNDO}';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> '{UNDO}' THEN RAISE; END IF;
  END;
  INSERT INTO s4272_out VALUES ('refused_differs', pg_catalog.to_jsonb(e));
  e := NULL;
  BEGIN
    EXECUTE (SELECT t FROM s4272_txt WHERE k = {lit('apply-' + v)});
    RAISE EXCEPTION '{UNDO}';
  EXCEPTION WHEN OTHERS THEN
    e := SQLERRM;
  END;
  INSERT INTO s4272_out VALUES ('{"refused_repo_body" if sender else "dry_apply"}', pg_catalog.to_jsonb(e));
  led := EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = ANY (ARRAY[{lit(v)}, {lit(nxt)}]));
  INSERT INTO s4272_out VALUES ('after_probes_ledger_rows', pg_catalog.to_jsonb(led));
END
$probe4272s$;
DO $apply4272s$
DECLARE w text; g text;
BEGIN
{apply_block}END
$apply4272s$;
DO $green4272s$
DECLARE r text;
BEGIN
{run_pc('postcheck_green', 'pc')}END
$green4272s$;
DO $ctl4272s$
DECLARE r text; got jsonb;
BEGIN
{ctl}END
$ctl4272s$;
DO $after4272s$
DECLARE r text;
BEGIN
{run_pc('postcheck_after', 'pc')}  BEGIN
    EXECUTE (SELECT t FROM s4272_txt WHERE k = 'measure') INTO r;
    INSERT INTO s4272_out VALUES ('measured', r::jsonb);
  EXCEPTION WHEN OTHERS THEN
    INSERT INTO s4272_out VALUES ('measured', pg_catalog.jsonb_build_object('error', SQLERRM));
  END;
END
$after4272s$;
DO $end4272s$
BEGIN
  RAISE EXCEPTION '{RESULT_TAG}%', (SELECT pg_catalog.jsonb_object_agg(k, v) FROM s4272_out)::text;
END
$end4272s$;
"""
    return sql


STAGE = {v: stage(v) for v in M.HELD}


def today_stage():
    led39 = 'ARRAY[' + ', '.join(lit(x) for x in M.VERSIONS39) + ']'
    texts = [(f'apply-{u}', APPLY[u]) for u in M.WRAPPED] + [(f'pc-{u}', strip_stmt(POSTCHECK[u])) for u in M.HELD]
    tx = ''.join(f"INSERT INTO s4272_txt VALUES ({lit(k)}, {dq(f't4272_{n}', t)});\n" for n, (k, t) in enumerate(texts))
    refusals = ''.join(f"""  e := NULL;
  BEGIN
    EXECUTE (SELECT t FROM s4272_txt WHERE k = {lit('apply-' + u)});
    e := 'NOT REFUSED';
    RAISE EXCEPTION '{UNDO}';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> '{UNDO}' THEN e := SQLERRM; END IF;
  END;
  INSERT INTO s4272_out VALUES ({lit('refused ' + u)}, pg_catalog.to_jsonb(e));
""" for u in M.WRAPPED)
    pcs = ''.join(run_pc(f'postcheck {u}', f'pc-{u}') for u in M.HELD)
    ctl = ''
    for u in M.HELD:
        for n, c in enumerate(CONTROLS[u]):
            if not c['survives']:
                continue
            ctl += f"""  got := NULL; bef := NULL;
  BEGIN
    BEGIN
      EXECUTE 'SELECT pg_catalog.row_to_json(q)::text FROM (' || (SELECT t FROM s4272_txt WHERE k = {lit('pc-' + u)}) || ') q' INTO r;
      bef := pg_catalog.jsonb_build_object('row', r::jsonb);
    EXCEPTION WHEN OTHERS THEN
      bef := pg_catalog.jsonb_build_object('error', SQLERRM);
    END;
    BEGIN
      EXECUTE {dq(f'c4272_{u}_{n}', c['sql'])};
    EXCEPTION WHEN OTHERS THEN
      got := pg_catalog.jsonb_build_object('control_failed', SQLERRM);
      RAISE EXCEPTION '{UNDO}';
    END;
    BEGIN
      EXECUTE 'SELECT pg_catalog.row_to_json(q)::text FROM (' || (SELECT t FROM s4272_txt WHERE k = {lit('pc-' + u)}) || ') q' INTO r;
      got := pg_catalog.jsonb_build_object('row', r::jsonb);
    EXCEPTION WHEN OTHERS THEN
      got := pg_catalog.jsonb_build_object('error', SQLERRM);
    END;
    RAISE EXCEPTION '{UNDO}';
  EXCEPTION WHEN OTHERS THEN
    IF SQLERRM <> '{UNDO}' THEN RAISE; END IF;
  END;
  INSERT INTO s4272_out VALUES ({lit(f'control {u} {n + 1}')}, pg_catalog.jsonb_build_object('before', bef, 'after', got));
"""
    return f"""-- stage-today-nas.sql (generated by {REL}/gen.py; do not hand-edit)
-- DRY-RUN (NAS) DATABASE ONLY, at the hosted layout: the ledger holds every one of the 39 lines of apply-order.txt;
--   anything else refuses. ONE call that ends in RAISE: nothing persists. An answer that is not an error COMMITTED: stop.
--   Read with: python3 {REL}/gen.py report <answer>
-- What it proves on that state: (1) each of the nine apply wrappers parses and its guard refuses with the exact
--   already-applied text (the whole text is parsed before the guard runs); (2) each of the eight post-checks parses and
--   runs to the kit's answer (its MUST HOLD lines are reported, not judged: these post-checks are valid at their own
--   stage only, and later lines have changed some of their objects); (3) each control whose objects no later line
--   changes turns exactly its predicted lines red, compared with the same post-check's answer before it.
{GUARD_SQL}{tx}DO $read4272t$
DECLARE led text[];
BEGIN
  led := ARRAY(SELECT m.version FROM supabase_migrations.schema_migrations m WHERE m.version = ANY ({led39}) ORDER BY m.version);
  IF pg_catalog.cardinality(led) <> 39 THEN
    RAISE EXCEPTION '{REFUSE['state']}%', pg_catalog.jsonb_build_object('ledger_rows', pg_catalog.cardinality(led))::text;
  END IF;
  INSERT INTO s4272_out VALUES ('state', '"hosted_layout"');
END
$read4272t$;
DO $refuse4272t$
DECLARE e text;
BEGIN
{refusals}END
$refuse4272t$;
DO $pc4272t$
DECLARE r text;
BEGIN
{pcs}END
$pc4272t$;
DO $ctl4272t$
DECLARE r text; got jsonb; bef jsonb;
BEGIN
{ctl}END
$ctl4272t$;
DO $end4272t$
BEGIN
  RAISE EXCEPTION '{RESULT_TAG}%', (SELECT pg_catalog.jsonb_object_agg(k, v) FROM s4272_out)::text;
END
$end4272t$;
"""


TODAY = today_stage()

# ------------------------------------------------------------------------------------------------ undo files
def stmts_of(v, pred):
    return [raw.strip() for raw, code, spans in M.split(M.TEXT[v]) if pred(M.ws(code))]


def dependents(v):
    """later lines whose text (comments aside) names an object v creates: the undo refuses while one of them is applied"""
    st = M.live_state(v)
    per = M.PER[v]
    names = {st['fn'][s]['name'] for s in per['fn'] if s not in F.PRE_EXISTING} | set(per['tables']) | set(per['keys']) | set(per['type'])
    if per['role']:
        names.add('mcp_reader')
    if per['bucket']:
        names.add('cloud-deal-files')
    out = []
    for u in M.VERSIONS39[M.VERSIONS39.index(v) + 1:]:
        code = re.sub(r'--[^\n]*', ' ', M.TEXT[u])
        if any(re.search(r'(?<![\w-])' + re.escape(n) + r'(?![\w-])', code) for n in names):
            out.append(u)
    return out


DEPENDENTS = {v: dependents(v) for v in M.HELD}


def undo(v):
    st = M.live_state(v)
    per = M.PER[v]
    deps = DEPENDENTS[v]
    refuse = [(f'ledger {v} absent', f"EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = {lit(v)})")]
    refuse += [(f'ledger {u} present (it depends on this line)', f"NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = {lit(u)})") for u in deps]
    body = []
    if v == '20261112170000':
        refuse += [('mcp_settings.enabled is true', "NOT coalesce((SELECT bool_or(s.enabled) FROM public.mcp_settings s), false)"),
                   ('AI-app connections exist', "NOT EXISTS (SELECT 1 FROM public.mcp_connections)")]
        body.append("CREATE TABLE IF NOT EXISTS public.mcp_call_log_kept (id bigint, user_id uuid, connection_id uuid, provider text, event text, tool text,\n"
                    "  outcome text, started_at timestamptz, ended_at timestamptz, rows_returned integer, duration_ms integer, kept_at timestamptz NOT NULL DEFAULT now());")
        body.append('ALTER TABLE public.mcp_call_log_kept ENABLE ROW LEVEL SECURITY;')
        body.append('REVOKE ALL ON TABLE public.mcp_call_log_kept FROM PUBLIC, anon, authenticated;')
        body.append('INSERT INTO public.mcp_call_log_kept (id, user_id, connection_id, provider, event, tool, outcome, started_at, ended_at, rows_returned, duration_ms)\n'
                    '  SELECT id, user_id, connection_id, provider, event, tool, outcome, started_at, ended_at, rows_returned, duration_ms FROM public.mcp_call_log;')
    if v == '20261112190000':
        refuse += [('Keepr Cloud rows exist', "NOT EXISTS (SELECT 1 FROM public.member_addons) AND NOT EXISTS (SELECT 1 FROM public.cloud_deals) AND NOT EXISTS (SELECT 1 FROM public.cloud_blobs) "
                    "AND NOT EXISTS (SELECT 1 FROM public.cloud_autosave_settings WHERE enabled)"),
                   ('objects in bucket cloud-deal-files', "NOT EXISTS (SELECT 1 FROM storage.objects o WHERE o.bucket_id = 'cloud-deal-files')")]
    if per['keys']:
        arr = 'ARRAY[' + ', '.join(lit(k) for k in per['keys']) + ']'
        refuse.append(('a new feature key is on', f"NOT EXISTS (SELECT 1 FROM public.plan_features pf JOIN public.feature_definitions fd ON fd.id = pf.feature_id WHERE fd.key = ANY ({arr}) "
                       f"AND (pf.enabled OR pf.value IS DISTINCT FROM 'false')) AND NOT EXISTS (SELECT 1 FROM public.organization_plans op WHERE op.feature_overrides ?| {arr})"))
    for key in reversed(per['pol']):
        sch, t, name = key.split('.', 2)
        if key == 'public.scim_tokens.IT admins can manage SCIM tokens':
            body.append(SCIM_RESTORE)
        elif sch == 'storage':
            body.append(f'DROP POLICY IF EXISTS "{name}" ON storage.objects;')
    if per['bucket']:
        body.append("DELETE FROM storage.buckets WHERE id = 'cloud-deal-files';")
    for sig in reversed(per['fn']):
        if sig in F.PRE_EXISTING:
            continue
        f = st['fn'][sig]
        drop = f"DROP FUNCTION IF EXISTS public.{f['name']}({', '.join(M.shown_type(x) if x != 'public.mcp_gate' else x for _, x, _ in f['args'])});"
        body.append(('SET ROLE mcp_reader;\n' + drop + '\nRESET ROLE;') if f['owner'] == 'mcp_reader' else drop)
    for t in reversed(per['tables']):
        body.append(f'DROP TABLE IF EXISTS public.{t};')
    if per['type']:
        body.append('DROP TYPE IF EXISTS public.mcp_gate;')
    if per['keys']:
        arr = 'ARRAY[' + ', '.join(lit(k) for k in per['keys']) + ']'
        body.append(f'DELETE FROM public.plan_features pf USING public.feature_definitions fd WHERE fd.id = pf.feature_id AND fd.key = ANY ({arr});')
        body.append(f'DELETE FROM public.feature_definitions WHERE key = ANY ({arr});')
    if v == '20261116100000':
        body += SENDER_RESTORE
    if per['role']:
        body += ['REVOKE authenticated FROM mcp_reader;', 'DROP ROLE mcp_reader;']
    body.append(f"DELETE FROM supabase_migrations.schema_migrations WHERE version = {lit(v)};")
    left = []
    for sig in per['fn']:
        if sig not in F.PRE_EXISTING:
            left.append((f'fn {sig} still exists', f"pg_catalog.to_regprocedure({lit(sig)}) IS NULL"))
    for t in per['tables']:
        left.append((f'relation public.{t} still exists', f"pg_catalog.to_regclass({lit('public.' + t)}) IS NULL"))
    if per['role']:
        left.append(('role mcp_reader still exists', "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles r WHERE r.rolname = 'mcp_reader')"))
    for k in per['keys']:
        left.append((f'feature {k} still exists', f"NOT EXISTS (SELECT 1 FROM public.feature_definitions fd WHERE fd.key = {lit(k)})"))
    if v == '20261116100000':
        left.append(('fn public._sender_rule_set_invalid(jsonb) body not restored', body_is('public._sender_rule_set_invalid(jsonb)', SENDER_REPO_MD5)))
    if v == '20261116120000':
        left.append(('policy scim_tokens USING not restored', "(SELECT pg_catalog.md5(pg_catalog.pg_get_expr(y.polqual, y.polrelid)) FROM pg_catalog.pg_policy y "
                     "WHERE y.polrelid = pg_catalog.to_regclass('public.scim_tokens') AND y.polname = 'IT admins can manage SCIM tokens') = " + lit(M.SCIM_QUAL_OLD_MD5)))
    left.append((f'ledger {v} still present', f"NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = {lit(v)})"))
    guard_sql = replace_once(R.guard(f'undo{v}', refuse[1:], f'undo-{v} refused: the ledger row {v} is absent; nothing was changed',
                                     f'undo-{v} refused: %; nothing was changed'),
                             f"IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = 'undo{v}') THEN",
                             f"IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = {lit(v)}) THEN")
    check_sql = replace_once(R.guard(f'undone{v}', left, 'never', f'undo-{v} incomplete: %; the call rolls back'),
                             f"  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = 'undone{v}') THEN\n    RAISE EXCEPTION 'never';\n  END IF;\n", '')
    head = (f"-- undo-{v}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
            f"-- UNTESTED: never run on any database. Not a rollback proven for production; read it again before any use.\n"
            f"-- Reverses migration supabase/migrations/{M.FILE[v]} (file md5 {M.FILE_MD5[v]}), derived from that text:\n"
            f"--   {UNDO_WHAT[v]}\n"
            f"-- One call, one transaction. Refuses, changing nothing, while: the ledger row {v} is absent"
            + (f'; a later line that names its objects is applied ({", ".join(deps)})' if deps else '')
            + (f'; {"; ".join(x for x, _ in refuse[1 + len(deps):])}' if len(refuse) > 1 + len(deps) else '') + ".\n"
            f"-- Ends with a check that raises (rolling everything back) when anything it removes is still there.\n\n")
    return head + "SET LOCAL lock_timeout = '3s';\n\n" + guard_sql + '\n' + '\n'.join(body) + '\n\n' + check_sql


UNDO_WHAT = {
    '20261112170000': 'copies mcp_call_log into a new table mcp_call_log_kept, then drops the 25 functions, the 9 tables (and their sequence), the type mcp_gate and the role mcp_reader.',
    '20261112180000': 'deletes the plan rows and the feature definitions of cloud_autosave and cloud_autosave_assignable.',
    '20261112190000': 'drops the two storage.objects policies, deletes the bucket row, drops the 22 functions and the 9 tables. The 13 earlier signatures this file drops are not re-created.',
    '20261114110000': 'drops the 14 functions. The widened CHECKs on mcp_call_log are kept (rows written under them stay valid).',
    '20261114130000': 'drops cloud_list_install_rows.',
    '20261114140000': 'deletes the plan rows and the feature definition of beta_updates.',
    '20261116100000': 'restores _sender_rule_set_invalid(jsonb) from 20261107235503 (body md5 ' + SENDER_REPO_MD5 + '), its REVOKE and COMMENT. That is the text in the repository; production\'s body before this line has md5 8cd72ab815f240b3dc5609ec960332a7.',
    '20261116120000': 'restores the scim_tokens policy USING text of 20261014002359 (role = \'it_admin\').',
}
_T4175 = M.rd('supabase/migrations/20261107235503_backlog_4175_sender_rule_sets.sql')
SENDER_RESTORE = [raw.strip() for raw, code, spans in M.split(_T4175)
                  if re.match(r'\s*(CREATE OR REPLACE FUNCTION|REVOKE EXECUTE ON FUNCTION|COMMENT ON FUNCTION) public\._sender_rule_set_invalid\(', code, re.I)]
assert len(SENDER_RESTORE) == 3 and md5(SENDER_RESTORE[0][SENDER_RESTORE[0].index('$fn$') + 4:SENDER_RESTORE[0].rindex('$fn$')]) == SENDER_REPO_MD5
SENDER_RESTORE = [s if s.startswith('CREATE') else s for s in SENDER_RESTORE]
SENDER_RESTORE[0] = SENDER_RESTORE[0][SENDER_RESTORE[0].index('CREATE OR REPLACE FUNCTION'):]
_T3917 = M.rd([f'supabase/migrations/{f}' for f in sorted(os.listdir(M.MIGDIR)) if f.startswith('20261014002359_')][0])
_scim = [raw.strip() for raw, code, spans in M.split(_T3917) if re.match(r'\s*ALTER POLICY "IT admins can manage SCIM tokens" ON public\.scim_tokens', code)]
assert len(_scim) == 1
SCIM_RESTORE = _scim[0]
assert M.ws(SCIM_RESTORE).endswith("AND token_manager.role = 'it_admin' AND public.member_status_grants_access(token_manager.license_status)));")
UNDO_TEXT = {v: undo(v) for v in M.HELD}

# ------------------------------------------------------------------------------------------------ predictions
def green_rep(v):
    return ''


def predictions():
    out = [f'# PREDICTIONS.txt (generated by {REL}/gen.py; do not hand-edit). Written before any send of these files.',
           '# `gen.py report <answer>` is OK only when every line below holds for that stage; anything else is FAIL.',
           '# R = the green run\'s report_only text (predicted \'\' for every file; reported verbatim, not required: the REPORT ONLY',
           '#   rows are the service_role grants, which Supabase\'s default privileges set and the files do not).', '']
    for v in M.HELD:
        nxt = next_pending(v)
        out.append(f'== stage-{v}-nas.sql (md5 {md5(STAGE[v])}); post-check md5 {md5(POSTCHECK[v])}; apply md5 {md5(APPLY[v])}')
        out.append(f'refused_already   {refuse_already(v)}')
        out.append(f'refused_differs   {refuse_differs(v, differs_ids(v, "production_body"))}')
        if v == '20261116100000':
            out.append(f'                  repo_body: {refuse_differs(v, differs_ids(v, "repo_body"))}')
        if v == '20261116100000':
            out.append(f'variant           production_body | repo_body (the body md5 of _sender_rule_set_invalid the database has: {E5["public._sender_rule_set_invalid(jsonb)"]} | {SENDER_REPO_MD5})')
            out.append(f'refused_repo_body production_body: {UNDO}; repo_body: {refuse_differs(v, ["fn public._sender_rule_set_invalid(jsonb) body"])}')
        else:
            out.append(f'dry_apply         {UNDO}   (the wrapper, its in-call post-check included, applied in a sub-transaction and undone)')
        out.append('after_probes_ledger_rows false')
        out.append('green             {"row": {"postcheck": "ok", "report_only": R}}; postcheck_after equals it')
        for n, c in enumerate(CONTROLS[v]):
            out.append(f'control {n + 1}         {c["name"]}: {{"error": "{red_text(v, c["must"], "<R or none>")}"}}')
        out.append('measured          MEASURE ON NAS: each read-back equals the predicted text below (a difference is a stop):')
        for k, t in MEASURED_PRED[v].items():
            out.append(f'  {k} = {json.dumps(t)}')
        out.append('')
    out.append(f'== stage-today-nas.sql (md5 {md5(TODAY)})')
    for u in M.WRAPPED:
        out.append(f'refused {u}  {refuse_already(u)}')
    out.append('postcheck <v>     {"row": {"postcheck": "ok", ...}} or an error starting \'invalid input syntax for type integer: "POSTCHECK <v> FAILED: \' (reported, not judged)')
    for v in M.HELD:
        for n, c in enumerate(CONTROLS[v]):
            if c['survives']:
                out.append(f'control {v} {n + 1}  {c["name"]}: after = before plus exactly these MUST HOLD lines (a line already failing before must change): {c["must"]}')
    out.append('')
    out.append('# Controls not on today\'s NAS database (a later line changes or names their objects; they run only in the stage at their own line):')
    for v in M.HELD:
        for n, c in enumerate(CONTROLS[v]):
            if not c['survives']:
                out.append(f'#   {v} control {n + 1} ({c["name"]}): {c["why_not"][0][0]} names {c["why_not"][0][1]}')
    return '\n'.join(out) + '\n'


PREDICTIONS = predictions()


# ------------------------------------------------------------------------------------------------ the reader
def unwrap(raw):
    """backlog-4257-prod/gen.py unwrap(): drop 'kt-sql: ' status lines; take the Management API's message"""
    text = '\n'.join(l for l in raw.replace('\r\n', '\n').split('\n') if not l.startswith('kt-sql: ')).strip()
    try:
        body = json.loads(text)
    except ValueError:
        return text
    if isinstance(body, dict) and isinstance(body.get('message'), str):
        return body['message']
    if isinstance(body, list):
        return 'COMMITTED-ROWS ' + text
    return text


def result_of(raw):
    raw = unwrap(raw)
    if raw.startswith('COMMITTED-ROWS '):
        return None, 'COMMITTED? the answer is rows, not an error: stop and report'
    for name, t in REFUSE.items():
        if t in raw:
            return None, f'REFUSED ({name}): {raw[raw.index(t):][:400]}'
    i = raw.find(RESULT_TAG)
    if i < 0:
        return None, 'no result marker in the answer' if ('ERROR' in raw or 'error' in raw.lower()) else 'COMMITTED? the answer is not an error: stop and report'
    try:
        res, _ = json.JSONDecoder().raw_decode(raw[i + len(RESULT_TAG):].strip())
    except ValueError as e:
        return None, f'result JSON unreadable: {e}'
    return (res, None) if isinstance(res, dict) else (None, 'result is not an object')


def all_ids(v):
    return [r[0] for r in ROWS[v]]


def lines_of(v, err):
    """{id: line} of a FAILED answer's MUST HOLD part, split on the known ids (a want text may itself contain ' | ')"""
    head = ERR_HEAD.format(v=v)
    if not err.startswith(head):
        return None
    must = err[len(head):].split(' || REPORT ONLY: ')[0]
    pos = []
    for i in all_ids(v):
        for m in re.finditer(re.escape(i + ': want '), must):
            if m.start() == 0 or must[max(0, m.start() - 3):m.start()] == ' | ':
                pos.append((m.start(), i))
    pos.sort()
    out = {}
    for n, (p, i) in enumerate(pos):
        end = pos[n + 1][0] - 3 if n + 1 < len(pos) else len(must)
        out[i] = must[p:end]
    return out


def report_stage(v, res):
    bad, info = [], []
    nxt = next_pending(v)
    fp = res.get('fingerprints', {})
    for sig, want in E5.items():
        got = fp.get(sig)
        if got != want:
            known = sig == 'public._sender_rule_set_invalid(jsonb)' and got == SENDER_REPO_MD5
            info.append(f"fingerprint {sig}: {got} (production {want})" + (' — the repository text\'s body (known)' if known else ''))
            if not known:
                bad.append(f'fingerprint {sig} differs from production: {got}')
    if fp.get('scim_tokens policy USING md5') != M.SCIM_QUAL_OLD_MD5:
        bad.append(f"fingerprint scim_tokens USING: {fp.get('scim_tokens policy USING md5')}")
    if fp.get('role mcp_reader') is not False or fp.get('bucket cloud-deal-files') is not False:
        bad.append('fingerprint: role mcp_reader or the bucket already present')
    info.append(f"server_version_num {fp.get('server_version_num')} (production 170006)")
    variant = res.get('variant')
    if v == '20261116100000':
        if variant not in ('production_body', 'repo_body'):
            bad.append(f'variant {variant!r}')
        want_rb = UNDO if variant == 'production_body' else refuse_differs(v, ['fn public._sender_rule_set_invalid(jsonb) body'])
        if res.get('refused_repo_body') != want_rb:
            bad.append(f"refused_repo_body: {res.get('refused_repo_body')!r}")
    elif res.get('dry_apply') != UNDO:
        bad.append(f"dry_apply: {res.get('dry_apply')!r}")
    if res.get('refused_already') != refuse_already(v):
        bad.append(f"refused_already: {res.get('refused_already')!r}")
    if res.get('refused_differs') != refuse_differs(v, differs_ids(v, variant)):
        bad.append(f"refused_differs: {res.get('refused_differs')!r}")
    if res.get('after_probes_ledger_rows') is not False:
        bad.append('ledger rows left after the probes')
    g = res.get('postcheck_green')
    rep = None
    if isinstance(g, dict) and set(g) == {'row'} and isinstance(g['row'], dict) and g['row'].get('postcheck') == 'ok' and isinstance(g['row'].get('report_only'), str):
        rep = g['row']['report_only']
        info.append(f'green report_only {rep!r} (predicted \'\')')
    else:
        bad.append(f'green: {json.dumps(g)[:600]}')
    if res.get('postcheck_after') != g:
        bad.append(f"postcheck_after differs from green: {json.dumps(res.get('postcheck_after'))[:400]}")
    for n, c in enumerate(CONTROLS[v]):
        want = {'error': red_text(v, c['must'], rep)} if rep is not None else None
        if res.get(f'control {n + 1}') != want:
            bad.append(f"control {n + 1} ({c['name']}): {json.dumps(res.get(f'control {n + 1}'))[:600]}")
    meas = res.get('measured')
    if not isinstance(meas, dict) or 'error' in meas:
        bad.append(f'measured: {json.dumps(meas)[:400]}')
    else:
        for k, t in MEASURED_PRED[v].items():
            if meas.get(k) != t:
                bad.append(f'MEASURE ON NAS differs: {k}: predicted {json.dumps(t)}, measured {json.dumps(meas.get(k))}')
    extra = set(res) - {'fingerprints', 'variant', 'refused_already', 'refused_differs', 'dry_apply', 'refused_repo_body', 'after_probes_ledger_rows',
                        'postcheck_green', 'postcheck_after', 'measured'} - {f'control {n + 1}' for n in range(len(CONTROLS[v]))}
    if extra:
        bad.append(f'unexpected keys {sorted(extra)}')
    return bad, info


def report_today(res):
    bad, info = [], []
    if res.get('state') != 'hosted_layout':
        bad.append(f"state {res.get('state')!r}")
    for u in M.WRAPPED:
        if res.get(f'refused {u}') != refuse_already(u):
            bad.append(f"refused {u}: {res.get(f'refused {u}')!r}")
    for v in M.HELD:
        a = res.get(f'postcheck {v}')
        if isinstance(a, dict) and set(a) == {'row'} and isinstance(a['row'], dict) and a['row'].get('postcheck') == 'ok':
            info.append(f'postcheck {v}: ok, report_only {a["row"].get("report_only")!r}')
        elif isinstance(a, dict) and set(a) == {'error'} and lines_of(v, a['error']) is not None:
            info.append(f'postcheck {v}: FAILED on {len(lines_of(v, a["error"]))} line(s): {C(lines_of(v, a["error"]))}')
        else:
            bad.append(f'postcheck {v}: neither ok nor a FAILED answer: {json.dumps(a)[:400]}')
        for n, c in enumerate(CONTROLS[v]):
            key = f'control {v} {n + 1}'
            if not c['survives']:
                if key in res:
                    bad.append(f'{key} present but not a survivor')
                continue
            o = res.get(key)
            if not isinstance(o, dict) or set(o) != {'before', 'after'}:
                bad.append(f'{key}: {json.dumps(o)[:300]}')
                continue
            bef, aft = o['before'], o['after']
            bl = {} if bef == {'row': bef.get('row')} and isinstance(bef.get('row'), dict) and bef['row'].get('postcheck') == 'ok' else lines_of(v, bef.get('error', '')) if isinstance(bef, dict) else None
            al = lines_of(v, aft.get('error', '')) if isinstance(aft, dict) and 'error' in aft else None
            if bl is None or al is None:
                bad.append(f'{key}: unreadable before/after {json.dumps(o)[:400]}')
                continue
            pred = {ln.split(': want ')[0]: ln for ln in c['must']}
            ok = set(al) == set(bl) | set(pred)
            for i, ln in pred.items():
                ok = ok and ((i not in bl and al.get(i) == ln) or (i in bl and al.get(i) != bl.get(i)))
            ok = ok and all(al.get(i) == bl[i] for i in bl if i not in pred)
            if not ok:
                bad.append(f'{key} ({c["name"]}): before {C(bl)} after {json.dumps(al)[:600]}')
    return bad, info


def report(raw):
    res, err = result_of(raw)
    if err:
        return False, [err]
    if res.get('state') == 'hosted_layout':
        bad, info = report_today(res)
        return not bad, info + [f'FAIL {b}' for b in bad]
    # which stage: the controls present name it
    for v in M.HELD:
        if set(f'control {n + 1}' for n in range(len(CONTROLS[v]))) <= set(res) and f'control {len(CONTROLS[v]) + 1}' not in res \
                and res.get('refused_already', '').startswith(f'apply-{v} '):
            bad, info = report_stage(v, res)
            return not bad, [f'stage {v}'] + info + [f'FAIL {b}' for b in bad]
    return False, ['the answer names no stage of this folder']


# ------------------------------------------------------------------------------------------------ static rules
def static_problems(files):
    p = []
    # texts written elsewhere and embedded byte for byte: the migrations, the restored statements, the 4257 post-check
    embedded = [M.TEXT[v] for v in M.WRAPPED] + [POSTCHECK[M.NINTH], strip_stmt(POSTCHECK[M.NINTH])] + SENDER_RESTORE + [SCIM_RESTORE]
    for name, text in files.items():
        if '@@' in text:
            p.append(f'{name}: an unsubstituted @@ token')
        if re.search(r'\{(?:REFUSE|V|v|u|n|SWEEP|lit|dq|RESULT_TAG|UNDO|REL|tag|cond|pre|tx|fp|ctl|led39|applied4|variant_expr)\b[^}]*\}', text):
            p.append(f'{name}: an unsubstituted template token')
        if not name.endswith('.sql'):
            continue
        rest = text
        for e in embedded:
            rest = rest.replace(e, '')
        rest = re.sub(r"'(?:[^']|'')*'", "''", rest)
        rest = re.sub(r'--[^\n]*', '', rest)
        if '{' in rest or '}' in rest:
            p.append(f'{name}: a brace outside a quoted text or an embedded file')
        if re.search(r'VALUES\s*\)', rest):
            p.append(f'{name}: an empty VALUES list')
    for v in M.WRAPPED:
        a = files.get(f'apply-{v}.sql')
        if a is None:
            continue
        if a.count(M.TEXT[v]) != 1 or a.count(POSTCHECK[v]) != 1 or a.count(GUARD[v]) != 1:
            p.append(f'apply-{v}.sql: the migration text or the post-check is not exactly once')
        if GUARD[v].count(lit(refuse_already(v))) != 1:
            p.append(f'apply-{v}.sql: the already-applied refusal text is not exactly once')
        g = GUARD[v]
        for m in re.finditer(r'\b(?:FROM|JOIN)\s+(public|storage)\.(\w+)', g):
            if f'{m.group(1)}.{m.group(2)}' not in ('public.feature_definitions', 'public.organization_plans', 'storage.buckets'):
                p.append(f'apply-{v}.sql: the guard reads {m.group(1)}.{m.group(2)}, which the state it is sent in may not have')
    p += guard_ledger_problems()
    for v in M.HELD:
        s = files.get(f'stage-{v}-nas.sql')
        if s is None:
            continue
        for k_, t in REFUSE.items():
            if t not in s and not (k_ == 'prereq' and v == M.HELD[0]):
                p.append(f'stage-{v}-nas.sql: refusal text missing: {t}')
        if not s.rstrip().endswith(f"RAISE EXCEPTION '{RESULT_TAG}%', (SELECT pg_catalog.jsonb_object_agg(k, v) FROM s4272_out)::text;\nEND\n$end4272s$;"):
            p.append(f'stage-{v}-nas.sql: does not end in its result RAISE')
        if f'stage-{v}-nas.sql (md5 {md5(s)})' not in files.get('PREDICTIONS.txt', ''):
            p.append(f'stage-{v}-nas.sql: PREDICTIONS.txt does not name its md5')
    if 'stage-today-nas.sql' in files and f'stage-today-nas.sql (md5 {md5(files["stage-today-nas.sql"])})' not in files.get('PREDICTIONS.txt', ''):
        p.append('stage-today-nas.sql: PREDICTIONS.txt does not name its md5')
    for v in M.HELD:
        u = files.get(f'undo-{v}.sql')
        if u is not None and 'UNTESTED' not in (u.split('\n') + ['', ''])[1]:
            p.append(f'undo-{v}.sql: not marked UNTESTED in its header')
    return p


def guard_ledger_problems(checks=None):
    """each wrapper's ledger checks, evaluated on the ledger the production run has when that wrapper is sent: the four
    lines production already has plus every earlier pending line of the nine"""
    out = []
    for v in M.WRAPPED:
        led = set(M.APPLIED4) | set(M.WRAPPED[:M.WRAPPED.index(v)])
        for i, _ in (checks or pre_checks)(v):
            m = re.fullmatch(r'ledger (\d{14}) (absent|present)', i)
            if m and ((m.group(2) == 'absent') == (m.group(1) not in led)):
                out.append(f'apply-{v}.sql: the guard refuses on the production run: {i}')
    return out


# ------------------------------------------------------------------------------------------------ manifest, readme
def manifest(files):
    lines = [f'# MANIFEST.txt (generated by {REL}/gen.py; do not hand-edit)', '# file | md5 | what it is']
    for v in M.WRAPPED:
        lines.append(f'{REL}/apply-{v}.sql | {md5(APPLY[v])} | apply wrapper, line {M.VERSIONS39.index(v) + 8} (embeds migration md5 {M.FILE_MD5[v]})')
    for v in M.WRAPPED:
        lines.append(f'{PC_PATH[v]} | {md5(POSTCHECK[v])} | post-check right after {v}')
    for v in M.HELD:
        lines.append(f'{REL}/stage-{v}-nas.sql | {md5(STAGE[v])} | NAS stage (production starting state)')
    lines.append(f'{REL}/stage-today-nas.sql | {md5(TODAY)} | NAS stage (hosted layout)')
    for v in M.HELD:
        lines.append(f'{REL}/undo-{v}.sql | {md5(UNDO_TEXT[v])} | undo, UNTESTED')
    return '\n'.join(lines) + '\n'


CLASSES = {**{f'apply-{v}.sql': 'commits' for v in M.WRAPPED}, **{f'postcheck-{v}.sql': 'commits' for v in M.HELD},
           **{f'stage-{v}-nas.sql': 'rolled_back' for v in M.HELD}, 'stage-today-nas.sql': 'rolled_back',
           **{f'undo-{v}.sql': 'commits' for v in M.HELD}}


def readme():
    rows = []
    for v in M.HELD:
        r = ROWS[v]
        n_must = sum(1 for x in r if x[1])
        rows.append(f'| {M.VERSIONS39.index(v) + 8} | `{v}` | {README_LINE[v]} | {n_must} | {len(r) - n_must} | {len(CONTROLS[v])} |')
    cls = '\n'.join(f'| `{f}` | {k} |' for f, k in sorted(CLASSES.items()))
    return f"""# Production check files for apply-order lines 8-20

Generated by `gen.py` from the migration texts; do not hand-edit (`python3 gen.py check` fails on any difference). The model
reads every top-level statement of the eight files and stops on a statement shape it does not know.

## Order (supabase/tests/backlog-4263-prod/apply-order.txt, lines 8-20)

Send each apply file in this order, one call each; read its answer (the post-check's row). Lines 11-14 are already on
production and have no file here.

| Line | Version | Post-check asserts | MUST HOLD | REPORT ONLY | NAS controls |
|---|---|---|---|---|---|
{chr(10).join(rows)}
| 20 | `20261117120000` | `../backlog-4257-prod/postcheck-20261117120000.sql` | 30 | 2 | (its own stage) |

## Files

| File | What it is |
|---|---|
| `apply-<v>.sql` | One call: `SET LOCAL lock_timeout = '3s'`, the pre-state guard, the migration text unchanged, its ledger row, then the post-check. The guard refuses, changing nothing, with `apply-<v> refused: already applied (ledger row <v> present); nothing was changed` when the ledger row exists, otherwise with `apply-<v> refused: pre-state differs: <ids>; nothing was changed`. It checks: every earlier line of apply-order and the four lines production already has in the ledger, and no later pending line; server version 16 or later; none of the objects the file creates present; and the bodies of the existing functions the file relies on or replaces at production's md5 (`_org_feature_allowed`, `member_status_grants_access`, `org_billing_service_off` for 20261112190000; `get_org_features` for 20261114140000; `_sender_rule_set_invalid` for 20261116100000; `_learn_pilot_report_invalid` for 20261117120000), and the scim_tokens policy at its prior USING text for 20261116120000. |
| `postcheck-<v>.sql` | Read-only, one SELECT, the kit's answer contract. Valid right after line `<v>` only. For each object the file creates or changes: functions (body md5, owner, security, volatility, language, config, result type and text, set-returning, argument names, types and defaults, strict, leakproof, parallel, kind, EXECUTE for PUBLIC, anon, authenticated, service_role, mcp_reader and any other role, comment); tables (kind, owner, RLS, forced RLS, triggers, policies, column list, each column's type, nullability, default and identity, constraint list, column grants, grants per role); constraints (columns, check literals, foreign key target and actions, deferrability, validity); indexes (table, unique, method, keys with direction, predicate); policies (command, roles, permissive, USING and WITH CHECK text md5); the role mcp_reader (attributes, memberships, inherit and set options); the type mcp_gate; schema CREATE; the bucket; the feature definitions and their plan rows; the seeded rows; the functions named `mcp_`/`cloud_` executable by PUBLIC, anon or authenticated; the ledger row; and the dark state (MCP off with no portal secret, every new feature key off on every plan and in no organization override, no add-on, no Keepr Cloud row). REPORT ONLY: the service_role grants on new tables, sequences and types, and on `_sender_rule_set_invalid`. |
| `stage-<v>-nas.sql` | Dry-run (NAS) database only, at production's starting state; ends in RAISE. See its header. |
| `stage-today-nas.sql` | Dry-run (NAS) database only, at the hosted layout; ends in RAISE. See its header. |
| `undo-<v>.sql` | UNTESTED reversal of one line, derived from its migration text; refuses while a later line that names its objects is applied. |
| `PREDICTIONS.txt` | Every predicted answer, including each MEASURE ON NAS text. |
| `MANIFEST.txt` | Every file a run sends, with its md5. |

## Call classes

| File | Class |
|---|---|
{cls}
"""


FILES = {**{f'postcheck-{v}.sql': POSTCHECK[v] for v in M.HELD}, **{f'apply-{v}.sql': APPLY[v] for v in M.WRAPPED},
         **{f'stage-{v}-nas.sql': STAGE[v] for v in M.HELD}, 'stage-today-nas.sql': TODAY,
         **{f'undo-{v}.sql': UNDO_TEXT[v] for v in M.HELD}, 'PREDICTIONS.txt': PREDICTIONS}
FILES['MANIFEST.txt'] = manifest(FILES)
FILES['README.md'] = readme()


# ------------------------------------------------------------------------------------------------ selftest
def _answer(res, shape='json'):
    msg = f'Failed to run sql query: ERROR:  P0001: {RESULT_TAG}{json.dumps(res)}\nCONTEXT:  PL/pgSQL function inline_code_block line 3 at RAISE\n'
    return json.dumps({'message': msg}) if shape == 'json' else msg


def good_stage(v, rep=''):
    g = {'row': {'postcheck': 'ok', 'report_only': rep}}
    res = {'fingerprints': {**E5, 'scim_tokens policy USING md5': M.SCIM_QUAL_OLD_MD5, 'server_version_num': '170006', 'role mcp_reader': False,
                            'bucket cloud-deal-files': False},
           'variant': 'production_body', 'refused_already': refuse_already(v), 'refused_differs': refuse_differs(v, differs_ids(v, 'production_body')),
           'after_probes_ledger_rows': False, 'postcheck_green': g, 'postcheck_after': g, 'measured': dict(MEASURED_PRED[v])}
    res['refused_repo_body' if v == '20261116100000' else 'dry_apply'] = UNDO
    for n, c in enumerate(CONTROLS[v]):
        res[f'control {n + 1}'] = {'error': red_text(v, c['must'], rep)}
    return res


def good_today():
    res = {'state': 'hosted_layout', **{f'refused {u}': refuse_already(u) for u in M.WRAPPED}}
    for v in M.HELD:
        res[f'postcheck {v}'] = {'row': {'postcheck': 'ok', 'report_only': ''}}
        for n, c in enumerate(CONTROLS[v]):
            if c['survives']:
                res[f'control {v} {n + 1}'] = {'before': {'row': {'postcheck': 'ok', 'report_only': ''}}, 'after': {'error': red_text(v, c['must'], '')}}
    return res


def selftest(green_ok=False):
    cases = []
    for v in M.HELD:
        g = good_stage(v)
        cases.append((f'{v}: green', _answer(g), True))
        c1 = CONTROLS[v][0]
        cases.append((f'{v}: a control passed', _answer({**g, 'control 1': {'row': {'postcheck': 'ok', 'report_only': ''}}}), False))
        cases.append((f'{v}: a control with one more line', _answer({**g, 'control 1': {'error': red_text(v, c1['must'] + ['zz: want a, got b'], '')}}), False))
        cases.append((f'{v}: green failed', _answer({**g, 'postcheck_green': {'error': 'x'}, 'postcheck_after': {'error': 'x'}}), False))
        cases.append((f'{v}: refusal text differs', _answer({**g, 'refused_already': refuse_already(v) + ' '}), False))
        cases.append((f'{v}: guard did not refuse', _answer({**g, 'refused_differs': 'NOT REFUSED'}), False))
        k = next(iter(MEASURED_PRED[v]), None)
        if k:
            cases.append((f'{v}: a MEASURE ON NAS text differs', _answer({**g, 'measured': {**MEASURED_PRED[v], k: 'x'}}), False))
        cases.append((f'{v}: green with a report-only line, controls carry it', _answer(good_stage(v, 'table x grants service_role: want a, got b')), True))
    g = good_stage('20261116100000')
    rb = {**g, 'variant': 'repo_body', 'fingerprints': {**g['fingerprints'], 'public._sender_rule_set_invalid(jsonb)': SENDER_REPO_MD5},
          'refused_repo_body': refuse_differs('20261116100000', ['fn public._sender_rule_set_invalid(jsonb) body']),
          'refused_differs': refuse_differs('20261116100000', differs_ids('20261116100000', 'repo_body'))}
    cases.append(('4212 repo_body variant', _answer(rb), True))
    cases.append(('4212 repo_body variant with the one-id differs text', _answer({**rb, 'refused_differs': refuse_differs('20261116100000', ['ledger 20261116120000 present'])}), False))
    cases.append(('4212 repo_body variant with the production refusal', _answer({**g, 'variant': 'repo_body'}), False))
    cases.append(('a fingerprint differs', _answer({**good_stage('20261112190000'), 'fingerprints': {**g['fingerprints'], 'public.get_org_features(uuid)': 'x'}}), False))
    cases.append(('plain psql text', _answer(good_stage('20261114130000'), 'plain'), True))
    cases.append(('kt-sql status lines', 'kt-sql: sending\n' + _answer(good_stage('20261114130000')), True))
    cases.append(('committed rows', '[{"postcheck": "ok"}]', False))
    cases.append(('no marker', 'ERROR: something else', False))
    cases.append(('unreadable json', f'ERROR: {RESULT_TAG}{{"x": ', False))
    cases.append(('extra key', _answer({**good_stage('20261114130000'), 'x': 1}), False))
    t = good_today()
    cases.append(('today: green', _answer(t), True))
    sv = [(v, n) for v in M.HELD for n, c in enumerate(CONTROLS[v]) if c['survives']]
    v0, n0 = sv[0]
    cases.append(('today: a control red on another line too', _answer({**t, f'control {v0} {n0 + 1}': {'before': {'row': {'postcheck': 'ok', 'report_only': ''}},
                                                                      'after': {'error': red_text(v0, C(CONTROLS[v0][n0]['must'] + [f'ledger {v0}: want true, got false']), '')}}}), False))
    pc = POSTCHECK and ROWS[v0][0][0]
    before_err = red_text(v0, [f'{pc}: want a, got b'], '')
    after_err = red_text(v0, C([f'{pc}: want a, got b'] + CONTROLS[v0][n0]['must']), '')
    cases.append(('today: a control on a post-check already failing elsewhere', _answer({**t, f'control {v0} {n0 + 1}': {'before': {'error': before_err}, 'after': {'error': after_err}}}), True))
    cases.append(('today: a wrapper not refused', _answer({**t, f'refused {M.NINTH}': 'NOT REFUSED'}), False))
    cases.append(('today: a post-check unreadable', _answer({**t, f'postcheck {M.HELD[0]}': {'error': 'syntax error at or near x'}}), False))
    cases += [(f'refusal {n}', json.dumps({'message': f'Failed to run sql query: ERROR:  P0001: {x}'}), False) for n, x in REFUSE.items()]
    if green_ok:
        cases.append(('CONTROL: a passed control read as OK', _answer({**good_stage(M.HELD[0]), 'control 1': {'row': {'postcheck': 'ok', 'report_only': ''}}}), True))
    bad = 0
    for name, raw, want in cases:
        ok, lines = report(raw)
        bad += ok != want
        print(f"{'ok ' if ok == want else 'BAD'} {name}: report ok={ok}, expected {want}" + ('' if ok == want else f' {lines[:4]}'))
    gcases = [('a control edit that matches nothing stops the generator', lambda: replace_once('abc', 'x', 'y'), 'AssertionError'),
              ('a control edit that matches twice stops the generator', lambda: replace_once('xx', 'x', 'y'), 'AssertionError'),
              ('a control edit that matches once applies', lambda: replace_once('axc', 'x', 'y'), 'ayc'),
              ('an unknown default stops the model', lambda: M.default_text("now() + interval '1 day'", 'timestamp with time zone'), 'AssertionError'),
              ('an unknown type stops the model', lambda: M.ctype('money'), 'AssertionError'),
              ('a known default passes', lambda: M.default_text("'desktop'", 'text'), "'desktop'::text"),
              ('an unmodelled statement stops the model', lambda: _unmodelled(), 'AssertionError'),
              ('a template token is caught', lambda: static_problems({'x.sql': 'SELECT {REFUSE[x]}'})[:1] != [], True),
              ('a stray brace is caught', lambda: static_problems({'x.sql': 'SELECT 1 } '})[:1] != [], True),
              ('a guard reading a new table is caught', lambda: _guard_reads_new_table(), True),
              ('a missing UNTESTED mark is caught', lambda: any('UNTESTED' in x for x in static_problems({**FILES, f'undo-{M.HELD[0]}.sql': '-- x\n-- y\n'})), True),
              ('an empty VALUES list is caught', lambda: any('empty VALUES' in x for x in static_problems({'x.sql': 'SELECT * FROM (VALUES\n  ) v'})), True),
              ('a guard needing a production line absent is caught', lambda: guard_ledger_problems(
                  lambda v: [('ledger 20261112200000 present', '')] if v == M.HELD[0] else [])[:1], ['apply-20261112170000.sql: the guard refuses on the production run: ledger 20261112200000 present']),
              ('the guards pass the production-run ledger', lambda: guard_ledger_problems(), []),
              ('the files as written pass the static rules', lambda: static_problems(FILES), [])]
    for name, fn, want in gcases:
        try:
            got = fn()
        except AssertionError:
            got = 'AssertionError'
        print(f"{'ok ' if got == want else 'BAD'} {name}: {got if not isinstance(got, list) else got[:3]}")
        bad += got != want
    n = len(cases) + len(gcases)
    print(f'selftest: {n} cases ({sum(1 for c in cases if c[2])} positive, {sum(1 for c in cases if not c[2])} negative answer cases; {len(gcases)} generator cases), '
          + ('OK' if not bad else f'{bad} FAILED'))
    return 1 if bad else 0


def _unmodelled():
    st, per = M.new_state(), M.per_new()
    keep = M.TEXT['20261116120000']
    try:
        M.TEXT['20261116120000'] = 'TRUNCATE public.scim_tokens;\n'
        M.run('20261116120000', st)
    finally:
        M.TEXT['20261116120000'] = keep


def _guard_reads_new_table():
    keep = GUARD[M.HELD[0]]
    try:
        GUARD[M.HELD[0]] = keep + 'SELECT 1 FROM public.mcp_settings;'
        return any('reads public.mcp_settings' in x for x in static_problems(FILES))
    finally:
        GUARD[M.HELD[0]] = keep


# ------------------------------------------------------------------------------------------------ main
PINS = {M.APPLY_ORDER: None}


def call_shape_ok():
    import importlib.util as ilu
    spec = ilu.spec_from_file_location('call_shape', os.path.join(REPO, 'supabase/tests/backlog-4263-sync2-t/call_shape.py'))
    call_shape = ilu.module_from_spec(spec)
    spec.loader.exec_module(call_shape)
    return call_shape.gen_check(HERE, {'apply-20261112170000.sql': 'commits', 'apply-20261112180000.sql': 'commits', 'apply-20261112190000.sql': 'commits', 'apply-20261114110000.sql': 'commits', 'apply-20261114130000.sql': 'commits', 'apply-20261114140000.sql': 'commits', 'apply-20261116100000.sql': 'commits', 'apply-20261116120000.sql': 'commits', 'apply-20261117120000.sql': 'commits', 'postcheck-20261112170000.sql': 'commits', 'postcheck-20261112180000.sql': 'commits', 'postcheck-20261112190000.sql': 'commits', 'postcheck-20261114110000.sql': 'commits', 'postcheck-20261114130000.sql': 'commits', 'postcheck-20261114140000.sql': 'commits', 'postcheck-20261116100000.sql': 'commits', 'postcheck-20261116120000.sql': 'commits', 'stage-20261112170000-nas.sql': 'rolled_back', 'stage-20261112180000-nas.sql': 'rolled_back', 'stage-20261112190000-nas.sql': 'rolled_back', 'stage-20261114110000-nas.sql': 'rolled_back', 'stage-20261114130000-nas.sql': 'rolled_back', 'stage-20261114140000-nas.sql': 'rolled_back', 'stage-20261116100000-nas.sql': 'rolled_back', 'stage-20261116120000-nas.sql': 'rolled_back', 'stage-today-nas.sql': 'rolled_back', 'undo-20261112170000.sql': 'commits', 'undo-20261112180000.sql': 'commits', 'undo-20261112190000.sql': 'commits', 'undo-20261114110000.sql': 'commits', 'undo-20261114130000.sql': 'commits', 'undo-20261114140000.sql': 'commits', 'undo-20261116100000.sql': 'commits', 'undo-20261116120000.sql': 'commits'})


def counts():
    out = []
    for v in M.HELD:
        r = ROWS[v]
        n = sum(1 for x in r if x[1])
        out.append(f'postcheck-{v}.sql {n} MUST HOLD, {len(r) - n} REPORT ONLY; {len(CONTROLS[v])} controls ({sum(1 for c in CONTROLS[v] if c["survives"])} on today\'s NAS)')
    return out


if __name__ == '__main__':
    a = sys.argv[1:]
    assert dict(sorted(CLASSES.items())) == dict(sorted(json.loads(re.search(r"\.gen_check\(HERE, (\{[^}]*\})\)", open(__file__).read()).group(1).replace("'", '"')).items())), \
        'the call classes in call_shape_ok() differ from CLASSES'
    if a[:1] == ['selftest']:
        sys.exit(selftest(green_ok='--control-green-ok' in a[1:]))
    if a[:1] == ['report'] and len(a) == 2:
        ok, lines = report(open(a[1], encoding='utf-8').read())
        print('\n'.join(lines))
        print('REPORT: OK, as predicted' if ok else 'REPORT: FAIL')
        sys.exit(0 if ok else 1)
    if a[:1] == ['check']:
        bad = [f'{REL}/{k}' for k, v in FILES.items() if not os.path.exists(os.path.join(HERE, k)) or open(os.path.join(HERE, k), encoding='utf-8').read() != v]
        extra = [f for f in os.listdir(HERE) if f.endswith('.sql') and f not in FILES]
        bad += [f'{REL}/{f} (not written by this generator)' for f in extra]
        bad += [f'static: {x}' for x in static_problems(FILES)]
        shape = call_shape_ok()
        print('\n'.join(f'differs: {b}' for b in bad) or f'all generated files match ({len(FILES)}); static rules hold')
        print('\n'.join(counts()))
        sys.exit(1 if bad or not shape else 0)
    for k, v in FILES.items():
        open(os.path.join(HERE, k), 'w', encoding='utf-8').write(v)
        print('written', f'{REL}/{k}', md5(v))
    print('\n'.join(counts()))
