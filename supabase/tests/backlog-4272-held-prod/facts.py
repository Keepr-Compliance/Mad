"""BACKLOG-4272: what each post-check asserts, as rows (id, must, kind, a, b, want), from the model's state.

kind 'sql' rows carry their read as an expression in b (data rows); every other kind is read by the generic catalogue
reader in render.py. The id is the line a failure prints.
"""
import copy

import model as M

C, lit = M.C, M.lit
SWEEP_RE = '^(_?mcp_|_?cloud_|assign_member_addon$|get_my_cloud_autosave_state$|set_my_cloud_autosave$)'
SR_TABLE_DEFAULT = 'DELETE,INSERT,MAINTAIN,REFERENCES,SELECT,TRIGGER,TRUNCATE,UPDATE'  # PostgreSQL 17 ALL on a table
# functions a migration before line 8 already created (production has them): their service_role grant is production's
PRE_EXISTING = {'public._sender_rule_set_invalid(jsonb)'}
NEW_KEYS_ORDER = ['cloud_autosave', 'cloud_autosave_assignable', 'beta_updates']


def sweep_names(st):
    import re
    return {sig: f for sig, f in st['fn'].items() if re.match(SWEEP_RE, f['name'])}


def fn_rows(st, sig, v):
    f = st['fn'][sig]
    rows = [(f'fn {sig} exists', True, 'fn_exists', sig, '', 'true')]
    for attr in ('md5', 'owner', 'secdef', 'volatility', 'language', 'config', 'returns', 'result', 'retset', 'arguments',
                 'strict', 'leakproof', 'parallel', 'kind'):
        want = {'volatility': f['vol'], 'language': f['lang'], 'arguments': M.args_text(f['args'])}.get(attr, f.get(attr))
        rows.append((f'fn {sig} {attr}', True, 'fn', sig, attr, want))
    for r in M.ROLES_API:
        has = r in f['execute'] or (r == f['owner'])
        must = not (r == 'service_role' and sig in PRE_EXISTING)
        rows.append((f'fn {sig} execute {r}', must, 'fn_exec', sig, r, str(has).lower()))
    other = C(set(f['execute']) - set(M.ROLES_API) - {f['owner']})
    rows.append((f'fn {sig} execute other roles', True, 'fn_exec', sig, '*', ','.join(other)))
    if sig in st['comments']:
        rows.append((f'fn {sig} comment md5', True, 'fn', sig, 'comment_md5', st['comments'][sig]))
    return rows


def table_rows(st, t):
    x = st['tables'][t]
    cols = [c['name'] for c in x['cols']]
    rows = [(f'table {t} kind', True, 'rel', t, 'kind', 'r'), (f'table {t} owner', True, 'rel', t, 'owner', 'postgres'),
            (f'table {t} rls', True, 'rel', t, 'rls', str(x['rls']).lower()), (f'table {t} force_rls', True, 'rel', t, 'force_rls', 'false'),
            (f'table {t} triggers', True, 'rel', t, 'triggers', ''), (f'table {t} policies', True, 'rel', t, 'policies', ','.join(C(n for n in x['pol']))),
            (f'table {t} columns', True, 'rel', t, 'columns', ','.join(cols)),
            (f'table {t} constraints', True, 'rel', t, 'constraints', ','.join(C(x['cons'])))]
    for c in x['cols']:
        want = c['type'] + (' not null' if c['notnull'] else '') + (f" default {c['default']}" if c['default'] else '') \
            + (' identity always' if c['ident'] == 'a' else '')
        rows.append((f'column {t}.{c["name"]}', True, 'col', t, c['name'], want))
        if c['default']:
            M.MEASURE_ON_NAS[f'column {t}.{c["name"]} default'] = c['default']
    for n, (k, a, b) in x['cons'].items():
        rows.append((f'constraint {t}.{n}', True, 'con', t, n, M.con_value(t, n, k, a, b, cols) + ' deferrable=false deferred=false valid=true'))
    for r in M.ROLES_API:
        must = r != 'service_role'
        want = ','.join(C(x['privs'].get(r, ()))) if r != 'service_role' else SR_TABLE_DEFAULT if 'service_role' in x['privs'] else ''
        rows.append((f'table {t} grants {r}', must, 'relg', t, r, want))
    rows.append((f'table {t} grants other roles', True, 'relg', t, '*', ''))
    rows.append((f'table {t} column grants', True, 'rel', t, 'column_grants', ''))
    return rows


def seq_rows(st, s):
    x = st['seq'][s]
    rows = [(f'sequence {s} kind', True, 'rel', s, 'kind', 'S'), (f'sequence {s} owner', True, 'rel', s, 'owner', 'postgres')]
    for r in M.ROLES_API:
        rows.append((f'sequence {s} grants {r}', r != 'service_role', 'relg', s, r, ','.join(C(x['privs'].get(r, ())))))
    rows.append((f'sequence {s} grants other roles', True, 'relg', s, '*', ''))
    return rows


def policy_rows(st, key):
    p = st['pol'][key]
    sch, t, name = key.split('.', 2)
    rows = []
    for attr, want in (('cmd', p['cmd']), ('roles', p['roles']), ('permissive', p['permissive']),
                       ('qual md5', M.md5(p['qual']) if p['qual'] != '(none)' else '(none)'),
                       ('with check md5', M.md5(p['check']) if p['check'] != '(none)' else '(none)')):
        rows.append((f'policy {key} {attr}', True, 'pol', f'{sch}.{t}', f'{name}|{attr}', want))
    return rows


def dark_rows(st, v):
    """after the apply nothing is switched on: MCP off with no portal secret, every new feature key false on every plan
    and in no organization override, nobody holds a Keepr Cloud add-on, no Keepr Cloud row exists"""
    rows = []
    if 'mcp_settings' in st['tables']:
        rows.append(('dark mcp_settings.enabled', True, 'sql', '', '(SELECT pg_catalog.string_agg(s.enabled::text, \',\') FROM public.mcp_settings s)', 'false'))
        rows.append(('dark mcp_settings portal secret digests', True, 'sql', '',
                     '(SELECT pg_catalog.string_agg((s.portal_secret_sha256 IS NULL AND s.portal_secret_prev_sha256 IS NULL)::text, \',\') FROM public.mcp_settings s)', 'true'))
        rows.append(('dark mcp connections and tokens', True, 'sql', '',
                     '((SELECT count(*) FROM public.mcp_connections) + (SELECT count(*) FROM public.mcp_tokens) + (SELECT count(*) FROM public.mcp_oauth_clients))::text', '0'))
    keys = [k for k in NEW_KEYS_ORDER if k in st['keys']]
    if keys:
        arr = 'ARRAY[' + ', '.join(lit(k) for k in keys) + ']'
        rows.append(('dark plan_features rows on', True, 'sql', '',
                     f"(SELECT count(*)::text FROM public.plan_features pf JOIN public.feature_definitions fd ON fd.id = pf.feature_id "
                     f"WHERE fd.key = ANY ({arr}) AND (pf.enabled IS DISTINCT FROM false OR pf.value IS DISTINCT FROM 'false'))", '0'))
        rows.append(('dark organization overrides naming the new keys', True, 'sql', '',
                     f"(SELECT count(*)::text FROM public.organization_plans op WHERE op.feature_overrides ?| {arr})", '0'))
    if 'member_addons' in st['tables']:
        rows.append(('dark member_addons rows', True, 'sql', '', '(SELECT count(*)::text FROM public.member_addons)', '0'))
        rows.append(('dark Keepr Cloud rows', True, 'sql', '',
                     '((SELECT count(*) FROM public.cloud_autosave_settings) + (SELECT count(*) FROM public.cloud_deals) + '
                     '(SELECT count(*) FROM public.cloud_blobs) + (SELECT count(*) FROM public.cloud_deal_messages) + (SELECT count(*) FROM public.cloud_deal_files))::text', '0'))
    return rows


def key_rows(st, k):
    x = st['keys'][k]
    want = ' | '.join([x['name'], x['description_md5'], x['category'], x['value_type'], x['default_value'], x['min_tier'], x['sort_order'], x['is_built']])
    rows = [(f'feature {k} definition', True, 'sql', '',
             f"(SELECT pg_catalog.string_agg(fd.name || ' | ' || pg_catalog.md5(fd.description) || ' | ' || fd.category || ' | ' || fd.value_type || ' | ' "
             f"|| coalesce(fd.default_value, 'null') || ' | ' || coalesce(fd.min_tier::text, 'null') || ' | ' || coalesce(fd.sort_order::text, 'null') || ' | ' "
             f"|| coalesce(fd.is_built::text, 'null'), ' & ') FROM public.feature_definitions fd WHERE fd.key = {lit(k)})", want),
            (f'feature {k} a row on every plan', True, 'sql', '',
             f"((SELECT count(*) FROM public.plan_features pf JOIN public.feature_definitions fd ON fd.id = pf.feature_id WHERE fd.key = {lit(k)}) "
             f"= (SELECT count(*) FROM public.plans))::text", 'true'),
            (f'feature {k} plans seeded false', True, 'sql', '',
             f"(SELECT count(*)::text FROM public.plan_features pf JOIN public.feature_definitions fd ON fd.id = pf.feature_id WHERE fd.key = {lit(k)} "
             f"AND (pf.enabled IS DISTINCT FROM false OR pf.value IS DISTINCT FROM 'false'))", '0')]
    return rows


def rows_for(v, st=None):
    """every assertion of postcheck-<v>.sql, at the state right after v (st: a mutated copy, for the controls)"""
    st = st if st is not None else M.live_state(v)
    per = M.PER[v]
    rows = []
    for sig in per['fn']:
        rows += fn_rows(st, sig, v)
    for sig in per['dropped']:
        if sig not in per['fn']:
            rows.append((f'fn {sig} exists', True, 'fn_exists', sig, '', 'false'))
    for t in per['tables']:
        rows += table_rows(st, t)
    for t in per['cons_tables']:
        if t not in per['tables']:
            x = st['tables'][t]
            cols = [c['name'] for c in x['cols']]
            rows.append((f'table {t} constraints', True, 'rel', t, 'constraints', ','.join(C(x['cons']))))
            for n, (k, a, b) in x['cons'].items():
                rows.append((f'constraint {t}.{n}', True, 'con', t, n, M.con_value(t, n, k, a, b, cols) + ' deferrable=false deferred=false valid=true'))
    for s in per['seq']:
        rows += seq_rows(st, s)
    for i in per['idx']:
        x = st['idx'][i]
        rows.append((f'index {i}', True, 'idx', i, '', f"{x['table']} unique={x['unique']} method={x['method']} keys=({x['keys']}) pred={x['pred']}"))
        if x['pred'] != 'none':
            M.MEASURE_ON_NAS[f'index {i} predicate'] = x['pred']
    for key in per['pol']:
        rows += policy_rows(st, key)
    for ty in per['type']:
        x = st['type'][ty]
        rows += [(f'type {ty} attributes', True, 'type', ty, 'attributes', x['attrs']), (f'type {ty} owner', True, 'type', ty, 'owner', 'postgres')]
        for r in M.ROLES_API:
            rows.append((f'type {ty} usage {r}', r != 'service_role', 'type', ty, f'usage {r}', str(r in x['usage']).lower()))
    if per['role']:
        x = st['role']
        rows.append(('role mcp_reader attributes', True, 'role', 'mcp_reader', 'attributes',
                     ' '.join(f'{k}={x[k]}' for k in ('login', 'bypassrls', 'createdb', 'createrole', 'replication', 'inherit', 'super'))))
        rows.append(('role mcp_reader member of', True, 'role', 'mcp_reader', 'member_of',
                     ','.join(C(r for m, r, _, _ in st['members'] if m == 'mcp_reader'))))
        rows.append(('role mcp_reader members other than postgres', True, 'role', 'mcp_reader', 'members_other', ''))
        rows.append(('role postgres inherits mcp_reader', True, 'role', 'mcp_reader', 'postgres_inherits',
                     str(any(m == 'postgres' and r == 'mcp_reader' and i == 'inherit' for m, r, i, _ in st['members'])).lower()))
        rows.append(('role postgres can set mcp_reader', True, 'role', 'mcp_reader', 'postgres_sets',
                     str(any(m == 'postgres' and r == 'mcp_reader' and s == 'set' for m, r, _, s in st['members'])).lower()))
    if per['schema']:
        rows.append(('schema public create mcp_reader', True, 'schema', 'public', 'create mcp_reader', str('mcp_reader' in st['schema_create']).lower()))
    if per['bucket']:
        b = st['bucket']
        rows.append((f"bucket {b['id']}", True, 'sql', '',
                     f"(SELECT pg_catalog.string_agg(x.name || ' public=' || x.public::text || ' limit=' || coalesce(x.file_size_limit::text, 'null') || ' mime=' "
                     f"|| coalesce(x.allowed_mime_types::text, 'null'), ' & ') FROM storage.buckets x WHERE x.id = {lit(b['id'])})",
                     f"{b['name']} public={b['public']} limit={b['limit']} mime={b['mime']}"))
    for k in per['keys']:
        rows += key_rows(st, k)
    if 'mcp_settings' in per['data']:
        rows.append(('data mcp_settings row', True, 'sql', '',
                     "(SELECT pg_catalog.string_agg((pg_catalog.to_jsonb(s) - 'updated_at')::text, ' & ') FROM public.mcp_settings s)",
                     mcp_settings_json_from(st['data']['mcp_settings_row'])))
    if 'mcp_redirect_allowlist' in per['data']:
        rows.append(('data mcp_redirect_allowlist rows', True, 'sql', '',
                     "(SELECT pg_catalog.string_agg(a.redirect_uri || ' ' || a.provider, ', ' ORDER BY a.redirect_uri COLLATE \"C\") FROM public.mcp_redirect_allowlist a)",
                     ', '.join(st['data']['mcp_redirect_allowlist'])))
    if per['fn'] and any(st['fn'][s]['name'] for s in per['fn'] if s not in PRE_EXISTING):
        sw = sweep_names(st)
        for r in ('PUBLIC', 'anon', 'authenticated'):
            rows.append((f'sweep functions executable by {r}', True, 'sweep', r, '', ', '.join(C(f['show'] for f in sw.values() if r in f['execute']))))
    rows.append((f'ledger {v}', True, 'sql', '', f"EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = {lit(v)} AND m.name = {lit(M.NAME[v])})::text", 'true'))
    rows += dark_rows(st, v)
    ids = [r[0] for r in rows]
    assert len(ids) == len(set(ids)), ('duplicate assertion ids', v, [i for i in ids if ids.count(i) > 1][:3])
    for r in rows:
        assert r[5] is not None and isinstance(r[5], str), ('an assertion with no wanted value', r[0])
    return rows


def mcp_settings_json(st):
    """to_jsonb(row) - 'updated_at' as jsonb prints it: keys by length then bytes; every column at its default (the
    INSERT names only id)"""
    out = {}
    for c in st['tables']['mcp_settings']['cols']:
        if c['name'] == 'updated_at':
            continue
        d = c['default']
        out[c['name']] = None if d is None else (True if d == 'true' else False if d == 'false' else int(d))
    import json
    keys = sorted(out, key=lambda k: (len(k.encode('utf-8')), k.encode('utf-8')))
    return '{' + ', '.join(f'"{k}": {json.dumps(out[k])}' for k in keys) + '}'


def mcp_settings_json_from(row):
    import json
    keys = sorted(row, key=lambda k: (len(k.encode('utf-8')), k.encode('utf-8')))
    return '{' + ', '.join(f'"{k}": {json.dumps(row[k])}' for k in keys) + '}'
