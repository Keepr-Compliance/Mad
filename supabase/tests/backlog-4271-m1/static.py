"""BACKLOG-4272 (K1): the static checks on the text of migration 20261203100000 (no database). gen.py check runs each
on the generated text; gen.py selftest runs each on a mutated text, which must turn it red.

  FKL_cross_table_keys_last            every constraint naming auth.users, cloud_deals or cloud_blobs is an
                                       ALTER TABLE ... ADD CONSTRAINT after every other DDL statement (and right before
                                       the post-check, once there is one); no CREATE TABLE names those tables
  FKLm_inline_references_red           FKL goes red on the text with one key written inline in its CREATE TABLE
  CI1m_writer_copies_scope_reason_red  no function reads a scope_reason key from a row; the message writer writes
                                       scope_reason only as the literal 'none' (marker SCOPE:none); red on a writer
                                       that copies it from the row
  GR1_new_functions_revoked_then_granted  every function the migration creates is followed by REVOKE ALL ... FROM
                                       PUBLIC, anon, authenticated, service_role, then GRANT EXECUTE to exactly its
                                       listed roles
"""
import re

CROSS = re.compile(r'(?i)\bREFERENCES\s+(?:public\.)?(?:auth\.users|cloud_deals|cloud_blobs)\b|\bREFERENCES\s+auth\.users\b')
DDL = re.compile(r'(?is)^(CREATE|ALTER|DROP|GRANT|REVOKE|COMMENT)\b')
POSTCHECK_TAG = 'DO $post4271m1$'


def statements(call_shape, text):
    return [s.strip() for s in call_shape.statements(text)]


def fkl(call_shape, mig):
    """FKL: problems ([] when the cross-table keys are the last DDL)"""
    p = []
    sts = statements(call_shape, mig)
    ddl_idx = [i for i, s in enumerate(sts) if DDL.match(s)]
    cross = [i for i, s in enumerate(sts) if CROSS.search(s)]
    for i in cross:
        if not re.match(r'(?is)^ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?public\.\w+\s+ADD\s+CONSTRAINT\b', sts[i]):
            p.append(f'FKL: a cross-table key outside ALTER TABLE ... ADD CONSTRAINT: {" ".join(sts[i].split())[:80]!r}')
    if cross:
        last_other = max([i for i in ddl_idx if i not in cross], default=-1)
        if min(cross) < last_other:
            p.append('FKL: a DDL statement follows a cross-table key (the keys must be the last DDL)')
        post = [i for i, s in enumerate(sts) if s.startswith(POSTCHECK_TAG)]
        if post and max(cross) + 1 != post[0]:
            p.append('FKL: the post-check does not follow the last cross-table key directly')
    return p


def fklm(call_shape, mig):
    """FKLm: FKL must be red on the text with one key moved inline into its CREATE TABLE"""
    old = '  owner_user_id          uuid NOT NULL,\n  source_install_id'
    if mig.count(old) != 1:
        return [f'FKLm: the mutation anchor matched {mig.count(old)} times']
    mut = mig.replace(old, '  owner_user_id          uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,\n  source_install_id')
    return [] if fkl(call_shape, mut) else ['FKLm: FKL stayed green with a key inline in CREATE TABLE cloud_messages']


SCOPE_READ = re.compile(r"(?i)-\s*>>?\s*'scope_reason'")


def ci1(mig):
    p = []
    if SCOPE_READ.search(mig):
        p.append('CI1: a function reads a scope_reason key from a row')
    if 'FUNCTION public.cloud_upsert_messages(' in mig and mig.count('/*SCOPE:none*/') != 1:
        p.append('CI1: the message writer does not write scope_reason exactly once as the literal none (SCOPE:none)')
    return p


def ci1m(mig):
    """CI1m: ci1 must be red on a writer that copies scope_reason from the row"""
    mut = mig + "\n-- mutant\nSELECT r ->> 'scope_reason';\n"
    return [] if ci1(mut) else ['CI1m: CI1 stayed green with a scope_reason key read from the row']


FN_CREATE = re.compile(r'(?is)CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+public\.(\w+)\s*\(([^)]*)\)')


def gr1(call_shape, mig, grants):
    """GR1: grants = {function name: [roles]}. Every created function: REVOKE ALL ... FROM PUBLIC, anon, authenticated,
    service_role, then GRANT EXECUTE to exactly its roles (none for an internal function)"""
    p = []
    sts = statements(call_shape, mig)
    for i, s in enumerate(sts):
        m = FN_CREATE.match(s)
        if not m:
            continue
        fn = m.group(1)
        if fn not in grants:
            p.append(f'GR1: {fn} has no declared grantee list')
            continue
        rest = []
        for t in sts[i + 1:]:
            if not re.match(r'(?is)^(REVOKE|GRANT)\b', t):
                break
            rest.append(' '.join(t.split()))
        rv = [t for t in rest if re.match(rf'(?i)^REVOKE ALL ON FUNCTION public\.{fn}\(', t)]
        if len(rv) != 1 or not rv[0].endswith('FROM PUBLIC, anon, authenticated, service_role'):
            p.append(f'GR1: {fn} is not followed by REVOKE ALL ... FROM PUBLIC, anon, authenticated, service_role')
        gr = sorted(r.strip() for t in rest if re.match(rf'(?i)^GRANT EXECUTE ON FUNCTION public\.{fn}\(', t)
                    for r in t.split(' TO ', 1)[1].split(','))
        if gr != sorted(grants[fn]):
            p.append(f'GR1: {fn} is granted to {gr}, not {sorted(grants[fn])}')
    return p


def run(call_shape, mig, grants):
    """{static id: problems}"""
    return {'FKL_cross_table_keys_last': fkl(call_shape, mig), 'FKLm_inline_references_red': fklm(call_shape, mig),
            'CI1m_writer_copies_scope_reason_red': ci1(mig) + ci1m(mig),
            'GR1_new_functions_revoked_then_granted': gr1(call_shape, mig, grants)}
