#!/usr/bin/env python3
"""BACKLOG-4272: staged, rolled-back rehearsal calls of the 35 pending server migrations for the dry-run (NAS) database.

Each call is ONE transaction that ends in a RAISE (nothing it does is kept). In order: guard -> statement-level limits ->
capture table -> base fix 0 (row counts, then deletes on four lane tables) -> the 30-file rollback chain, newest first
-> base fixes 1-3 (three ledger rows, the sender-validator body as the production text, the six cron jobs) -> the
baseline read -> the block: apply k, then post-check k at once, for each line of the block -> controls, each in a
sub-transaction that is rolled back -> RAISE 'R4272_RESULT <json>'. Every step runs in its own top-level DO block with
its own handler (query_canceled and OTHERS), so a failed step is recorded and the report still comes back.

The first statement of every call is the commit seal: a deferred constraint trigger on a temporary table that fails
any commit; init reads it back and refuses unless it is armed. seal-probe.sql arms the same seal with no final RAISE.

Files written (do not hand-edit them):
  c0-structure.sql    chain, base fixes, baseline read, controls D0 and D6, the old-desktop fixture probe; no apply
  c1-block-b.sql      lines 8-20 each applied then post-checked (post-checks of 8-19: from the held-files kit when
                      apply-order.txt names them, else the stage is reported unproven); D5 before line 20
  c2-block-c.sql      lines 8-20 applied; lines 21-30 each applied then post-checked; D3; postcheck-final.sql; D4
  c3-block-d.sql      lines 8-30 applied; the old-desktop stage (M1-M3); lines 31-33; D1; vault step; line 34
  c4-block-e.sql      lines 8-34 applied; lines 35-40; D2; lines 41-46; postcheck-final-4268.sql; the 4257 post-check
  c4a-block-e1.sql, c4b-block-e2.sql   C4 split in two (sent instead of C4 only when the projection rule says so)
  seal-probe.sql      the guard, the limits and the calls' seal, no final RAISE: its commit must fail with R4272_SEAL
  s1/s1-*.sql         the read-only first pass: each post-check as it is, behind the dry-run guard, read only
  MANIFEST.txt        every embedded input: path, original md5, embedded md5, stripped lines; every output's md5 and size
  PREDICTIONS.txt     per call and stage: green / red with the exact text / MEASURE with the predicted text
  README.md           what each file checks, the order, the stop rules, the result format

Usage:
  python3 gen.py build                    write every file (re-running gives byte-identical output)
  python3 gen.py check                    exit 1 when a file on disk differs from a fresh build, or a rule fails
  python3 gen.py selftest [--control-green-ok]   static rules and the readers on fixed answers; the control makes one
                                          wrong case expect OK, so the selftest must then FAIL (exit 1)
  python3 gen.py negative                 planted faults in the generator's inputs and outputs; exit 0 only when every
                                          one is caught
  python3 gen.py read <call> <answer>     read a call's answer (c0 c1 c2 c3 c4 c4a c4b); prints OK / NOT OK lines;
                                          exit 0 only when every line is OK
  python3 gen.py read-s1 <label> <answer> read one first-pass answer (label = the file name without .sql)
  python3 gen.py read-probe <answer>      read the answer of seal-probe.sql (the seal measured on the server)
"""
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4272-rehearsal'
KIT = 'supabase/tests/backlog-4263-prod'
# the shipped 2.50 runbook's rows, frozen (BACKLOG-4284): apply-order.txt itself grows after them, and
# backlog-4263-prod/apply_order_frozen.py checks that it starts with this file
AO = KIT + '/apply-order-2.50.txt'
NAS_MARKER = 'bbde4ef0aae0710f8ce0c22454224882'
HOSTED_MARKER = '53a38518' + '7695375e2e8695625a20a77a'
RESULT_TAG = 'R4272_RESULT '
REFUSED_TAG = 'R4272_REFUSED '


def md5(s):
    return hashlib.md5(s.encode('utf-8')).hexdigest()


def rd(rel):
    with open(os.path.join(REPO, rel), encoding='utf-8') as f:
        return f.read()


def exists(rel):
    return os.path.isfile(os.path.join(REPO, rel))


def lit(s):
    return "'" + s.replace("'", "''") + "'"


class Rule(Exception):
    """a generator or static rule failed"""


def need(cond, *msg):
    if not cond:
        raise Rule(' '.join(str(m) for m in msg))


# ================================================================================================ inputs
def parse_apply_order(text):
    """[(line number in the file, version, file, md5, postcheck field)] for every data row"""
    out = []
    for n, l in enumerate(text.split('\n'), 1):
        m = re.match(r'^(\d{14}) \| (\S+) \| ([0-9a-f]{32}) \| transport_lock_timeout: (?:true|false) \| postcheck: (\S+) \| creates: (.*)$', l)
        if m:
            out.append({'line': n, 'version': m.group(1), 'file': m.group(2), 'md5': m.group(3), 'pc': m.group(4),
                        'creates': m.group(5)})
    return out


APPLIED_ON_PRODUCTION = (11, 12, 13, 14)   # apply-order lines production already holds (247 row 353002eb)

# the rollback chain, newest first: (step, apply-order lines it undoes, file, md5 of the file)
CHAIN = [
    (1, (43,), 'supabase/tests/backlog-4273-req/rollback-20261207100000.sql', '9ccc05877a8531960b7e9752146dad82'),
    (2, (42,), 'supabase/tests/backlog-4271-m2/rollback-20261203110000.sql', 'bd78d571e9e1607d3981ea7860f2e522'),
    (3, (41,), 'supabase/tests/backlog-4271-m1/rollback-20261203100000.sql', 'fddf64c3c4213ea20a298ae5db90bc6a'),
    (4, (40,), 'supabase/tests/backlog-4263-sync2-w/rollback-20261123180000.sql', '41cd5221c461dbf286d96fce35eb3be0'),
    (5, (39,), 'supabase/tests/backlog-4266/rollback-20261123170000.sql', '5f9d5fb7ed527b79a00ee62656343b6d'),
    (6, (38,), 'supabase/tests/backlog-4265/rollback-20261123160000.sql', '1392b54ffb29d55e9450bb6942a778a2'),
    (7, (37,), 'supabase/tests/backlog-4263-sync2-n/rollback-20261123150000.sql', 'cde4c23afa68efbea0023f264e89027a'),
    (8, (36,), 'supabase/tests/backlog-4263-sync2-t/rollback-20261123140000.sql', 'd6f228d5e7e68a4ac055fbab36fd26c6'),
    (9, (35,), 'supabase/tests/backlog-4263-sync2-s2/rollback-20261123130000.sql', 'b6b0e7767db4d5ec9a05419f2b60afad'),
    (10, (34,), 'supabase/tests/backlog-4263-sync2-erase/rollback-20261123120000.sql', '9bef89c9afd00393f9bf8e4f45dedba1'),
    (11, (33,), 'supabase/tests/backlog-4263-sync2-erase/rollback-20261123110000.sql', '2998304d0addc762f0d4bf1dbce6d192'),
    (12, (32,), 'supabase/tests/backlog-4263-sync2-s1/rollback-20261123100000.sql', 'bab45bf2fc475a65002cf7d48d9ea076'),
    (13, (31,), 'supabase/tests/backlog-4263-pr11/rollback-20261119100000.sql', 'dafcf8bfa4637d0cc6b3e65247853cb6'),
    (14, (30,), 'supabase/tests/backlog-4263-bounds/rollback-20261118190000.sql', 'a7b7adeb4ab02110092f516b7dda55ec'),
    (15, (29,), 'supabase/tests/backlog-4263-notice/rollback-20261118180000.sql', '3192ce1872dc8fab5277a8e852e3d14a'),
    (16, (28,), 'supabase/tests/backlog-4263-age/rollback-20261118170000.sql', 'b8a13a8d1eed0056a8c61831feefbeb2'),
    (17, (27,), 'supabase/tests/backlog-4263-addr/rollback-20261118160000.sql', '6cfeb800dd7e54c1e4294c9da5717636'),
    (18, (26,), 'supabase/tests/backlog-4263-pr8/rollback-20261118150000.sql', 'fcb50444ae6aaf67eaaf8c2e3040692b'),
    (19, (25,), 'supabase/tests/backlog-4263-pr6/rollback-20261118140000.sql', '2ca5ea49d8180b9a448c77509e610a9c'),
    (20, (24,), 'supabase/tests/backlog-4263-pr5/rollback-20261118130000.sql', '37c49014a06b0a5b214e1acb819ddc28'),
    (21, (23,), 'supabase/tests/backlog-4263-pr4a/rollback-20261118120000.sql', '466b4eb0f2d6fd4ee1918b474fad48ed'),
    (22, (22,), 'supabase/tests/backlog-4263-pr2/rollback-4263.sql', '794bf0004f93b565a4472f4cbb967e16'),
    (23, (21,), 'supabase/tests/backlog-4263/rollback-4263.sql', '6f26ed088d24c6ad906f2e48db86d8fb'),
    (24, (19,), 'supabase/tests/backlog-3986/rollback-scim-policies-admin.sql', '6997a83aecf31a43903a2788f2618701'),
    (25, (18,), 'supabase/tests/backlog-4212/rollback-4212.sql', '9541b455fbe1facd694ffb4b4fd8d627'),
    (26, (17,), 'supabase/tests/backlog-4245/rollback-4245.sql', 'cc5b588a7546b749ffa4a6fdec93d739'),
    (27, (16,), 'supabase/tests/backlog-4243/rollback-20261114130000.sql', '04f928f651d34bc6b0f1ddd934f11fb9'),
    (28, (15,), 'supabase/tests/backlog-4244/rollback-4244.sql', 'b5520007cebd7aee3bc67bf6b7b784c9'),
    (29, (10, 9), 'supabase/tests/backlog-4236/rollback-4236.sql', '425b68f07fb9fef1263fe6e404feff75'),
    (30, (8,), 'supabase/tests/backlog-4238/rollback-4238.sql', '2aa1027f8a6de13f434703d60a7bad72'),
]
# The only lines removed from any embedded file: the top-level transaction control of two test-lane rollback files
# (rehearsal review RC9; rollback-4245.sql:3-4 itself says to remove them when a tool wraps the transaction).
STRIP = {
    'supabase/tests/backlog-4263-pr4a/rollback-20261118120000.sql': {7: 'BEGIN;', 277: 'COMMIT;'},
    'supabase/tests/backlog-4245/rollback-4245.sql': {5: 'BEGIN;', 13: 'COMMIT;'},
}
# the variant of rollback-4238.sql run when the role drop is refused: exactly the DO $rb4238$ block (lines 47-56) removed
VARIANT_4238 = ('supabase/tests/backlog-4238/rollback-4238.sql', 47, 56)
# chain steps that leave their ledger row (base fix 1 deletes them)
LEDGER_LEFT = ('20261116120000', '20261116100000', '20261114140000')
# lane tables base fix 0 may delete rows from (RC4), with the chain file that refuses while they hold rows
BF0_TABLES = [('mcp_message_reads', 'DELETE FROM public.mcp_message_reads', 'chain 2 (no row without a deal), chain 8 (no row)'),
              ('cloud_message_files', 'DELETE FROM public.cloud_message_files', 'chain 3 (no row)'),
              ('mcp_connections', 'DELETE FROM public.mcp_connections WHERE notice_version >= 2', 'chain 7 (no notice_version >= 2)'),
              ('cloud_blob_erase_runs', 'DELETE FROM public.cloud_blob_erase_runs', 'chain 11 (no row)')]

# production's starting state as 247 read it (pm_comments b72b1b05, E5)
FINGERPRINTS = [('F1', '_learn_pilot_report_invalid', '44f347d28af224b4b9675beb1b422eb2'),
                ('F2', 'get_org_features', 'ab7769fae1a97e4865a3522014b115b3'),
                ('F3', '_sender_rule_set_invalid', '8cd72ab815f240b3dc5609ec960332a7'),
                ('F4', 'snapshot_submission_checklists', '18168cc44ba03fadbd0de896e59806ea'),
                ('F5', '_org_feature_allowed', 'fc1007396cdff5e197012dd542888a6a'),
                ('F6', 'member_status_grants_access', 'f9e7a2defaa0de6e96d4feee43527c3c'),
                ('F7', 'org_billing_service_off', '09acea5cad4bd6f7eacef272930096d4')]
F8_WANT = 'policies 1, command ALL, using md5 650dd386970cc49956848392f8c5889f, with check none'
FEATURE_KEYS = ('cloud_autosave', 'cloud_autosave_assignable', 'beta_updates')
# production's six cron jobs (E5): name, schedule, command source (repo file:line) or None (name and schedule only)
CRON6 = [('billing-drain-live', '* * * * *', None, None),
         ('cleanup-expired-token-claims', '*/5 * * * *', 'supabase/migrations/20260412_create_token_claims.sql',
          'DELETE FROM public.token_claims WHERE expires_at < now() AND claimed_at IS NULL'),
         ('purge-audit-log-pii', '23 * * * *', 'supabase/migrations/20260919204500_backlog_3052_audit_log_pii_retention.sql',
          'SELECT public.purge_audit_log_pii();'),
         ('purge-expired-support-attachments', '17 * * * *', 'supabase/migrations/20260802_backlog_2393_support_access_retention.sql',
          'SELECT public.support_purge_expired_attachments();'),
         ('purge-learn-pilot-reports', '17 4 * * *', 'supabase/migrations/20261112130000_backlog_4219_learn_pilot_report.sql',
          "DELETE FROM public.learn_pilot_reports WHERE submitted_at < now() - interval '180 days'"),
         ('submission-sweep', '41 * * * *', 'supabase/migrations/20261004232511_backlog_3726_submission_sweep_schedule.sql',
          'SELECT public.submission_sweep_invoke()')]
STANDIN_COMMAND = 'SELECT 1'
# the baseline read's named.cron must be exactly these six, all active, nothing else (SF1); derived from CRON6 only
CRON_WANT = sorted(f'{n} | {s} | active' for n, s, _, _ in CRON6)

SENDER_MIG = 'supabase/migrations/20261107235503_backlog_4175_sender_rule_sets.sql'
SENDER_HEAD = 'CREATE OR REPLACE FUNCTION public._sender_rule_set_invalid(p JSONB)'
SENDER_REPO_MD5 = '3a462edfc7f468ef474f046088e29f00'
SENDER_PROD_MD5 = '8cd72ab815f240b3dc5609ec960332a7'

SNAP_MIG_LINE = 31
SNAP_OLD_MD5 = '18168cc44ba03fadbd0de896e59806ea'
ERASE_URL_SECRET = 'cloud_blob_erase_url'
VAULT_PLACEHOLDER = 'https://r4272.invalid/erase'
HELD_DIR = 'supabase/tests/backlog-4272-held-prod'
# The held-files kit (another pull request) adds post-checks and apply files for lines 8-20. Until this switch is turned
# on in its own commit, the calls ignore that folder and the postcheck field of lines 8-19: lines 8-20 are applied from
# the migration text plus the ledger row, and the post-checks of lines 8-19 are reported unproven (C1's slot).
HELD_KIT_WIRED = False
PC_4257 = 'supabase/tests/backlog-4257-prod/postcheck-20261117120000.sql'
FINAL_TEN = KIT + '/postcheck-final.sql'
FINAL_4268 = KIT + '/postcheck-final-4268.sql'


def load():
    """every input, checked; returns the model dict"""
    ao_text = rd(AO)
    rows = parse_apply_order(ao_text)
    need(len(rows) == 39 and rows[0]['line'] == 8 and rows[-1]['line'] == 46, 'apply-order-2.50.txt (the frozen 2.50 copy): 39 rows at lines 8-46', len(rows))
    by_line = {r['line']: r for r in rows}
    for r in rows:
        mig = 'supabase/migrations/' + r['file']
        need(exists(mig), 'migration missing', mig)
        r['mig'] = mig
        r['text'] = rd(mig)
        need(md5(r['text']) == r['md5'], 'migration md5 differs from apply-order.txt', mig, md5(r['text']), r['md5'])
        r['name'] = r['file'][15:-4]
        need(r['file'][:14] == r['version'] and r['file'][14] == '_', 'file name', r['file'])
    pending = [r['line'] for r in rows if r['line'] not in APPLIED_ON_PRODUCTION]
    need(len(pending) == 35, '35 pending lines', len(pending))
    # wrappers (apply files) under supabase/tests, by version; the held kit's when it is in the tree
    wrappers = {}
    for dp, _, fs in os.walk(os.path.join(REPO, 'supabase', 'tests')):
        for f in fs:
            m = re.match(r'^apply-(\d{14})\.sql$', f)
            if m:
                rel = os.path.relpath(os.path.join(dp, f), REPO)
                if rel.startswith(REL) or (not HELD_KIT_WIRED and rel.startswith(HELD_DIR)):
                    continue
                wrappers.setdefault(m.group(1), []).append(rel)
    for r in rows:
        w = sorted(wrappers.get(r['version'], []))
        if r['line'] in APPLIED_ON_PRODUCTION:
            r['wrapper'] = None
            continue
        need(len(w) <= 1, 'more than one apply file for', r['version'], w)
        r['wrapper'] = w[0] if w else None
        if r['wrapper']:
            wt = rd(r['wrapper'])
            need(r['text'] in wt, 'apply file does not hold the migration bytes', r['wrapper'])
            r['wtext'] = wt
    need(all(by_line[n]['wrapper'] for n in range(21, 47)), 'apply files for lines 21-46')
    # post-checks
    for r in rows:
        if r['line'] in APPLIED_ON_PRODUCTION:
            r['pcpath'] = None
            continue
        if r['pc'] != '-' and (HELD_KIT_WIRED or r['line'] > 20):
            p = os.path.normpath(os.path.join(KIT, r['pc']))
            need(exists(p), 'post-check named in apply-order.txt missing', p)
            r['pcpath'] = p
        elif r['line'] == 20:
            r['pcpath'] = PC_4257
        else:
            r['pcpath'] = None     # the held-files kit's slot
        if r['line'] == 20:
            r['pcpath'] = PC_4257
    need(all(by_line[n]['pcpath'] for n in range(20, 47)), 'post-checks for lines 20-46')
    chain = []
    for step, lines, path, want in CHAIN:
        t = rd(path)
        need(md5(t) == want, 'chain file moved', path, md5(t), want)
        emb, removed = strip_lines(path, t)
        chain.append({'step': step, 'lines': lines, 'path': path, 'text': t, 'emb': emb, 'removed': removed})
    need([c['lines'] for c in chain] == sorted([c['lines'] for c in chain], key=lambda x: -x[0]), 'chain not newest first')
    undone = sorted(n for c in chain for n in c['lines'])
    want_undone = [n for n in pending if n not in (20, 44, 45, 46)]
    need(undone == want_undone, 'the chain undoes exactly the 31 lines the dry-run database holds', undone)
    return {'rows': rows, 'by_line': by_line, 'pending': pending, 'chain': chain}


def strip_lines(path, t):
    """(embedded text, [(line, content)]) — removes ONLY the listed lines, each asserted to be exactly what is listed"""
    spec = STRIP.get(path)
    if not spec:
        return t, []
    ls = t.split('\n')
    removed = []
    for n, want in sorted(spec.items()):
        need(ls[n - 1] == want, 'strip: line', n, 'of', path, 'is', repr(ls[n - 1]), 'not', repr(want))
        removed.append((n, ls[n - 1]))
    emb = '\n'.join(l for i, l in enumerate(ls, 1) if i not in spec)
    return emb, removed


def variant_4238(t):
    path, a, b = VARIANT_4238
    ls = t.split('\n')
    need(ls[a - 1] == 'DO $rb4238$' and ls[b - 1] == '$rb4238$;' and "EXECUTE 'DROP ROLE mcp_reader';" in '\n'.join(ls[a - 1:b]),
         'rollback-4238 variant: lines', a, b, 'are not the role-drop block')
    out = '\n'.join(l for i, l in enumerate(ls, 1) if not a <= i <= b)
    need(len(ls) - len(out.split('\n')) == 10, 'rollback-4238 variant removes 10 lines')
    return out


def sender_transform():
    """production's _sender_rule_set_invalid: the 4175 body with its full-line comments removed (247 row a291f9a7)"""
    t = rd(SENDER_MIG)
    i = t.index(SENDER_HEAD)
    b0 = t.index('AS $fn$', i) + len('AS $fn$')
    b1 = t.index('$fn$', b0)
    body = t[b0:b1]
    need(md5(body) == SENDER_REPO_MD5, 'the 4175 sender body moved', md5(body))
    ls = body.split('\n')
    keep = [l for l in ls if not re.match(r'^\s*--', l)]
    removed = len(ls) - len(keep)
    new = '\n'.join(keep)
    return {'head': t[i:b0], 'repo_body': body, 'body': new, 'removed': removed, 'md5': md5(new)}


def check_sender(s):
    need(s['removed'] == 5, 'BF2 transform removed', s['removed'], 'comment lines, not 5')
    need(s['md5'] == SENDER_PROD_MD5, 'BF2 transform md5', s['md5'], 'is not production', SENDER_PROD_MD5)


# ================================================================================================ SQL pieces
def q(tag, text):
    need(f'${tag}$' not in text, 'dollar tag collides', tag)
    return f'${tag}${text}${tag}$'


def as_select(sql):
    """one SELECT file as an expression for EXECUTE: drop the final ';' (comments stay; a newline closes the last one)"""
    body = sql.rstrip()
    need(body.endswith(';') and not re.search(r';\s*$', body[:-1]), 'post-check: one statement, ending in one ;')
    need(not re.search(r';\n', body[:-1]), 'post-check: a statement ends inside the file')
    return body[:-1] + '\n'


UNPROVEN = "'{\"r\": \"unproven\"}'::jsonb"
HALTED = "EXISTS (SELECT 1 FROM pg_temp.r4272_out o WHERE o.k = 'halt')"


def put(k, v):
    return f"INSERT INTO pg_temp.r4272_out (k, v) VALUES ({lit(k)}, {v})"


def ms():
    return "(extract(epoch FROM clock_timestamp() - t0) * 1000)::int"


def guard_block():
    return f"""DO $r4272_guard$
DECLARE n bigint := 0;
BEGIN
  BEGIN
    IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
      EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
    END IF;
    IF n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100 THEN
      RAISE EXCEPTION 'r4272 refuses to run: TEST DATABASE ONLY (production tracker rows present)';
    END IF;
    IF EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = ('53a38518' || '7695375e2e8695625a20a77a')) THEN   /*REFUSE:hosted*/
      RAISE EXCEPTION 'r4272 refuses to run: the hosted test database (its marker is present); these calls are for the dry-run database only';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = '{NAS_MARKER}') THEN
      RAISE EXCEPTION 'r4272 refuses to run: DRY-RUN DATABASE ONLY (dry-run database marker absent)';
    END IF;
    IF current_user <> 'postgres' OR current_database() <> 'postgres' THEN
      RAISE EXCEPTION 'r4272 refuses to run: user % in database %, not postgres in postgres', current_user, current_database();
    END IF;
  EXCEPTION WHEN query_canceled OR OTHERS THEN
    RAISE EXCEPTION '{REFUSED_TAG}%', SQLERRM;
  END;
END
$r4272_guard$;
"""


GUARD_REFUSALS = ['r4272 refuses to run: TEST DATABASE ONLY (production tracker rows present)',
                  'r4272 refuses to run: the hosted test database (its marker is present); these calls are for the dry-run database only',
                  'r4272 refuses to run: DRY-RUN DATABASE ONLY (dry-run database marker absent)',
                  'r4272 refuses to run: user ']

# The commit seal: the FIRST statement of every rolled-back call (and the last of seal-probe.sql). One top-level DO block
# whose failure refuses the call (R4272_REFUSED), that creates a temp table, a pg_temp trigger function that raises, a DEFERRABLE INITIALLY DEFERRED
# constraint trigger on that table (enabled ALWAYS), and inserts one row. The queued deferred event fires at any COMMIT
# and raises, so the transaction can only end in an error; the call's own final RAISE ends it before any COMMIT.
SEAL_TAG = 'r4272_seal'
SEAL_TABLE = 'r4272_seal_t'
SEAL_FN = 'r4272_seal_fn'
SEAL_TEXT = 'R4272_SEAL: this call never commits'


def seal_block():
    return f"""DO ${SEAL_TAG}$
BEGIN
  BEGIN
    IF pg_catalog.current_setting('session_replication_role') <> 'origin' THEN
      RAISE EXCEPTION 'session_replication_role is %', pg_catalog.current_setting('session_replication_role');
    END IF;
    CREATE TEMP TABLE {SEAL_TABLE} (n int NOT NULL);
    CREATE FUNCTION pg_temp.{SEAL_FN}() RETURNS trigger LANGUAGE plpgsql AS $r4272_sealfn$
BEGIN
  RAISE EXCEPTION '{SEAL_TEXT}';
END
$r4272_sealfn$;
    CREATE CONSTRAINT TRIGGER {SEAL_TAG} AFTER INSERT ON pg_temp.{SEAL_TABLE} DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION pg_temp.{SEAL_FN}();
    ALTER TABLE pg_temp.{SEAL_TABLE} ENABLE ALWAYS TRIGGER {SEAL_TAG};
    INSERT INTO pg_temp.{SEAL_TABLE} (n) VALUES (1);
  EXCEPTION WHEN query_canceled OR OTHERS THEN
    RAISE EXCEPTION '{REFUSED_TAG}seal: %', SQLERRM;
  END;
END
${SEAL_TAG}$;
"""


# what init reads back about the seal (catalogue only; a queued event is not visible from SQL)
SEAL_READ = (f"(SELECT pg_catalog.jsonb_build_object('triggers', count(*), "
             f"'deferrable', coalesce(bool_and(t.tgdeferrable), false), 'initdeferred', coalesce(bool_and(t.tginitdeferred), false), "
             f"'enabled', coalesce(pg_catalog.string_agg(t.tgenabled::text, ','), ''), 'constraint', coalesce(bool_and(t.tgconstraint <> 0), false), "
             f"'fn_in_pg_temp', coalesce(bool_and(EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.oid = t.tgfoid AND p.pronamespace = pg_catalog.pg_my_temp_schema() "
             f"AND p.proname = {lit(SEAL_FN)})), false), "
             f"'rows', (SELECT count(*) FROM pg_temp.{SEAL_TABLE})) "
             f"FROM pg_catalog.pg_trigger t WHERE t.tgrelid = pg_catalog.to_regclass('pg_temp.{SEAL_TABLE}'))")
SEAL_ARMED = {'triggers': 1, 'deferrable': True, 'initdeferred': True, 'enabled': 'A', 'constraint': True, 'fn_in_pg_temp': True, 'rows': 1}

LIMITS = """SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '120s';
SET LOCAL client_connection_check_interval = '2s';
"""


def init_block(call):
    return f"""DO $r4272_init$
DECLARE wal text; seal jsonb;
BEGIN
  BEGIN
    seal := {SEAL_READ};
    IF seal IS DISTINCT FROM {lit(json.dumps(SEAL_ARMED, sort_keys=True))}::jsonb THEN
      RAISE EXCEPTION 'seal not armed: %', seal::text;
    END IF;
    CREATE TEMP TABLE r4272_out (o int GENERATED ALWAYS AS IDENTITY, k text PRIMARY KEY, v jsonb NOT NULL) ON COMMIT DROP;
    BEGIN
      wal := (SELECT pg_catalog.sum(w.size)::text FROM pg_catalog.pg_ls_waldir() w);
    EXCEPTION WHEN query_canceled OR OTHERS THEN
      wal := 'not readable: ' || SQLERRM;
    END;
    {put('init', f"pg_catalog.jsonb_build_object('call', {lit(call)}, 'at', pg_catalog.clock_timestamp()::text, 'user', current_user::text, 'session_user', session_user::text, "
               "'search_path', pg_catalog.current_setting('search_path'), "
               "'search_path_schemas', pg_catalog.array_to_string(pg_catalog.current_schemas(false), ','), "
               "'db_bytes', pg_catalog.pg_database_size(current_database()), 'wal_lsn', pg_catalog.pg_current_wal_lsn()::text, "
               "'wal_dir_bytes', wal, 'server', pg_catalog.current_setting('server_version_num'), "
               "'lock_timeout', pg_catalog.current_setting('lock_timeout'), 'statement_timeout', pg_catalog.current_setting('statement_timeout'), "
               "'client_connection_check_interval', pg_catalog.current_setting('client_connection_check_interval'), "
               "'transaction_timeout', pg_catalog.current_setting('transaction_timeout', true), 'seal', 'armed', 'seal_read', seal)")};
  EXCEPTION WHEN query_canceled OR OTHERS THEN
    RAISE EXCEPTION '{REFUSED_TAG}init: %', SQLERRM;
  END;
END
$r4272_init$;
"""


def step_block(sid, body, halting=True, label=''):
    """one step: skipped (unproven) after a halt; else its own sub-transaction; any error recorded, not raised"""
    halt = ("\n      " + put('halt', "pg_catalog.jsonb_build_object('at', " + lit(sid) + ')') + " ON CONFLICT (k) DO NOTHING;") if halting else ''
    return f"""DO $r4272_{sid}$
DECLARE t0 timestamptz := pg_catalog.clock_timestamp();
BEGIN
  IF {HALTED} THEN
    {put(sid, UNPROVEN)};
  ELSE
    BEGIN
{body}
      {put(sid, f"pg_catalog.jsonb_build_object('r', 'ok', 'ms', {ms()}, 'user', current_user::text)")};
    EXCEPTION WHEN query_canceled OR OTHERS THEN
      {put(sid, f"pg_catalog.jsonb_build_object('r', 'error', 'state', SQLSTATE, 'msg', SQLERRM, 'msg_md5', pg_catalog.md5(SQLERRM), 'ms', {ms()})")};{halt}
    END;
  END IF;
END
$r4272_{sid}$;
"""


def exec_text(tag, text):
    return f"      EXECUTE {q(tag, text)};"


def ledger_insert(r):
    return (f"      INSERT INTO supabase_migrations.schema_migrations (version, name, statements) "
            f"VALUES ({lit(r['version'])}, {lit(r['name'])}, ARRAY[]::text[]);")


def postcheck_block(sid, pc_text, stage=None):
    """post-check as an expression; result recorded as row or error; with stage=(line, version, apply step) a stage row"""
    stage_sql = ''
    if stage:
        line, version, asid = stage
        stage_sql = f"""
  {put('s%02d' % line, f"pg_catalog.jsonb_build_object('line', {line}, 'version', {lit(version)}, 'apply', (SELECT o.v ->> 'r' FROM pg_temp.r4272_out o WHERE o.k = {lit(asid)}), "
       f"'postcheck', (SELECT CASE WHEN o.v ->> 'r' = 'unproven' THEN 'unproven' WHEN o.v #>> '{{row,postcheck}}' = 'ok' THEN 'ok' ELSE 'failed' END FROM pg_temp.r4272_out o WHERE o.k = {lit(sid)}), "
       f"'result', (SELECT CASE WHEN a.v ->> 'r' = 'error' THEN 'red' WHEN a.v ->> 'r' = 'unproven' OR p.v ->> 'r' = 'unproven' THEN 'unproven' "
       f"WHEN a.v ->> 'r' = 'ok' AND p.v #>> '{{row,postcheck}}' = 'ok' THEN 'green' ELSE 'red' END "
       f"FROM pg_temp.r4272_out a, pg_temp.r4272_out p WHERE a.k = {lit(asid)} AND p.k = {lit(sid)}))")};"""
    return f"""DO $r4272_{sid}$
DECLARE t0 timestamptz := pg_catalog.clock_timestamp(); r text;
BEGIN
  IF {HALTED} THEN
    {put(sid, UNPROVEN)};
  ELSE
    BEGIN
      EXECUTE 'SELECT pg_catalog.row_to_json(q)::text FROM (' || {q('r4272x_' + sid, as_select(pc_text))} || ') q' INTO r;
      {put(sid, f"pg_catalog.jsonb_build_object('r', 'row', 'row', r::jsonb, 'ms', {ms()})")};
    EXCEPTION WHEN query_canceled OR OTHERS THEN
      {put(sid, f"pg_catalog.jsonb_build_object('r', 'error', 'state', SQLSTATE, 'msg', SQLERRM, 'ms', {ms()})")};
    END;
  END IF;{stage_sql}
END
$r4272_{sid}$;
"""


def slot_block(line, version, asid):
    """a stage whose post-check is not in this build: applied, reported unproven"""
    return f"""DO $r4272_s{line:02d}$
BEGIN
  BEGIN
    {put('s%02d' % line, f"pg_catalog.jsonb_build_object('line', {line}, 'version', {lit(version)}, 'apply', (SELECT o.v ->> 'r' FROM pg_temp.r4272_out o WHERE o.k = {lit(asid)}), "
         "'postcheck', 'not in this build (held-files kit)', 'result', 'unproven')")};
  EXCEPTION WHEN query_canceled OR OTHERS THEN
    {put('s%02d' % line, "pg_catalog.jsonb_build_object('result', 'unproven', 'error', SQLERRM)")};
  END;
END
$r4272_s{line:02d}$;
"""


def end_measure_block():
    return f"""DO $r4272_measure$
DECLARE wal text;
BEGIN
  BEGIN
    BEGIN
      wal := (SELECT pg_catalog.sum(w.size)::text FROM pg_catalog.pg_ls_waldir() w);
    EXCEPTION WHEN query_canceled OR OTHERS THEN
      wal := 'not readable: ' || SQLERRM;
    END;
    {put('measure', "pg_catalog.jsonb_build_object('at', pg_catalog.clock_timestamp()::text, 'db_bytes', pg_catalog.pg_database_size(current_database()), "
         "'wal_bytes_this_call', pg_catalog.pg_wal_lsn_diff(pg_catalog.pg_current_wal_lsn(), ((SELECT o.v ->> 'wal_lsn' FROM pg_temp.r4272_out o WHERE o.k = 'init'))::pg_lsn), "
         "'wal_dir_bytes', wal, 'user', current_user::text)")};
  EXCEPTION WHEN query_canceled OR OTHERS THEN
    {put('measure', "pg_catalog.jsonb_build_object('r', 'error', 'msg', SQLERRM)")};
  END;
END
$r4272_measure$;
"""


def result_block():
    return f"""DO $r4272_end$
BEGIN
  RAISE EXCEPTION '{RESULT_TAG}%', (SELECT pg_catalog.jsonb_build_object('steps', pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object('k', o.k, 'v', o.v) ORDER BY o.o),
    'report_bytes', pg_catalog.length(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object('k', o.k, 'v', o.v) ORDER BY o.o)::text)) FROM pg_temp.r4272_out o)::text;
END
$r4272_end$;
"""


# ------------------------------------------------------------------------------------------------ base fix 0
def bf0_block():
    counts = ("pg_catalog.jsonb_build_object("
              "'cloud_message_files', (SELECT count(*) FROM public.cloud_message_files), "
              "'mcp_message_reads', (SELECT count(*) FROM public.mcp_message_reads), "
              "'mcp_message_reads_without_deal', (SELECT count(*) FROM public.mcp_message_reads r WHERE r.cloud_deal_id IS NULL), "
              "'mcp_connections_notice_version_2', (SELECT count(*) FROM public.mcp_connections c WHERE c.notice_version >= 2), "
              "'cloud_blob_erase_runs', (SELECT count(*) FROM public.cloud_blob_erase_runs), "
              "'sender_rule_sets_user_suppress_min_answers', (SELECT count(*) FROM public.sender_rule_sets s WHERE s.content -> 'thresholds' ? 'userSuppressMinAnswers'))")
    body = f"""      {put('bf0_counts', counts)};
""" + '\n'.join(f'      {stmt};' for _, stmt, _ in BF0_TABLES)
    return step_block('bf0', body)


def chain_blocks(model):
    out = []
    for c in model['chain']:
        sid = 'ch%02d' % c['step']
        if c['step'] == 30:
            # the role drop may be refused for postgres on this server: then the variant without the DO $rb4238$ block runs
            var = variant_4238(c['emb'])
            out.append(f"""DO $r4272_{sid}$
DECLARE t0 timestamptz := pg_catalog.clock_timestamp();
BEGIN
  IF {HALTED} THEN
    {put(sid, UNPROVEN)};
  ELSE
    BEGIN
{exec_text('r4272x_' + sid, c['emb'])}
      {put(sid, f"pg_catalog.jsonb_build_object('r', 'ok', 'variant', 'full', 'ms', {ms()}, 'user', current_user::text)")};
    EXCEPTION WHEN query_canceled OR OTHERS THEN
      {put(sid + '_full', "pg_catalog.jsonb_build_object('r', 'error', 'state', SQLSTATE, 'msg', SQLERRM)")};
      BEGIN
{exec_text('r4272x_' + sid + 'v', var)}
        {put(sid, f"pg_catalog.jsonb_build_object('r', 'ok', 'variant', 'without the role drop (lines 47-56)', 'ms', {ms()}, 'user', current_user::text)")};
      EXCEPTION WHEN query_canceled OR OTHERS THEN
        {put(sid, f"pg_catalog.jsonb_build_object('r', 'error', 'variant', 'without the role drop (lines 47-56)', 'state', SQLSTATE, 'msg', SQLERRM, 'ms', {ms()})")};
        {put('halt', "pg_catalog.jsonb_build_object('at', " + lit(sid) + ")")} ON CONFLICT (k) DO NOTHING;
      END;
    END;
  END IF;
END
$r4272_{sid}$;
""")
        else:
            out.append(step_block(sid, exec_text('r4272x_' + sid, c['emb'])))
    return out


def bf1_block():
    body = (f"      DELETE FROM supabase_migrations.schema_migrations WHERE version IN ({', '.join(lit(v) for v in LEDGER_LEFT)});")
    return step_block('bf1', body)


def bf2_sql(s, body):
    return s['head'] + body + '$fn$;'


def bf2_block(s):
    body = f"""      {put('bf2_before', "pg_catalog.jsonb_build_object('md5', (SELECT pg_catalog.md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public._sender_rule_set_invalid(jsonb)')), "
          "'acl', (SELECT p.proacl::text FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public._sender_rule_set_invalid(jsonb)')))")};
{exec_text('r4272x_bf2', bf2_sql(s, s['body']))}
      {put('bf2_after', "pg_catalog.jsonb_build_object('md5', (SELECT pg_catalog.md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public._sender_rule_set_invalid(jsonb)')), "
          "'acl', (SELECT p.proacl::text FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('public._sender_rule_set_invalid(jsonb)')))")};"""
    return step_block('bf2', body)


def bf3_block():
    lines = ["      PERFORM cron.alter_job(j.jobid, active := true) FROM cron.job j WHERE j.jobname = 'purge-learn-pilot-reports';"]
    for name, sched, src, cmd in CRON6:
        if name == 'purge-learn-pilot-reports':
            lines.append(f"      IF NOT EXISTS (SELECT 1 FROM cron.job j WHERE j.jobname = {lit(name)}) THEN\n"
                         f"        PERFORM cron.schedule({lit(name)}, {lit(sched)}, {lit(cmd)});\n      END IF;")
        else:
            lines.append(f"      PERFORM cron.schedule({lit(name)}, {lit(sched)}, {lit(cmd if cmd else STANDIN_COMMAND)});")
    return step_block('bf3', '\n'.join(lines))


# ------------------------------------------------------------------------------------------------ the baseline read
def baseline_sql(model):
    v35 = [model['by_line'][n]['version'] for n in model['pending']]
    n35 = [model['by_line'][n]['name'] for n in model['pending']]
    fvals = ',\n    '.join(f"({lit(i)}, {lit(n)}, {lit(w)})" for i, n, w in FINGERPRINTS)
    return f"""WITH
f(id, name, want) AS (VALUES
    {fvals}),
fr AS (SELECT f.id, f.name, f.want,
              (SELECT pg_catalog.string_agg(pg_catalog.md5(p.prosrc), ',' ORDER BY pg_catalog.md5(p.prosrc))
                 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname = f.name) AS got
         FROM f),
pol AS (SELECT 'policies ' || count(*) || ', command ' || coalesce(pg_catalog.string_agg(CASE y.polcmd WHEN '*' THEN 'ALL' ELSE y.polcmd::text END, ','), '-')
               || ', using md5 ' || coalesce(pg_catalog.string_agg(pg_catalog.md5(pg_catalog.pg_get_expr(y.polqual, y.polrelid)), ','), '-')
               || ', with check ' || coalesce(pg_catalog.string_agg(pg_catalog.md5(pg_catalog.pg_get_expr(y.polwithcheck, y.polrelid)), ','), 'none') AS got
          FROM pg_catalog.pg_policy y WHERE y.polrelid = pg_catalog.to_regclass('public.scim_tokens')),
lane AS (SELECT count(*) AS n, pg_catalog.string_agg(c.relname::text, ',' ORDER BY c.relname::text) AS names
           FROM pg_catalog.pg_class c WHERE c.relnamespace = 'public'::regnamespace
            AND (c.relname LIKE 'cloud\\_%' OR c.relname LIKE 'mcp\\_%' OR c.relname LIKE 'ai\\_app\\_%')),
keys AS (SELECT (SELECT count(*) FROM public.feature_definitions d WHERE d.key IN ({', '.join(lit(k) for k in FEATURE_KEYS)})) AS defs,
                (SELECT count(*) FROM public.organization_plans o WHERE o.feature_overrides ?| ARRAY[{', '.join(lit(k) for k in FEATURE_KEYS)}]) AS overrides),
led AS (SELECT count(*) AS n, pg_catalog.string_agg(m.version, ',' ORDER BY m.version) AS v FROM supabase_migrations.schema_migrations m
         WHERE m.version IN ({', '.join(lit(v) for v in v35)})
            OR m.name IN ({', '.join(lit(v) for v in n35)})),
red AS (
  SELECT fr.id || ' ' || fr.name || ': want ' || fr.want || ', got ' || coalesce(fr.got, '(none)') AS line FROM fr WHERE fr.got IS DISTINCT FROM fr.want
  UNION ALL SELECT 'F8 scim_tokens: want {F8_WANT}, got ' || pol.got FROM pol WHERE pol.got IS DISTINCT FROM {lit(F8_WANT)}
  UNION ALL SELECT 'R1 relations in public named cloud_*, mcp_*, ai_app_*: want 0, got ' || lane.n || ' (' || lane.names || ')' FROM lane WHERE lane.n <> 0
  UNION ALL SELECT 'R2a feature_definitions rows with key cloud_autosave, cloud_autosave_assignable or beta_updates: want 0, got ' || keys.defs FROM keys WHERE keys.defs <> 0
  UNION ALL SELECT 'R2b organization_plans rows whose feature_overrides hold one of those keys: want 0, got ' || keys.overrides FROM keys WHERE keys.overrides <> 0
  UNION ALL SELECT 'R3 ledger rows naming one of the 35: want 0, got ' || led.n || ' (' || led.v || ')' FROM led WHERE led.n <> 0)
SELECT pg_catalog.jsonb_build_object(
  'red', coalesce((SELECT pg_catalog.jsonb_agg(red.line ORDER BY red.line COLLATE "C") FROM red), '[]'::jsonb),
  'named', pg_catalog.jsonb_build_object(
    'server_version_num', pg_catalog.current_setting('server_version_num'),
    'extensions', (SELECT pg_catalog.jsonb_object_agg(e.extname, e.extversion) FROM pg_catalog.pg_extension e WHERE e.extname IN ('pg_cron', 'pg_net', 'supabase_vault', 'pgcrypto')),
    'mcp_reader_present', EXISTS (SELECT 1 FROM pg_catalog.pg_roles r WHERE r.rolname = 'mcp_reader'),
    'keepr_agent_present', EXISTS (SELECT 1 FROM pg_catalog.pg_roles r WHERE r.rolname = 'keepr_agent'),
    'postgres_createrole', (SELECT r.rolcreaterole FROM pg_catalog.pg_roles r WHERE r.rolname = 'postgres'),
    'bucket_cloud_deal_files', EXISTS (SELECT 1 FROM storage.buckets b WHERE b.id = 'cloud-deal-files'),
    'event_triggers_pgrst', (SELECT coalesce(pg_catalog.jsonb_agg(t.evtname::text ORDER BY t.evtname::text), '[]'::jsonb) FROM pg_catalog.pg_event_trigger t WHERE t.evtname::text LIKE 'pgrst%'),
    'vault_secrets', (SELECT count(*) FROM vault.secrets),
    'vault_erase_url_present', EXISTS (SELECT 1 FROM vault.secrets s WHERE s.name = {lit(ERASE_URL_SECRET)}),
    'cron', (SELECT coalesce(pg_catalog.jsonb_agg(j.jobname || ' | ' || j.schedule || ' | ' || CASE WHEN j.active THEN 'active' ELSE 'inactive' END ORDER BY j.jobname), '[]'::jsonb) FROM cron.job j),
    'ledger_rows', (SELECT count(*) FROM supabase_migrations.schema_migrations),
    'ledger_max', (SELECT max(m.version) FROM supabase_migrations.schema_migrations m),
    'ledger_solo_trial', (SELECT coalesce(pg_catalog.jsonb_agg(m.version ORDER BY m.version), '[]'::jsonb) FROM supabase_migrations.schema_migrations m
                           WHERE m.version IN ('20261031140000', '20261103231020', '20261103231406')),
    'default_acl_public', (SELECT coalesce(pg_catalog.jsonb_agg(pg_catalog.pg_get_userbyid(d.defaclrole)::text || ' ' || d.defaclobjtype::text || ' ' || d.defaclacl::text
                                   ORDER BY pg_catalog.pg_get_userbyid(d.defaclrole)::text, d.defaclobjtype), '[]'::jsonb)
                            FROM pg_catalog.pg_default_acl d WHERE d.defaclnamespace = 'public'::regnamespace),
    'search_path', pg_catalog.current_setting('search_path'),
    'user', current_user::text))
"""


def baseline_block(model, sid='base'):
    return f"""DO $r4272_{sid}$
DECLARE t0 timestamptz := pg_catalog.clock_timestamp(); r jsonb;
BEGIN
  IF {HALTED} THEN
    {put(sid, UNPROVEN)};
  ELSE
    BEGIN
      EXECUTE {q('r4272x_' + sid, baseline_sql(model))} INTO r;
      {put(sid, f"pg_catalog.jsonb_build_object('r', 'read', 'read', r, 'ms', {ms()})")};
    EXCEPTION WHEN query_canceled OR OTHERS THEN
      {put(sid, "pg_catalog.jsonb_build_object('r', 'error', 'state', SQLSTATE, 'msg', SQLERRM)")};
    END;
  END IF;
END
$r4272_{sid}$;
"""


# ------------------------------------------------------------------------------------------------ controls
def control_block(sid, model, mutate_sql, proof_sql, read_kind, read_text=None):
    """a control in a sub-transaction that is rolled back by raising: proof before, mutation, proof (applied), read,
    undo; proof after. read_kind: 'baseline' (the baseline read) or 'postcheck' (read_text is the post-check)."""
    if read_kind == 'baseline':
        read = f"""      BEGIN
        EXECUTE {q('r4272r_' + sid, baseline_sql(model))} INTO rr;
        got := pg_catalog.jsonb_build_object('read', rr);
      EXCEPTION WHEN query_canceled OR OTHERS THEN
        got := pg_catalog.jsonb_build_object('error', SQLERRM);
      END;"""
    else:
        read = f"""      BEGIN
        EXECUTE 'SELECT pg_catalog.row_to_json(q)::text FROM (' || {q('r4272r_' + sid, as_select(read_text))} || ') q' INTO rt;
        got := pg_catalog.jsonb_build_object('row', rt::jsonb);
      EXCEPTION WHEN query_canceled OR OTHERS THEN
        got := pg_catalog.jsonb_build_object('error', SQLERRM);
      END;"""
    return f"""DO $r4272_{sid}$
DECLARE t0 timestamptz := pg_catalog.clock_timestamp(); v_before text; v_applied text; v_after text; got jsonb; rr jsonb; rt text; ce text;
BEGIN
  IF {HALTED} THEN
    {put(sid, UNPROVEN)};
  ELSE
    BEGIN
      v_before := ({proof_sql});
      BEGIN
{mutate_sql}
        v_applied := ({proof_sql});
{read}
        RAISE EXCEPTION 'r4272 undo {sid}';
      EXCEPTION WHEN query_canceled OR OTHERS THEN
        IF SQLERRM IS DISTINCT FROM 'r4272 undo {sid}' THEN ce := SQLERRM; END IF;
      END;
      v_after := ({proof_sql});
      {put(sid, f"pg_catalog.jsonb_build_object('r', 'done', 'before', v_before, 'applied', v_applied, 'after', v_after, 'got', got, 'control_error', ce, 'ms', {ms()})")};
    EXCEPTION WHEN query_canceled OR OTHERS THEN
      {put(sid, "pg_catalog.jsonb_build_object('r', 'error', 'state', SQLSTATE, 'msg', SQLERRM)")};
    END;
  END IF;
END
$r4272_{sid}$;
"""


def fn_md5_sql(sig):
    return f"SELECT pg_catalog.md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(sig)})"


def refusal_block(sid, text, want_ledger_absent):
    """apply a wrapper inside a sub-transaction where it must refuse; record the error and the ledger after"""
    return f"""DO $r4272_{sid}$
DECLARE t0 timestamptz := pg_catalog.clock_timestamp(); e text; led_before bigint; led_after bigint;
BEGIN
  IF {HALTED} THEN
    {put(sid, UNPROVEN)};
  ELSE
    BEGIN
      led_before := (SELECT count(*) FROM supabase_migrations.schema_migrations);
      BEGIN
{exec_text('r4272x_' + sid, text)}
        e := NULL;
        RAISE EXCEPTION 'r4272 undo {sid}';
      EXCEPTION WHEN query_canceled OR OTHERS THEN
        IF SQLERRM IS DISTINCT FROM 'r4272 undo {sid}' THEN e := SQLERRM; ELSE e := '(no refusal: the file applied)'; END IF;
      END;
      led_after := (SELECT count(*) FROM supabase_migrations.schema_migrations);
      {put(sid, f"pg_catalog.jsonb_build_object('r', 'done', 'refusal', e, 'ledger_before', led_before, 'ledger_after', led_after, "
          f"'ledger_row_absent', NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = {lit(want_ledger_absent)}), 'ms', {ms()})")};
    EXCEPTION WHEN query_canceled OR OTHERS THEN
      {put(sid, "pg_catalog.jsonb_build_object('r', 'error', 'state', SQLSTATE, 'msg', SQLERRM)")};
    END;
  END IF;
END
$r4272_{sid}$;
"""


def vault_block():
    body = (f"      IF EXISTS (SELECT 1 FROM vault.secrets s WHERE s.name = {lit(ERASE_URL_SECRET)}) THEN\n"
            f"        RAISE EXCEPTION 'r4272 vault step: a secret named {ERASE_URL_SECRET} already exists';\n      END IF;\n"
            f"      PERFORM vault.create_secret({lit(VAULT_PLACEHOLDER)}, {lit(ERASE_URL_SECRET)}, 'rehearsal placeholder');")
    return step_block('vault', body)


def body_of(text, head, open_tag, close):
    """(start index of the CREATE, body between open_tag and close) for the one CREATE starting with head"""
    need(text.count(head) == 1, 'function head not unique', head)
    i = text.index(head)
    b0 = text.index(open_tag, i) + len(open_tag)
    b1 = text.index(close, b0)
    return i, text[b0:b1], text[i:b1 + len(close)]


def comment_mutant(text, head, open_tag, close, note):
    """the CREATE statement for one function with one comment line added at the top of its body"""
    _, body, stmt = body_of(text, head, open_tag, close)
    need(stmt.count(open_tag) == 1, 'mutant: open tag not unique in the statement')
    new_stmt = stmt.replace(open_tag, open_tag + '\n-- ' + note, 1)
    need(new_stmt != stmt, 'mutant: not applied')
    return new_stmt, md5(body), md5('\n-- ' + note + body)


# ------------------------------------------------------------------------------------------------ old desktop
OD_SUBS = ('old', 'new', 'm1', 'm2', 'm3')
OD_PAYLOAD = '''[
  {"template_id": null, "template_name": "Purchase", "sort_order": 0, "items": [
    {"title": "Inspection report", "local_item_id": "r4272-li-1", "description": "Signed copy", "is_required": true,
     "expected_document_type": "inspection", "is_checked": true, "note": "x", "sort_order": 0,
     "links": [{"kind": "attachment", "label": "Report", "sort_order": 0, "local_ids": ["r4272-att", "r4272-att-missing"]}]},
    {"title": "Appraisal", "local_item_id": "r4272-li-2", "description": null, "is_required": false,
     "expected_document_type": null, "is_checked": false, "note": null, "sort_order": 1, "links": []}]},
  {"template_id": null, "template_name": "My items", "sort_order": 1, "items": [
    {"title": "Call the lender", "local_item_id": "r4272-li-3", "description": null, "is_required": false,
     "expected_document_type": null, "is_checked": false, "note": "   ", "sort_order": 0,
     "links": [{"kind": "email", "label": "Mail", "sort_order": 0, "local_ids": ["r4272-email"]},
               {"kind": "text", "label": "Texts", "sort_order": 1, "local_ids": ["r4272-sms", "r4272-legacy", "r4272-copy-other"],
                "external_ids": ["", "", "r4272-ext-copy"]}]}]}
]'''
OD_ANSWER = {'checklists': 2, 'items': 3, 'links': 3, 'members': 5, 'dropped_members': 1, 'dropped_links': 0,
             'carry': {'status': 'done', 'carried': 1, 'cleared': 0, 'removed': 0, 'unavailable': None}}
# M1-M3 (old-desktop-proof.md section 5): exact-string replaces in the 20261119100000 snapshot statement
OD_MUTANTS = [('m1', "THEN 1 END;", "THEN 1 ELSE 1 END;", ['new_columns']),
              ('m2', "              it ->> 'note',\n", "              NULLIF(btrim(it ->> 'note'), ''),\n", ['items']),
              ('m3', "(m.channel IS DISTINCT FROM 'email' OR COALESCE(m.message_type, 'email') <> 'email')", "m.channel <> 'email'",
               ['answer', 'members'])]
OD_FIXTURE_CITES = [
    'supabase/tests/backlog-4263-pr11/harness-11a.sql:286-299 (auth.users, public.users, organizations, organization_members, organization_plans rows; session_replication_role replica, then origin)',
    'supabase/tests/backlog-4263-pr11/harness-11a.sql:332-338 (uploading submissions, one attachment with local_attachment_id)',
    'supabase/tests/backlog-4263-pr11/harness-11a.sql:44-60 (calls as the agent: request.jwt.claims, SET LOCAL ROLE authenticated, RESET ROLE)',
    'supabase/tests/backlog-3968/probe.sql:38-44 (submission_messages rows: email/email, sms/text, email/text, external_id)',
    'supabase/migrations/20260929120000_backlog_3607_checklist_add_remove.sql:422-437 (the parent version the carry reads: same org, local transaction, submitter, version n-1)',
]


def snap_stmt(model):
    t = model['by_line'][SNAP_MIG_LINE]['text']
    i, body, stmt = body_of(t, 'CREATE OR REPLACE FUNCTION public.snapshot_submission_checklists(', 'AS $$', '$$;')
    return stmt, body


def od_mutants(model):
    stmt, body = snap_stmt(model)
    out = []
    for mid, old, new, diff in OD_MUTANTS:
        need(stmt.count(old) >= 1, 'old-desktop mutant', mid, 'anchor not found')
        ms_ = stmt.replace(old, new, 1)
        need(ms_ != stmt, 'old-desktop mutant', mid, 'not applied')
        b = ms_[ms_.index('AS $$') + 5:ms_.rindex('$$;')]
        out.append({'id': mid, 'stmt': ms_, 'md5': md5(b), 'diff': diff})
    return out, md5(body)


def od_rows_sql(var):
    return f"""pg_catalog.jsonb_build_object(
          'checklists', (SELECT coalesce(pg_catalog.jsonb_agg(pg_catalog.to_jsonb(h) - 'id' - 'submission_id' - 'created_at' - 'updated_at' ORDER BY h.sort_order, h.template_name), '[]'::jsonb)
                           FROM public.submission_checklists h WHERE h.submission_id = {var}),
          'items', (SELECT coalesce(pg_catalog.jsonb_agg(pg_catalog.to_jsonb(i) - 'id' - 'submission_id' - 'submission_checklist_id' - 'created_at' - 'updated_at'
                                                         - 'attribution_v' - 'note_by_kind' - 'note_by_app' ORDER BY i.title, i.sort_order), '[]'::jsonb)
                      FROM public.submission_checklist_items i WHERE i.submission_id = {var}),
          'links', (SELECT coalesce(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object('item', i.title) || (pg_catalog.to_jsonb(l) - 'id' - 'submission_id' - 'submission_checklist_item_id' - 'created_at' - 'updated_at')
                                                         ORDER BY i.title, l.label), '[]'::jsonb)
                      FROM public.submission_checklist_links l JOIN public.submission_checklist_items i ON i.id = l.submission_checklist_item_id WHERE l.submission_id = {var}),
          'members', (SELECT coalesce(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object('link', l.label, 'kind', m.kind, 'local', coalesce(a.local_attachment_id, g.local_message_id))
                                                           ORDER BY l.label, m.kind, coalesce(a.local_attachment_id, g.local_message_id)), '[]'::jsonb)
                        FROM public.submission_checklist_link_members m JOIN public.submission_checklist_links l ON l.id = m.link_id
                        LEFT JOIN public.submission_attachments a ON a.id = m.submission_attachment_id
                        LEFT JOIN public.submission_messages g ON g.id = m.submission_message_id WHERE m.submission_id = {var}))"""


def od_call(var_ans, sub):
    sv = f"pg_catalog.md5('r4272-od:S{sub}')::uuid"
    return f"""          BEGIN
            PERFORM pg_catalog.set_config('request.jwt.claims', pg_catalog.json_build_object('sub', a_id, 'role', 'authenticated')::text, true);
            PERFORM pg_catalog.set_config('request.jwt.claim.sub', a_id::text, true);
            PERFORM pg_catalog.set_config('request.jwt.claim.role', 'authenticated', true);
            EXECUTE 'SET LOCAL ROLE authenticated';
            u_inside := current_user::text;
            EXECUTE 'SELECT public.snapshot_submission_checklists($1, $2)' INTO {var_ans} USING {sv}, payload;
            EXECUTE 'RESET ROLE';
            PERFORM pg_catalog.set_config('request.jwt.claims', '', true);
            PERFORM pg_catalog.set_config('request.jwt.claim.sub', '', true);
            PERFORM pg_catalog.set_config('request.jwt.claim.role', '', true);
          EXCEPTION WHEN query_canceled OR OTHERS THEN
            {var_ans} := pg_catalog.jsonb_build_object('call_error', SQLSTATE || ' ' || SQLERRM);
          END;"""


def od_diff_sql(ans_a, rows_a, ans_b, rows_b, newcols):
    parts = [f"CASE WHEN {ans_a} IS DISTINCT FROM {ans_b} THEN 'answer' END"]
    for k in ('checklists', 'items', 'links', 'members'):
        parts.append(f"CASE WHEN {rows_a} -> '{k}' IS DISTINCT FROM {rows_b} -> '{k}' THEN '{k}' END")
    parts.append(f"CASE WHEN {newcols} IS NOT TRUE THEN 'new_columns' END")
    return "(SELECT coalesce(pg_catalog.jsonb_agg(x ORDER BY x), '[]'::jsonb) FROM unnest(ARRAY[" + ', '.join(parts) + "]) x WHERE x IS NOT NULL)"


def od_newcols(sub):
    sv = f"pg_catalog.md5('r4272-od:S{sub}')::uuid"
    return (f"EXECUTE 'SELECT bool_and(i.attribution_v IS NULL AND i.note_by_kind IS NULL AND i.note_by_app IS NULL) "
            f"FROM public.submission_checklist_items i WHERE i.submission_id = $1' INTO nc USING {sv};")


def od_block(model, sid, mode):
    """the old-desktop stage (mode 'full', in C3 before line 31) or its fixture probe (mode 'probe', in C0: fixtures and
    the OLD call only). Everything runs in one sub-transaction that is rolled back by raising; results travel out in
    variables."""
    stmt, new_body = snap_stmt(model)
    muts, _ = od_mutants(model)
    mig = model['by_line'][SNAP_MIG_LINE]['text']
    subs = OD_SUBS if mode == 'full' else ('old',)
    fx = []
    for s in subs:
        P = f"pg_catalog.md5('r4272-od:P{s}')::uuid"
        S = f"pg_catalog.md5('r4272-od:S{s}')::uuid"
        fx.append(f"""          INSERT INTO public.transaction_submissions (id, organization_id, submitted_by, local_transaction_id, property_address, status, version)
          VALUES ({P}, o_id, a_id, 'r4272-od-{s}', 'Fixture {s}', 'needs_changes', 1);
          INSERT INTO public.transaction_submissions (id, organization_id, submitted_by, local_transaction_id, property_address, status, version, parent_submission_id)
          VALUES ({S}, o_id, a_id, 'r4272-od-{s}', 'Fixture {s}', 'uploading', 2, {P});
          INSERT INTO public.submission_checklists (submission_id, template_id, template_name, sort_order) VALUES ({P}, NULL, 'Purchase', 0) RETURNING id INTO h_id;
          INSERT INTO public.submission_checklist_items (submission_id, submission_checklist_id, title, local_item_id, is_required, sort_order, reviewer_checked, reviewer_checked_by, reviewer_checked_at)
          VALUES ({P}, h_id, 'Appraisal', 'r4272-li-2', false, 1, true, r_id, '2026-12-01 00:00:00+00');
          INSERT INTO public.submission_attachments (submission_id, filename, storage_path, document_type, local_attachment_id)
          VALUES ({S}, 'r4272.pdf', 'r4272/{s}.pdf', 'other', 'r4272-att');
          INSERT INTO public.submission_messages (submission_id, local_message_id, channel, message_type, external_id) VALUES
            ({S}, 'r4272-email', 'email', 'email', NULL),
            ({S}, 'r4272-sms', 'sms', 'text', NULL),
            ({S}, 'r4272-legacy', 'email', 'text', NULL),
            ({S}, 'r4272-copy', 'sms', 'text', 'r4272-ext-copy');""")
    full = ''
    if mode == 'full':
        mut_sql = []
        for m in muts:
            mut_sql.append(f"""        BEGIN
          BEGIN
{exec_text('r4272x_od' + m['id'], m['stmt']).replace('      EXECUTE', '            EXECUTE', 1)}
            ma := ({fn_md5_sql('public.snapshot_submission_checklists(uuid,jsonb)')});
{od_call('ans_m', m['id'])}
            rows_m := {od_rows_sql(f"pg_catalog.md5('r4272-od:S{m['id']}')::uuid")};
            {od_newcols(m['id'])}
            mut := mut || pg_catalog.jsonb_build_object({lit(m['id'])}, pg_catalog.jsonb_build_object('applied', ma, 'answer', ans_m,
                     'diff', {od_diff_sql('ans_old', 'rows_old', 'ans_m', 'rows_m', 'nc')}));
            RAISE EXCEPTION 'r4272 undo {m['id']}';
          EXCEPTION WHEN query_canceled OR OTHERS THEN
            IF SQLERRM IS DISTINCT FROM 'r4272 undo {m['id']}' THEN
              mut := mut || pg_catalog.jsonb_build_object({lit(m['id'])}, pg_catalog.jsonb_build_object('error', SQLERRM));
            END IF;
          END;
        END;""")
        full = f"""
        -- apply the release file inside this sub-transaction, then the NEW body on S_new
{exec_text('r4272x_odmig', mig).replace('      EXECUTE', '        EXECUTE', 1)}
        md5_new := ({fn_md5_sql('public.snapshot_submission_checklists(uuid,jsonb)')});
{od_call('ans_new', 'new')}
        rows_new := {od_rows_sql("pg_catalog.md5('r4272-od:Snew')::uuid")};
        {od_newcols('new')}
        newcols := nc;
        cmp := {od_diff_sql('ans_old', 'rows_old', 'ans_new', 'rows_new', 'nc')};
{chr(10).join(mut_sql)}"""
    else:
        full = "\n        md5_new := NULL;"
    return f"""DO $r4272_{sid}$
DECLARE t0 timestamptz := pg_catalog.clock_timestamp();
  a_id uuid := pg_catalog.md5('r4272-od:A')::uuid; r_id uuid := pg_catalog.md5('r4272-od:R')::uuid; o_id uuid := pg_catalog.md5('r4272-od:O')::uuid;
  h_id uuid; payload jsonb := {lit(OD_PAYLOAD)}::jsonb;
  u_before text := current_user::text; u_inside text; u_after text; md5_before text; md5_new text; md5_after text;
  replica text; allowed jsonb; ans_old jsonb; ans_new jsonb; ans_m jsonb; rows_old jsonb; rows_new jsonb; rows_m jsonb;
  nc boolean; newcols boolean; cmp jsonb; mut jsonb := '{{}}'::jsonb; ma text; err text;
BEGIN
  IF {HALTED} THEN
    {put(sid, UNPROVEN)};
  ELSE
    BEGIN
      md5_before := ({fn_md5_sql('public.snapshot_submission_checklists(uuid,jsonb)')});
      BEGIN
        IF md5_before IS DISTINCT FROM '{SNAP_OLD_MD5}' THEN
          RAISE EXCEPTION 'r4272 old-desktop: snapshot_submission_checklists is not at {SNAP_OLD_MD5} (%)', md5_before;
        END IF;
        BEGIN
          EXECUTE 'SET LOCAL session_replication_role = replica';
          replica := 'replica';
        EXCEPTION WHEN query_canceled OR OTHERS THEN
          replica := 'origin (replica refused: ' || SQLERRM || ')';
        END;
        BEGIN
          INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
          SELECT x.id, x.email, 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000', '{{"provider":"email"}}', '{{}}', now(), now()
            FROM (VALUES (a_id, 'r4272-od-a@example.test'), (r_id, 'r4272-od-r@example.test')) x(id, email);
          INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
          SELECT x.id, x.email, 'email', x.id::text, x.n FROM (VALUES (a_id, 'r4272-od-a@example.test', 'Fixture A'), (r_id, 'r4272-od-r@example.test', 'Fixture R')) x(id, email, n)
          ON CONFLICT (id) DO NOTHING;
          INSERT INTO public.organizations (id, name, slug) VALUES (o_id, 'Fixture O', 'r4272-od-o');
          INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status)
          VALUES (pg_catalog.md5('r4272-od:M')::uuid, o_id, a_id, 'agent', 'active');
          INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
          SELECT o_id, (SELECT p.id FROM public.plans p WHERE p.tier = 'team' ORDER BY p.sort_order, p.name LIMIT 1),
                 '{{"transaction_checklists":{{"enabled":true}}}}'::jsonb;
        END;
        IF replica = 'replica' THEN
          EXECUTE 'SET LOCAL session_replication_role = origin';
        END IF;
{chr(10).join(fx)}
        BEGIN
          allowed := public.check_feature_access(o_id, 'transaction_checklists');
        EXCEPTION WHEN query_canceled OR OTHERS THEN
          allowed := pg_catalog.jsonb_build_object('error', SQLERRM);
        END;
{od_call('ans_old', 'old')}
        rows_old := {od_rows_sql("pg_catalog.md5('r4272-od:Sold')::uuid")};{full}
        RAISE EXCEPTION 'r4272 undo {sid}';
      EXCEPTION WHEN query_canceled OR OTHERS THEN
        IF SQLERRM IS DISTINCT FROM 'r4272 undo {sid}' THEN err := SQLSTATE || ' ' || SQLERRM; END IF;
      END;
      u_after := current_user::text;
      md5_after := ({fn_md5_sql('public.snapshot_submission_checklists(uuid,jsonb)')});
      {put(sid, f"pg_catalog.jsonb_build_object('r', 'done', 'error', err, 'user_before', u_before, 'user_inside', u_inside, 'user_after', u_after, "
          "'md5_before', md5_before, 'md5_new', md5_new, 'md5_after', md5_after, 'replication_role', replica, 'feature', allowed, "
          f"'answer_old', ans_old, 'rows_old_counts', pg_catalog.jsonb_build_object('checklists', pg_catalog.jsonb_array_length(rows_old -> 'checklists'), 'items', pg_catalog.jsonb_array_length(rows_old -> 'items'), "
          "'links', pg_catalog.jsonb_array_length(rows_old -> 'links'), 'members', pg_catalog.jsonb_array_length(rows_old -> 'members')), "
          f"'new_columns_null', newcols, 'diff', cmp, 'mutants', mut, 'ms', {ms()})")};
    EXCEPTION WHEN query_canceled OR OTHERS THEN
      {put(sid, "pg_catalog.jsonb_build_object('r', 'error', 'state', SQLSTATE, 'msg', SQLERRM)")};
    END;
  END IF;
END
$r4272_{sid}$;
"""


# ================================================================================================ calls
CALLS = ['c0', 'c1', 'c2', 'c3', 'c4', 'c4a', 'c4b']
CALL_FILE = {'c0': 'c0-structure.sql', 'c1': 'c1-block-b.sql', 'c2': 'c2-block-c.sql', 'c3': 'c3-block-d.sql',
             'c4': 'c4-block-e.sql', 'c4a': 'c4a-block-e1.sql', 'c4b': 'c4b-block-e2.sql'}
# (prefix: lines applied without a post-check, block: lines applied then post-checked)
CALL_SHAPE = {'c0': (None, []), 'c1': ([], list(range(8, 21))), 'c2': (list(range(8, 21)), list(range(21, 31))),
              'c3': (list(range(8, 31)), list(range(31, 35))), 'c4': (list(range(8, 35)), list(range(35, 47))),
              'c4a': (list(range(8, 35)), list(range(35, 41))), 'c4b': (list(range(8, 41)), list(range(41, 47)))}
CALL_WHAT = {
    'c0': 'the structure: chain, base fixes and the baseline read, with controls D0 (sender body) and D6 (line 9 applied) and the old-desktop fixture probe; no apply',
    'c1': 'block B: lines 8-20, each applied then post-checked; control D5 before line 20',
    'c2': 'block C: lines 8-20 applied; lines 21-30 each applied then post-checked; control D3 after line 23; postcheck-final.sql after line 30; control D4',
    'c3': 'block D: lines 8-30 applied; the old-desktop stage with M1-M3; lines 31-33 each applied then post-checked; control D1; the vault step; line 34',
    'c4': 'block E: lines 8-34 applied; lines 35-40 each applied then post-checked; control D2; lines 41-46; postcheck-final-4268.sql and the 20261117120000 post-check',
    'c4a': 'block E, first half: lines 8-34 applied; lines 35-40 each applied then post-checked',
    'c4b': 'block E, second half: lines 8-40 applied; control D2; lines 41-46 each applied then post-checked; postcheck-final-4268.sql and the 20261117120000 post-check',
}


def apply_text(r):
    """(text executed for the apply, kind)"""
    if r['wrapper']:
        return r['wtext'], 'apply file ' + r['wrapper']
    return None, 'migration text + ledger row'


def apply_block(model, sid, line):
    r = model['by_line'][line]
    t, _ = apply_text(r)
    if t is not None:
        return step_block(sid, exec_text('r4272x_' + sid, t))
    return step_block(sid, exec_text('r4272x_' + sid, r['text']) + '\n' + ledger_insert(r))


def d0_block(model, s):
    mut = exec_text('r4272x_d0', bf2_sql(s, s['repo_body'])).replace('      EXECUTE', '        EXECUTE', 1)
    return control_block('d0', model, mut, fn_md5_sql('public._sender_rule_set_invalid(jsonb)'), 'baseline')


def d6_block(model):
    r = model['by_line'][9]
    mut = (exec_text('r4272x_d6', r['text']).replace('      EXECUTE', '        EXECUTE', 1) + '\n  ' + ledger_insert(r))
    proof = "SELECT count(*)::text FROM supabase_migrations.schema_migrations m WHERE m.version = '20261112180000'"
    return control_block('d6', model, mut, proof, 'baseline')


def tombstone_mutant(model):
    t = model['by_line'][23]['text']
    stmt, before, after = comment_mutant(t, 'CREATE OR REPLACE FUNCTION public.cloud_tombstone(', 'AS $f$', '$f$;', 'rehearsal control')
    return stmt, before, after


TOMBSTONE = 'public.cloud_tombstone(uuid,uuid,text,uuid[])'


def d3_block(model, sid, read_path):
    stmt, _, _ = tombstone_mutant(model)
    mut = exec_text('r4272x_' + sid, stmt).replace('      EXECUTE', '        EXECUTE', 1)
    return control_block(sid, model, mut, fn_md5_sql(TOMBSTONE), 'postcheck', rd(read_path))


def learn_mutant(model):
    # the body of _learn_pilot_report_invalid as 20261112130000 left it (production's F1)
    t = rd('supabase/migrations/20261112130000_backlog_4219_learn_pilot_report.sql')
    stmt, before, after = comment_mutant(t, 'CREATE OR REPLACE FUNCTION public._learn_pilot_report_invalid(', 'AS $fn$', '$fn$;', 'rehearsal control')
    return stmt, before, after


def preread_sql():
    sig = 'public._learn_pilot_report_invalid(jsonb)'
    return (f"SELECT pg_catalog.jsonb_build_object('red', CASE WHEN ({fn_md5_sql(sig)}) IS NOT DISTINCT FROM '{FINGERPRINTS[0][2]}' THEN '[]'::jsonb "
            f"ELSE pg_catalog.jsonb_build_array('condition 15 _learn_pilot_report_invalid: want {FINGERPRINTS[0][2]}, got ' || coalesce(({fn_md5_sql(sig)}), '(none)')) END)")


def preread_block():
    return f"""DO $r4272_pre20$
DECLARE r jsonb;
BEGIN
  IF {HALTED} THEN
    {put('pre20', UNPROVEN)};
  ELSE
    BEGIN
      EXECUTE {q('r4272x_pre20', preread_sql())} INTO r;
      {put('pre20', "pg_catalog.jsonb_build_object('r', 'read', 'read', r)")};
    EXCEPTION WHEN query_canceled OR OTHERS THEN
      {put('pre20', "pg_catalog.jsonb_build_object('r', 'error', 'msg', SQLERRM)")};
    END;
  END IF;
END
$r4272_pre20$;
"""


def d5_block(model):
    stmt, _, _ = learn_mutant(model)
    mut = exec_text('r4272x_d5', stmt).replace('      EXECUTE', '        EXECUTE', 1)
    read = f"""      BEGIN
        EXECUTE {q('r4272r_d5', preread_sql())} INTO rr;
        got := pg_catalog.jsonb_build_object('read', rr);
      EXCEPTION WHEN query_canceled OR OTHERS THEN
        got := pg_catalog.jsonb_build_object('error', SQLERRM);
      END;"""
    blk = control_block('d5', model, mut, fn_md5_sql('public._learn_pilot_report_invalid(jsonb)'), 'baseline')
    # the same shape, reading the pre-read instead of the baseline
    a = blk.index("      BEGIN\n        EXECUTE $r4272r_d5$")
    b = blk.index("      END;", a) + len("      END;")
    return blk[:a] + read + blk[b:]


def build_call(model, call, s):
    """(text, steps) where steps = [(sid, kind, info)] in order"""
    parts = [header(model, call), seal_block(), LIMITS, guard_block(), init_block(call)]
    steps = [('init', 'init', {})]
    parts.append(bf0_block())
    steps += [('bf0_counts', 'bf0_counts', {}), ('bf0', 'ok', {})]
    for c, blk in zip(model['chain'], chain_blocks(model)):
        parts.append(blk)
        steps.append(('ch%02d' % c['step'], 'chain', {'path': c['path']}))
    parts += [bf1_block(), bf2_block(s), bf3_block(), baseline_block(model)]
    steps += [('bf1', 'ok', {}), ('bf2_before', 'bf2_before', {}), ('bf2_after', 'bf2_after', {}), ('bf2', 'ok', {}),
              ('bf3', 'ok', {}), ('base', 'base', {})]
    prefix, block = CALL_SHAPE[call]
    if call == 'c0':
        parts += [d0_block(model, s), d6_block(model), od_block(model, 'odprobe', 'probe')]
        steps += [('d0', 'd0', {}), ('d6', 'd6', {}), ('odprobe', 'odprobe', {})]
    for line in prefix or []:
        if line in APPLIED_ON_PRODUCTION:
            continue
        if line == 34:
            parts.append(vault_block())
            steps.append(('vault', 'ok', {}))
        parts.append(apply_block(model, 'pa%02d' % line, line))
        steps.append(('pa%02d' % line, 'ok', {'line': line}))
    for line in block:
        if line in APPLIED_ON_PRODUCTION:
            continue
        r = model['by_line'][line]
        if line == 20 and call == 'c1':
            parts += [preread_block(), d5_block(model)]
            steps += [('pre20', 'pre20', {}), ('d5', 'd5', {})]
        if line == 31 and call == 'c3':
            parts.append(od_block(model, 'od', 'full'))
            steps.append(('od', 'od', {}))
        if line == 34:
            parts.append(refusal_block('d1', model['by_line'][34]['wtext'], '20261123120000'))
            steps.append(('d1', 'd1', {}))
            parts.append(vault_block())
            steps.append(('vault', 'ok', {}))
        if line == 41:
            parts.append(refusal_block('d2', model['by_line'][42]['wtext'], '20261203110000'))
            steps.append(('d2', 'd2', {}))
        asid, psid = 'a%02d' % line, 'p%02d' % line
        parts.append(apply_block(model, asid, line))
        steps.append((asid, 'ok', {'line': line}))
        if r['pcpath']:
            parts.append(postcheck_block(psid, rd(r['pcpath']), (line, r['version'], asid)))
            steps += [(psid, 'pc', {'line': line, 'path': r['pcpath']}), ('s%02d' % line, 'stage', {'line': line})]
        else:
            parts.append(slot_block(line, r['version'], asid))
            steps.append(('s%02d' % line, 'slot', {'line': line}))
        if line == 23 and call == 'c2':
            parts.append(d3_block(model, 'd3', model['by_line'][23]['pcpath']))
            steps.append(('d3', 'd3', {}))
        if line == 30 and call == 'c2':
            parts.append(postcheck_block('pfinal', rd(FINAL_TEN)))
            steps.append(('pfinal', 'pc', {'path': FINAL_TEN}))
            parts.append(d3_block(model, 'd4', FINAL_TEN))
            steps.append(('d4', 'd4', {}))
        if line == 46:
            parts.append(postcheck_block('pfinal4268', rd(FINAL_4268)))
            steps.append(('pfinal4268', 'pc', {'path': FINAL_4268}))
            parts.append(postcheck_block('p20again', rd(PC_4257)))
            steps.append(('p20again', 'pc', {'path': PC_4257}))
    parts += [end_measure_block(), result_block()]
    steps.append(('measure', 'measure', {}))
    return ''.join(p if p.endswith('\n') else p + '\n' for p in parts), steps


def header(model, call):
    prefix, block = CALL_SHAPE[call]
    lines = [f"-- {CALL_FILE[call]} (generated by {REL}/gen.py; do not hand-edit)",
             "-- DRY-RUN (NAS) DATABASE ONLY. ONE call, ONE transaction, ending in RAISE: nothing it does is kept. An answer that is",
             "-- not an error means the transaction committed: stop and read the state; never send it again.",
             f"-- Checks: {CALL_WHAT[call]}.",
             "-- Order: seal (a deferred check that fails any commit) -> limits -> guard -> capture table -> base fix 0 -> the 30-file rollback chain (newest first) -> base fixes 1-3",
             "--   -> baseline read" + (" -> controls -> RAISE." if call == 'c0' else " -> the block (apply k, then post-check k at once) -> controls -> RAISE."),
             f"-- Read with: python3 {REL}/gen.py read {call} <answer>   (PREDICTIONS.txt; every embedded file and md5: MANIFEST.txt)",
             "-- A red can mean an inexact rollback file as well as a wrong pin; each red is traced to one or the other before any",
             "-- kit file changes. A green at stage k is the evidence this rehearsal exists for."]
    return '\n'.join(lines) + '\n'


# ================================================================================================ the seal probe
PROBE_FILE = 'seal-probe.sql'
SEAL_OUTCOME = ('R4272_SEAL: a COMMIT was attempted and refused by the seal; nothing committed. STOP: never re-send, '
                'read the state')


def probe_text():
    """seal-probe.sql: the guard, the limits and the seal exactly as every call arms it; no final RAISE and no other
    statement. Its commit must be refused by the seal."""
    return ('-- seal-probe.sql (generated by ' + REL + '/gen.py; do not hand-edit)\n'
            '-- DRY-RUN (NAS) DATABASE ONLY. Arms the commit seal exactly as every rehearsal call does and ends there, with no\n'
            '-- final RAISE: its commit must fail with R4272_SEAL. Only temporary objects are created.\n'
            '-- Predicted: an error answer carrying R4272_SEAL. A success answer: STOP, the seal does not work.\n'
            '-- Read with: python3 ' + REL + '/gen.py read-probe <answer>\n'
            + guard_block() + LIMITS + seal_block())


# The probe's GREEN rule: green only when the seal's own raise text (ERROR:  P0001: R4272_SEAL: this call never commits) AND a
# non-zero client exit (exit 3 in the 599 shape, or the 400 error shape) are both present, no R4272_REFUSED, and no commit tag or
# success status anywhere in the answer. The seal text together with any sign of success (HTTP 200, a COMMIT tag) is STOP.
# Real answer, sitting of 2026-12-11 06:21 UTC (saved file r-seal-probe.out, md5 3016579406c0eb22f8bb7a9b97b63f8c): the 599 text reads
# "nas-sql: transport failure (exit 3): ERROR:  P0001: R4272_SEAL: ..." with NO "psql: " before ERROR, so that word is optional.
PROBE_599_RE = re.compile(r'^nas-sql: transport failure \(exit 3\): (?:psql: )?ERROR:  P0001: ' + re.escape(SEAL_TEXT))
COMMIT_TAG_RE = re.compile(r'(?m)^\s*COMMIT\s*$')


def read_probe(raw):
    code, obj, probs = envelope(raw)
    if probs:
        return [(False, 'answer', x) for x in probs]
    if code == '200':
        return [(False, STOP, 'HTTP 200: the probe COMMITTED, so the seal does not work. STOP: send no call')]
    if COMMIT_TAG_RE.search(raw) or '"COMMIT"' in raw or (isinstance(obj, dict) and isinstance(obj.get('message'), str) and COMMIT_TAG_RE.search(obj['message'])):
        return [(False, STOP, 'a COMMIT tag in the answer: a sign of success, so the seal is not shown. STOP: send no call')]
    if code == '599':
        m599 = obj.get('message') if isinstance(obj, dict) else None
        # a working seal arrives as exit 3 with the client's own error (no file locus), which the sender reports as a transport failure
        if isinstance(m599, str) and PROBE_599_RE.match(m599) and REFUSED_TAG.strip() not in m599:
            return [(True, 'seal', 'the commit was refused by the seal, as predicted (exit 3 shape): ' + m599[:300])]
        return [(False, STOP, 'HTTP 599: not the seal at commit. STOP: send no call; report')]
    if code != '400' or not isinstance(obj, dict) or not isinstance(obj.get('message'), str):
        return [(False, 'answer', f'unknown answer shape (status {code})')]
    msg = obj['message']
    # An error at the file level (HTTP 400) can only come from inside the file; a seal at commit has no file locus (exit 3, HTTP 599).
    if SEAL_TEXT in msg:
        return [(False, 'answer', 'the seal fired inside the file, not at commit (an HTTP 400 error carries a file locus): ' + msg[:300])]
    return [(False, 'answer', 'an error that is not the seal: ' + msg[:600])]


# ================================================================================================ the first pass (S1)
S1_GUARD = f"""SET TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '60s';
SET LOCAL lock_timeout = '3s';
DO $r4272s1_guard$
DECLARE n bigint := 0;
BEGIN
  BEGIN
    IF pg_catalog.to_regclass('public.pm_backlog_items') IS NOT NULL THEN
      EXECUTE 'SELECT count(*) FROM public.pm_backlog_items' INTO n;
    END IF;
    IF n > 100 OR coalesce((SELECT s.n_live_tup FROM pg_catalog.pg_stat_user_tables s WHERE s.relid = pg_catalog.to_regclass('public.pm_backlog_items')), 0) > 100 THEN
      RAISE EXCEPTION 'r4272 refuses to run: TEST DATABASE ONLY (production tracker rows present)';
    END IF;
    IF EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = ('53a38518' || '7695375e2e8695625a20a77a')) THEN   /*REFUSE:hosted*/
      RAISE EXCEPTION 'r4272 refuses to run: the hosted test database (its marker is present); these calls are for the dry-run database only';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM auth.users u WHERE md5(u.id::text) = '{NAS_MARKER}') THEN
      RAISE EXCEPTION 'r4272 refuses to run: DRY-RUN DATABASE ONLY (dry-run database marker absent)';
    END IF;
  EXCEPTION WHEN query_canceled OR OTHERS THEN
    RAISE EXCEPTION '{REFUSED_TAG}%', SQLERRM;
  END;
END
$r4272s1_guard$;
"""


def s1_counts():
    return ("SELECT pg_catalog.jsonb_build_object("
            "'cloud_message_files', (SELECT count(*) FROM public.cloud_message_files), "
            "'mcp_message_reads', (SELECT count(*) FROM public.mcp_message_reads), "
            "'mcp_message_reads_without_deal', (SELECT count(*) FROM public.mcp_message_reads r WHERE r.cloud_deal_id IS NULL), "
            "'mcp_connections_notice_version_2', (SELECT count(*) FROM public.mcp_connections c WHERE c.notice_version >= 2), "
            "'cloud_blob_erase_runs', (SELECT count(*) FROM public.cloud_blob_erase_runs), "
            "'sender_rule_sets_user_suppress_min_answers', (SELECT count(*) FROM public.sender_rule_sets s WHERE s.content -> 'thresholds' ? 'userSuppressMinAnswers'))::text;\n")


def s1_files(model):
    """{name: (text, source path or None)}"""
    out = {}
    hdr = lambda k, what: (f"-- s1/{k}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
                           "-- DRY-RUN (NAS) DATABASE ONLY. Read only: the transaction is READ ONLY, so nothing can be written.\n"
                           f"-- {what}\n-- Read with: python3 {REL}/gen.py read-s1 {k} <answer>\n")
    out['s1-a4-counts'] = (hdr('s1-a4-counts', 'Counts of the rows that make chain files refuse, and of sender rule sets with the 4212 key.') + S1_GUARD + s1_counts(), None)
    for n in range(20, 47):
        r = model['by_line'][n]
        out[f's1-postcheck-{r["version"]}'] = (hdr(f's1-postcheck-{r["version"]}', f'The post-check of apply-order line {n} as it is ({r["pcpath"]}), on the database as it is now.')
                                               + S1_GUARD + rd(r['pcpath']), r['pcpath'])
    for p in (FINAL_TEN, FINAL_4268):
        nm = os.path.basename(p)[:-4]
        out['s1-' + nm] = (hdr('s1-' + nm, f'{p} as it is, on the database as it is now.') + S1_GUARD + rd(p), p)
    return out


# ================================================================================================ predictions
NAS_LEDGER_LINE = 43           # the dry-run database holds lines 8-43 except 20 (rehearsal plan rev 2, A.1)
NAS_LEDGER_VERSION = '20261207100000'


def kit_model():
    """the kit generator's model, run from its source up to its command handling (it writes files at the end)"""
    path = os.path.join(REPO, KIT, 'gen.py')
    src = open(path, encoding='utf-8').read()
    marker = "if len(sys.argv) > 2 and sys.argv[1] == 'report':"
    need(src.count(marker) == 1, 'kit gen.py: command marker not found once')
    ns = {'__file__': path, '__name__': 'kit4263_for_4272'}
    old, sys.argv = sys.argv, ['gen.py']
    try:
        exec(compile(src[:src.index(marker)], path, 'exec'), ns)
    finally:
        sys.argv = old
    return ns


def s1_predictions(model, kit):
    """{label: {'kind': 'ok'|'failed'|'measure', 'ids': [...] exact set, 'subset': [...], 'lines': {id: text}}}"""
    out = {'s1-a4-counts': {'kind': 'measure', 'note': 'row counts, read only; any non-zero count is deleted inside each call by base fix 0 (or, for sender_rule_sets, named only)'}}
    cron_of = lambda k: {i: w.replace(' | active | ', ' | inactive | ') for i, (_, w) in kit['WANT'][k].items() if i.startswith('cron job ')}
    for n in range(20, 47):
        r = model['by_line'][n]
        label = 's1-postcheck-' + r['version']
        if n == 20:
            out[label] = {'kind': 'failed', 'ids': None, 'subset': ['fn_md5 public._learn_pilot_report_invalid(jsonb)', 'fn_present public._learn_pilot_signals_invalid(jsonb)',
                                                                    'ledger 20261117120000'], 'lines': {},
                          'note': 'line 20 is not applied on this database'}
            continue
        k = r['version']
        cron = cron_of(k)
        if n <= NAS_LEDGER_LINE:
            ids = sorted(set(kit['predicted_diffs'](k, NAS_LEDGER_VERSION)) | set(cron))
            now = kit['facts'](kit['stage_of'](NAS_LEDGER_VERSION), kit['keys_at'](k))
            lines = {}
            for i in ids:
                if i in cron:
                    lines[i] = f"{i}: want {kit['WANT'][k][i][1]}, got {cron[i]}"
                else:
                    lines[i] = f"{i}: want {kit['WANT'][k][i][1]}, got {now[i][1] if i in now else '(model: absent)'}"
            out[label] = {'kind': 'failed' if ids else 'ok', 'ids': ids, 'lines': lines,
                          'note': 'pins a later applied line changed' if ids else 'no later applied line changes a pinned object'}
        else:
            fns = [c.split(' ', 1)[1].replace('public.', '') for c in r['creates'].split(', ') if c.startswith('function ')]
            subset = sorted(set(cron) | {i for i in kit['WANT'][k] if i.endswith(' exists') and i.startswith('function ')
                                         and i.split(' ')[1].split('(')[0] in fns
                                         and not any(i.split(' ')[1].split('(')[0] in model['by_line'][m]['creates'] for m in range(8, NAS_LEDGER_LINE + 1))})
            out[label] = {'kind': 'failed', 'ids': None, 'subset': subset, 'lines': {i: f"{i}: want {kit['WANT'][k][i][1]}, got {cron[i]}" for i in cron},
                          'note': 'this line is not applied on this database'}
    fin = 'final'
    cron = cron_of(fin)
    ids = sorted(set(kit['predicted_diffs'](fin, NAS_LEDGER_VERSION)) | set(cron))
    out['s1-postcheck-final'] = {'kind': 'failed' if ids else 'ok', 'ids': ids,
                                 'lines': {i: (f"{i}: want {kit['WANT'][fin][i][1]}, got {cron[i]}" if i in cron else f"{i}: want {kit['WANT'][fin][i][1]}") for i in ids},
                                 'note': 'pins a later applied line changed, and the four lane cron jobs are inactive here'}
    cron = cron_of('final-4268')
    out['s1-postcheck-final-4268'] = {'kind': 'failed', 'ids': None, 'subset': sorted(cron), 'lines': {i: f"{i}: want {kit['WANT']['final-4268'][i][1]}, got {cron[i]}" for i in cron},
                                      'note': 'lines 44-46 are not applied here, and the lane cron jobs are inactive'}
    return out


def call_predictions(model, call, steps, s):
    """{sid: (label, rule)}; rule is a dict the reader applies"""
    p = {}
    tomb_stmt, tomb_before, tomb_after = tombstone_mutant(model)
    learn_stmt, learn_before, learn_after = learn_mutant(model)
    muts, new_md5 = od_mutants(model)
    for sid, kind, info in steps:
        if kind == 'init':
            p[sid] = ('limits and start', {'exact': {'user': 'postgres', 'session_user': 'postgres', 'lock_timeout': '3s', 'statement_timeout': '2min',
                                                     'client_connection_check_interval': '2s', 'transaction_timeout': '0',
                                                     'seal': 'armed', 'seal_read': SEAL_ARMED},
                                           'measure': ['db_bytes', 'wal_lsn', 'wal_dir_bytes', 'server', 'search_path', 'search_path_schemas']})
        elif kind == 'bf0_counts':
            p[sid] = ('base fix 0: row counts before the deletes', {'measure_all': True})
        elif kind in ('ok', 'chain'):
            p[sid] = (sid if kind == 'ok' else f"chain {sid[2:]}: {info['path']}", {'r': 'ok'} if sid != 'ch30' else {'r': 'ok', 'measure': ['variant']})
        elif kind == 'bf2_before':
            p[sid] = ('base fix 2: sender body before', {'exact': {'md5': SENDER_REPO_MD5}, 'measure': ['acl']})
        elif kind == 'bf2_after':
            p[sid] = ('base fix 2: sender body after', {'exact': {'md5': SENDER_PROD_MD5}, 'same_as': ('bf2_before', 'acl')})
        elif kind == 'base':
            p[sid] = ('baseline read: F1-F8, R1-R3 equal production', {'base_red': [], 'measure_named': True,
                                                                        'named_exact': {'vault_erase_url_present': False},
                                                                        'named_set': {'cron': CRON_WANT}})
        elif kind == 'd0':
            p[sid] = ('control D0: sender body back to the repository text', {
                'control': {'before': SENDER_PROD_MD5, 'applied': SENDER_REPO_MD5, 'after': SENDER_PROD_MD5},
                'base_red': [f'F3 _sender_rule_set_invalid: want {SENDER_PROD_MD5}, got {SENDER_REPO_MD5}']})
        elif kind == 'd6':
            p[sid] = ('control D6: line 9 applied in a sub-transaction', {
                'control': {'before': '0', 'applied': '1', 'after': '0'},
                'base_red': ['R2a feature_definitions rows with key cloud_autosave, cloud_autosave_assignable or beta_updates: want 0, got 2',
                             'R3 ledger rows naming one of the 35: want 0, got 1 (20261112180000)']})
        elif kind == 'odprobe':
            p[sid] = ('old-desktop fixture probe (fixtures and the old call only)', {
                'od': {'md5_before': SNAP_OLD_MD5, 'md5_after': SNAP_OLD_MD5, 'user_before': 'postgres', 'user_inside': 'authenticated',
                       'user_after': 'postgres', 'error': None},
                'measure': ['answer_old', 'feature', 'replication_role', 'rows_old_counts'], 'predicted_answer': OD_ANSWER})
        elif kind == 'od':
            p[sid] = ('old-desktop stage before line 31', {
                'od': {'md5_before': SNAP_OLD_MD5, 'md5_after': SNAP_OLD_MD5, 'md5_new': new_md5, 'user_before': 'postgres',
                       'user_inside': 'authenticated', 'user_after': 'postgres', 'error': None, 'diff': [], 'new_columns_null': True},
                'mutants': {m['id']: {'applied': m['md5'], 'diff': m['diff']} for m in muts},
                'measure': ['answer_old', 'feature', 'replication_role', 'rows_old_counts'], 'predicted_answer': OD_ANSWER})
        elif kind == 'pc':
            p[sid] = (f"post-check {info['path']}", {'pc_ok': True})
        elif kind == 'stage':
            p[sid] = (f"stage {info['line']} ({model['by_line'][info['line']]['version']})", {'stage': 'green'})
        elif kind == 'slot':
            p[sid] = (f"stage {info['line']} ({model['by_line'][info['line']]['version']})", {'stage': 'unproven'})
        elif kind in ('d3', 'd4'):
            path = model['by_line'][23]['pcpath'] if kind == 'd3' else FINAL_TEN
            name = '20261118120000' if kind == 'd3' else 'final'
            green = 'p23' if kind == 'd3' else 'pfinal'
            p[sid] = (f'control {kind.upper()}: {TOMBSTONE} body changed, {path} red on one line', {
                'control': {'before': tomb_before, 'applied': tomb_after, 'after': tomb_before},
                'pc_red': (f'invalid input syntax for type integer: "POSTCHECK {name} FAILED: function {TOMBSTONE[7:]} md5: want {tomb_before}, got {tomb_after} || REPORT ONLY: ', green)})
        elif kind == 'pre20':
            p[sid] = ('condition-15 pre-read before line 20', {'read_red': []})
        elif kind == 'd5':
            p[sid] = ('control D5: _learn_pilot_report_invalid body changed before line 20', {
                'control': {'before': learn_before, 'applied': learn_after, 'after': learn_before},
                'read_red': [f'condition 15 _learn_pilot_report_invalid: want {FINGERPRINTS[0][2]}, got {learn_after}']})
        elif kind == 'd1':
            p[sid] = ('control D1: line 34 before the vault step', {'refusal': 'BACKLOG-4263 E3: set vault secret cloud_blob_erase_url for this environment first'})
        elif kind == 'd2':
            p[sid] = ('control D2: line 42 before line 41', {'refusal': 'MIGRATION 20261203110000: 20261203100000 is not applied'})
        elif kind == 'measure':
            p[sid] = ('size and WAL at the end of the call', {'measure_all': True})
        else:
            raise Rule('no prediction for', sid, kind)
    return p


def refusal_sources(model):
    return {'d1': model['by_line'][34]['wtext'], 'd2': model['by_line'][42]['wtext']}


# ================================================================================================ the readers
STOP = 'STOP'


def envelope(raw):
    """(status, message or rows, problems) from a saved sender answer"""
    lines = [l for l in raw.replace('\r\n', '\n').split('\n') if l.strip() != '']
    st = [l for l in lines if l.startswith('kt-sql: HTTP ')]
    body = [l for l in lines if not l.startswith('kt-sql: ')]
    if not lines:
        return None, None, ['empty answer']
    if len(st) != 1:
        return None, None, [f'{len(st)} status lines (want exactly 1)']
    code = st[0][len('kt-sql: HTTP '):].strip()
    if len(body) != 1:
        return code, None, [f'{len(body)} body lines (want exactly 1)']
    try:
        obj = json.loads(body[0])
    except ValueError as e:
        return code, None, [f'body is not JSON: {e}']
    return code, obj, []


def read_call(call, raw, preds=None):
    """[(ok, label, text)]; fails closed"""
    out = []
    code, obj, probs = envelope(raw)
    if probs:
        return [(False, 'answer', p) for p in probs]
    if code == '200':
        return [(False, STOP, 'HTTP 200: the call did not end in an error, so the transaction COMMITTED. STOP: send nothing more, read the state (r0, P14, P15), never re-send')]
    if code == '599':
        return [(False, STOP, 'HTTP 599: transport failure. STOP: read the state (r0, P14, P15), never re-send. ' + str(obj)[:300])]
    if code != '400' or not isinstance(obj, dict) or not isinstance(obj.get('message'), str):
        return [(False, 'answer', f'unknown answer shape (status {code})')]
    msg = obj['message']
    if SEAL_TEXT.split(':')[0] + ':' in msg:
        return [(False, STOP, SEAL_OUTCOME + ' | ' + msg[:300])]
    if REFUSED_TAG in msg:
        return [(False, 'refused', msg[msg.index(REFUSED_TAG):][:400])]
    i = msg.find(RESULT_TAG)
    if i < 0:
        return [(False, 'answer', 'no result marker: ' + msg[:400])]
    try:
        res, _ = json.JSONDecoder().raw_decode(msg[i + len(RESULT_TAG):])
    except ValueError as e:
        return [(False, 'answer', f'result JSON unreadable: {e}')]
    if not isinstance(res, dict) or not isinstance(res.get('steps'), list):
        return [(False, 'answer', 'result has no steps list')]
    got = {}
    for s in res['steps']:
        if not isinstance(s, dict) or 'k' not in s or 'v' not in s:
            return [(False, 'answer', 'a step entry has no k / v')]
        got[s['k']] = s['v']
    out.append((True, 'report_bytes', f"{res.get('report_bytes')} (MEASURE)"))
    preds = preds if preds is not None else PRED_CACHE[call]
    if 'halt' in got:
        out.append((False, 'halt', f"the call halted at {got['halt']}; every later stage is UNPROVEN"))
    for sid in got:
        if sid not in preds and sid not in ('halt', 'ch30_full') :
            out.append((False, sid, 'not in PREDICTIONS'))
    for sid, (label, rule) in preds.items():
        v = got.get(sid)
        if v is None:
            out.append((False, sid, f'{label}: MISSING from the report'))
            continue
        out += judge(sid, label, rule, v, got)
        out += trace_lines(sid, label, v, got)
    if 'ch30_full' in got:
        out.append((True, 'ch30_full', f"MEASURE: the full rollback-4238 was refused ({json.dumps(got['ch30_full'])[:300]}); the variant ran; mcp_reader is a named difference"))
    return out


def judge(sid, label, rule, v, got):
    out = []
    bad = lambda why: out.append((False, sid, f'{label}: {why}'))
    good = lambda why: out.append((True, sid, f'{label}: {why}'))
    if v.get('r') == 'unproven':
        bad('UNPROVEN (an earlier step failed)')
        return out
    if v.get('r') == 'error':
        bad(f"ERROR {v.get('state')} {str(v.get('msg'))[:1500]}")
        return out
    if 'exact' in rule:
        diffs = [f'{k}: want {w!r}, got {v.get(k)!r}' for k, w in rule['exact'].items() if v.get(k) != w]
        (bad if diffs else good)('; '.join(diffs) if diffs else 'as predicted')
    if 'same_as' in rule:
        other, key = rule['same_as']
        o = got.get(other) or {}
        (good if v.get(key) == o.get(key) else bad)(f'{key} {"unchanged" if v.get(key) == o.get(key) else "CHANGED"}: {v.get(key)!r}')
    if rule.get('measure_all'):
        good('MEASURE ' + json.dumps(v)[:600])
    for k in rule.get('measure', []):
        out.append((True, sid, f'{label}: MEASURE {k} = {json.dumps(v.get(k))[:600]}'))
    if rule.get('r'):
        (good if v.get('r') == rule['r'] else bad)(f"r = {v.get('r')!r}")
    if 'base_red' in rule:
        if 'control' in rule:
            rd_ = ((v.get('got') or {}).get('read') or {}).get('red')
        else:
            rd_ = (v.get('read') or {}).get('red')
        (good if rd_ == rule['base_red'] else bad)(f"red lines {json.dumps(rd_)} (predicted {json.dumps(rule['base_red'])})")
        if rule.get('measure_named'):
            out.append((True, sid, 'named differences (MEASURE): ' + json.dumps((v.get('read') or {}).get('named'))[:1500]))
        for k, w in (rule.get('named_exact') or {}).items():
            gv = ((v.get('read') or {}).get('named') or {}).get(k)
            (good if gv == w else bad)(f'{k} = {gv!r} (predicted {w!r})')
        for k, w in (rule.get('named_set') or {}).items():
            gv = ((v.get('read') or {}).get('named') or {}).get(k)
            if not isinstance(gv, list) or not all(isinstance(x, str) for x in gv):
                bad(f'{k}: not a list of strings: {json.dumps(gv)[:400]}')
                continue
            miss, extra = sorted(set(w) - set(gv)), sorted(set(gv) - set(w))
            dup = len(gv) != len(set(gv))
            (bad if miss or extra or dup else good)(
                f'{k}: exactly the {len(w)} predicted, all active' if not (miss or extra or dup)
                else f'{k}: RED baseline: missing {json.dumps(miss)}, extra {json.dumps(extra)}' + (', duplicates' if dup else ''))
    if 'read_red' in rule:
        rd_ = ((v.get('got') or {}).get('read') or {}).get('red') if 'control' in rule else (v.get('read') or {}).get('red')
        (good if rd_ == rule['read_red'] else bad)(f"red lines {json.dumps(rd_)} (predicted {json.dumps(rule['read_red'])})")
    if 'control' in rule:
        c = rule['control']
        diffs = [f'{k}: want {w}, got {v.get(k)}' for k, w in c.items() if v.get(k) != w]
        if v.get('control_error'):
            diffs.append('control error: ' + str(v['control_error'])[:400])
        (bad if diffs else good)('mutation proven applied and undone' if not diffs else '; '.join(diffs))
    if 'pc_red' in rule:
        head, green = rule['pc_red']
        g = got.get(green) or {}
        rep = ((g.get('row') or {}).get('report_only')) if g.get('r') == 'row' else None
        want = None if rep is None else {'error': head + (rep or 'none') + '"'}
        (good if want is not None and v.get('got') == want else bad)(
            f"red on exactly one line: got {json.dumps(v.get('got'))[:800]}" + ('' if want is None else f" (predicted {json.dumps(want)[:800]})"))
    if rule.get('pc_ok'):
        row = v.get('row') if v.get('r') == 'row' else None
        if isinstance(row, dict) and row.get('postcheck') == 'ok':
            good('ok; report_only (MEASURE, predicted \'\'): ' + json.dumps(row.get('report_only'))[:800])
        else:
            bad(f"not ok: {json.dumps(v)[:3000]}")
    if 'stage' in rule:
        (good if v.get('result') == rule['stage'] else bad)(f"{v.get('result')} (apply {v.get('apply')}, post-check {v.get('postcheck')})"
                                                             + (' — waits for the held-files kit; proven by a later call' if v.get('result') == 'unproven' else ''))
    if 'refusal' in rule:
        okr = v.get('refusal') == rule['refusal'] and v.get('ledger_before') == v.get('ledger_after') and v.get('ledger_row_absent') is True
        (good if okr else bad)(f"refusal {v.get('refusal')!r}; ledger {v.get('ledger_before')} -> {v.get('ledger_after')}, row absent {v.get('ledger_row_absent')}")
    if 'od' in rule:
        diffs = [f'{k}: want {w!r}, got {v.get(k)!r}' for k, w in rule['od'].items() if v.get(k) != w]
        (bad if diffs else good)('; '.join(diffs) if diffs else 'old and new answers and all four tables equal; new columns NULL; users and bodies as predicted'
                                 if 'diff' in rule['od'] else 'fixtures and the old call ran; users and bodies as predicted')
        a = v.get('answer_old')
        out.append((True, sid, f"{label}: MEASURE old answer {json.dumps(a)} (predicted {json.dumps(rule['predicted_answer'])}{', equal' if a == rule['predicted_answer'] else ', DIFFERS: read before the next call'})"))
        for k in rule.get('measure', []):
            if k != 'answer_old':
                out.append((True, sid, f'{label}: MEASURE {k} = {json.dumps(v.get(k))[:400]}'))
        for mid, w in (rule.get('mutants') or {}).items():
            m = (v.get('mutants') or {}).get(mid)
            if not isinstance(m, dict) or 'error' in m:
                bad(f'mutant {mid}: {json.dumps(m)[:400]}')
                continue
            if m.get('applied') != w['applied']:
                bad(f"mutant {mid} not proven applied: md5 {m.get('applied')} (want {w['applied']})")
            elif not m.get('diff'):
                bad(f'mutant {mid} did NOT turn the compare red: the stage fails')
            else:
                good(f"mutant {mid} red on {m.get('diff')}" + ('' if m.get('diff') == w['diff'] else f" (MEASURE: predicted {w['diff']})"))
    return out


def read_s1(label, raw, preds=None):
    preds = preds if preds is not None else S1_PRED_CACHE
    p = preds.get(label)
    if p is None:
        return [(False, label, 'unknown label')]
    code, obj, probs = envelope(raw)
    if probs:
        return [(False, label, x) for x in probs]
    if code == '599':
        return [(False, STOP, 'HTTP 599: transport failure. STOP: read the state, never re-send')]
    if code == '200':
        if not isinstance(obj, list) or not all(isinstance(x, dict) and set(x) == {'line'} for x in obj):
            return [(False, label, 'HTTP 200 with an unknown body')]
        rows = [x['line'] for x in obj if x['line'] not in ('SET', 'DO')]
        if len(rows) != 1:
            return [(False, label, f'{len(rows)} result rows (want 1)')]
        if p['kind'] == 'measure':
            return [(True, label, 'MEASURE ' + rows[0][:1500])]
        pc, _, rep = rows[0].partition('|')
        if pc != 'ok':
            return [(False, label, 'unknown row: ' + rows[0][:400])]
        if p['kind'] == 'ok':
            return [(True, label, "ok as predicted; report_only (MEASURE): " + rep[:800])]
        return [(False, label, f"ok, but predicted FAILED on {p.get('ids') or p.get('subset')}")]
    if code != '400' or not isinstance(obj, dict) or not isinstance(obj.get('message'), str):
        return [(False, label, f'unknown answer shape (status {code})')]
    msg = obj['message']
    if REFUSED_TAG in msg:
        return [(False, label, 'refused: ' + msg[msg.index(REFUSED_TAG):][:300])]
    m = re.search(r'POSTCHECK (\S+) FAILED: (.*?) \|\| REPORT ONLY: (.*)"', msg.split('\nCONTEXT:')[0], re.S)
    if not m:
        return [(False, label, 'error that is not a post-check answer: ' + msg[:400])]
    must = m.group(2)
    ids = sorted(x.strip() for x in re.findall(r'(?:^|\| )([^|]+?): want ', must))
    out = []
    if p['kind'] == 'ok':
        return [(False, label, f'FAILED, predicted ok: {ids}')]
    if p['kind'] == 'failed' and p.get('ids') is not None:
        if ids == sorted(p['ids']):
            out.append((True, label, f'FAILED on exactly the predicted {len(ids)} assertion(s)'))
        else:
            out.append((False, label, f'FAILED ids differ: extra {sorted(set(ids) - set(p["ids"]))}, missing {sorted(set(p["ids"]) - set(ids))}'))
    else:
        missing = sorted(set(p.get('subset') or []) - set(ids))
        out.append((not missing, label, f'FAILED; predicted ids present' if not missing else f'FAILED, but predicted ids missing: {missing}'))
        out.append((True, label, f'MEASURE all failing ids ({len(ids)}): {ids[:80]}'))
    for i, want in (p.get('lines') or {}).items():
        hit = want in must
        out.append((True, label, f"MEASURE line {'as predicted' if hit else 'DIFFERS'}: {want[:300]}"))
    out.append((True, label, 'MEASURE report_only: ' + m.group(3)[:600]))
    return out


PRED_CACHE = {}
S1_PRED_CACHE = {}
MODEL_CACHE = {}
TERM4 = ('A red here can mean an inexact rollback file as well as a wrong pin. Each red is traced to one or the other '
         "(the chain file's own post-check, the object's md5 against the migration that wrote it, gen.py re-derivation) "
         'before any kit file changes.')
KIND_WORDS = {'function', 'relation', 'table', 'constraint', 'column', 'index', 'cron', 'job', 'policy', 'trigger', 'exec', 'fn',
              'md5', 'exists', 'grants', 'comment', 'ledger', 'public', 'anon', 'authenticated', 'service_role', 'callable',
              'other', 'roles', 'kind', 'owner', 'columns', 'definition', 'result', 'predicate', 'data'}


def trace_red(model, line, ident, got):
    """the four fields of a red: the object, the chain file that last named it (and that step's own result in this
    call), the migration that last wrote it at or before the line"""
    toks = [x for x in re.findall(r'[a-z_][a-z0-9_-]*', ident.lower()) if x not in KIND_WORDS and not x.startswith('fn_')]
    obj = toks[0] if toks else ident
    mig = [r for r in model['rows'] if r['line'] <= line and re.search(r'(?:^|[ .,])' + re.escape(obj) + r'(?:,|$)', r['creates'])]
    named = [c for c in model['chain'] if re.search(r'\b' + re.escape(obj) + r'\b', c['text'])]
    ch = max(named, key=lambda c: c['step']) if named else None
    chres = (got.get('ch%02d' % ch['step']) or {}).get('r') if ch else None
    return (f"red {ident} | object {obj} | chain file {ch['path'] if ch else '(none names it)'}"
            f"{' (step ' + str(ch['step']) + ': ' + str(chres) + ')' if ch else ''} | migration "
            f"{mig[-1]['file'] + ' (line ' + str(mig[-1]['line']) + ')' if mig else '(pre-lane, or created inside a DO block: not in the creates model)'}")


def trace_lines(sid, label, v, got):
    model = MODEL_CACHE.get('model')
    m = re.match(r'^p(\d\d)$', sid)
    if not model or not m or v.get('r') != 'error':
        return []
    msg = str(v.get('msg') or '')
    must = msg.split(' || REPORT ONLY: ')[0]
    ids = [x.strip() for x in re.findall(r'(?:FAILED: |\| )([^|]+?): want ', must)]
    return [(False, sid, trace_red(model, int(m.group(1)), i, got)) for i in ids] + ([(False, sid, TERM4)] if ids else [])


# ================================================================================================ static rules
def call_shape():
    import importlib.util as ilu
    spec = ilu.spec_from_file_location('call_shape_4272', os.path.join(REPO, 'supabase/tests/backlog-4263-sync2-t/call_shape.py'))
    m = ilu.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


CS = None


def cs():
    global CS
    if CS is None:
        CS = call_shape()
    return CS


NONTX = re.compile(r'(?i)\b(CONCURRENTLY|VACUUM|ALTER\s+SYSTEM|CREATE\s+DATABASE|DROP\s+DATABASE|ADD\s+VALUE|CREATE\s+TABLESPACE|DROP\s+TABLESPACE)\b')
FORBIDDEN = re.compile(r'(?i)(\bdblink\b|\bCOPY\b[^;]*\bPROGRAM\b|pg_terminate_backend|pg_cancel_backend|\blo_import\b|pg_read_file|pg_read_binary_file|'
                       r'(SET\s+(LOCAL\s+|SESSION\s+)?|set_config\(\s*\')(transaction_timeout|idle_session_timeout|idle_in_transaction_session_timeout)\b)')
TEMPLATE_LEFT = re.compile(r'@@|\{(?:put|lit|q|ms|sid|line|HALTED|exec_text|fn_md5_sql|model|call|s\[|r\[|c\[|m\[|body|halt|stage_sql|read|full|chr)\b')
DQ_EMBED = re.compile(r'\$(r4272[xr]_[A-Za-z0-9_]+)\$')


def strip_comments(t):
    """the code of t with -- and /* */ comments removed (strings and dollar texts kept)"""
    out, i, n = [], 0, len(t)
    while i < n:
        if t.startswith('--', i):
            j = t.find('\n', i)
            i = n if j < 0 else j
            continue
        if t.startswith('/*', i):
            j = t.find('*/', i + 2)
            i = n if j < 0 else j + 2
            continue
        if t[i] == "'":
            j = i + 1
            while True:
                j = t.find("'", j)
                if j < 0 or t[j + 1:j + 2] != "'":
                    break
                j += 2
            j = n - 1 if j < 0 else j
            out.append(t[i:j + 1])
            i = j + 1
            continue
        out.append(t[i])
        i += 1
    return ''.join(out)


def embedded(text):
    """[(tag, inner text)] for every dollar-quoted text this generator embeds (r4272x_ / r4272r_ tags)"""
    out, i = [], 0
    while True:
        m = DQ_EMBED.search(text, i)
        if not m:
            return out
        tag = m.group(0)
        j = text.find(tag, m.end())
        if j < 0:
            out.append((m.group(1), ''))
            return out
        out.append((m.group(1), text[m.end():j]))
        i = j + len(tag)


def fragment_problems(name, t):
    p = []
    p += [f'{name}: {x}' for x in cs().fragment(t)]
    code = strip_comments(t)
    for m in NONTX.finditer(code):
        p.append(f'{name}: non-transactional statement word {m.group(0)!r}')
    for m in FORBIDDEN.finditer(code):
        p.append(f'{name}: forbidden {m.group(0)!r}')
    if re.search(r'(?m)^\\', t):
        p.append(f'{name}: a line starts with a backslash (psql meta-command)')
    return p


# the seal rule's own patterns (typed here, not taken from seal_block(), so a changed generator cannot move both sides)
SEAL_MUST = [r"^DO \$r4272_seal\$\s",
             r"\bCREATE TEMP TABLE r4272_seal_t \(n int NOT NULL\);",
             r"\bCREATE FUNCTION pg_temp\.r4272_seal_fn\(\) RETURNS trigger LANGUAGE plpgsql AS \$r4272_sealfn\$\s*BEGIN\s+RAISE EXCEPTION 'R4272_SEAL: this call never commits';\s+END\s+\$r4272_sealfn\$;",
             r"\bCREATE CONSTRAINT TRIGGER r4272_seal AFTER INSERT ON pg_temp\.r4272_seal_t DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION pg_temp\.r4272_seal_fn\(\);",
             r"\bALTER TABLE pg_temp\.r4272_seal_t ENABLE ALWAYS TRIGGER r4272_seal;",
             r"\bINSERT INTO pg_temp\.r4272_seal_t \(n\) VALUES \(1\);\s*EXCEPTION WHEN query_canceled OR OTHERS THEN\s*RAISE EXCEPTION 'R4272_REFUSED seal: %', SQLERRM;\s*END;\s*END\s*\$r4272_seal\$$"]
SET_CONSTRAINTS = re.compile(r'(?i)\bSET\s+CONSTRAINTS?\b')
DEFERRABLE_RE = re.compile(r'(?i)\bDEFERRABLE\b')
DISCARD_STMT = re.compile(r'(?i)\bDISCARD\s+(ALL|TEMP|TEMPORARY|PLANS|SEQUENCES)\b')
SEAL_NAME = re.compile(r'r4272_seal')


def seal_problems(name, text):
    """the seal is the first statement, exactly once, armed by one insert after its deferred constraint trigger; nothing
    else in the text names it (init's read excepted), fires it early (SET CONSTRAINTS) or drops temp objects (DISCARD)"""
    p = []
    st = cs().statements(text)
    if not st:
        return [f'{name}: no statements']
    s0 = st[0]
    if not s0.startswith('DO $r4272_seal$'):
        p.append(f"{name}: the first statement is not the seal: {' '.join(s0.split())[:60]}")
    else:
        for pat in SEAL_MUST:
            if not re.search(pat, s0):
                p.append(f'{name}: seal: missing {pat[:70]}')
        if s0.count('INSERT INTO') != 1:
            p.append(f"{name}: seal: {s0.count('INSERT INTO')} inserts (want 1)")
        if s0.count('EXCEPTION WHEN') != 1:
            p.append(f"{name}: seal: {s0.count('EXCEPTION WHEN')} handlers (want the one refusing handler)")
        if RESULT_TAG.strip() in s0:
            p.append(f'{name}: seal: the seal text holds the result marker')
        if not (s0.index('CREATE CONSTRAINT TRIGGER') < s0.index('INSERT INTO') if 'CREATE CONSTRAINT TRIGGER' in s0 and 'INSERT INTO' in s0 else False):
            p.append(f'{name}: seal: the insert does not follow the constraint trigger')
    init = next((s for s in st if s.startswith('DO $r4272_init$')), None)
    if init is None:
        p.append(f'{name}: no init step (the seal read-back)')
    else:
        a = init.find("FROM pg_catalog.pg_trigger t WHERE t.tgrelid = pg_catalog.to_regclass('pg_temp.r4272_seal_t')")
        b = init.find('IF seal IS DISTINCT FROM ')
        c = init.find("RAISE EXCEPTION 'seal not armed: %'")
        d = init.find('CREATE TEMP TABLE r4272_out')
        if not (0 <= a < b < c < d):
            p.append(f'{name}: init does not read the seal back from pg_trigger and refuse before the capture table')
        if "'seal', 'armed'" not in init:
            p.append(f"{name}: init does not record seal: armed")
    seals = [i for i, s in enumerate(st) if s.startswith('DO $r4272_seal$')]
    if len(seals) != 1:
        p.append(f'{name}: {len(seals)} seal statements (want exactly 1)')
    for i, s in enumerate(st[1:], 1):
        if SEAL_NAME.search(s) and not s.startswith('DO $r4272_init$'):
            p.append(f"{name}: statement {i} names the seal: {' '.join(s.split())[:60]}")
    code = strip_comments(text)
    for m in SET_CONSTRAINTS.finditer(code):
        p.append(f'{name}: {m.group(0)!r} in a call')
    if blocks_before_bf0(st) is False:
        p.append(f'{name}: the seal is not armed before base fix 0')
    for m in DISCARD_STMT.finditer(code):
        p.append(f'{name}: {m.group(0)!r} in a call')
    return p


def blocks_before_bf0(st):
    """True when the seal statement comes before the bf0 step; None when the text has no bf0"""
    seal = next((i for i, s in enumerate(st) if s.startswith('DO $r4272_seal$')), None)
    bf0 = next((i for i, s in enumerate(st) if s.startswith('DO $r4272_bf0$')), None)
    if bf0 is None:
        return None
    return seal is not None and seal < bf0


def probe_problems(text, call_seal):
    """seal-probe.sql: exactly guard, the three limits, the seal byte-identical to the calls'; no result RAISE, nothing
    else (so no write outside temp objects)"""
    p = [f'{PROBE_FILE}: {x}' for x in cs().commits(text)]
    st = cs().statements(text)
    kinds = ['guard' if s.startswith('DO $r4272_guard$') else 'limit' if re.match(
        r"(?is)^SET\s+LOCAL\s+(lock_timeout|statement_timeout|client_connection_check_interval)\s*=\s*'[^']*'$", s)
        else 'seal' if s.startswith('DO $r4272_seal$') else 'other' for s in st]
    if kinds != ['guard', 'limit', 'limit', 'limit', 'seal']:
        p.append(f'{PROBE_FILE}: statements are {kinds} (want guard, three limits, the seal, nothing else)')
    if 'seal' in kinds and st[kinds.index('seal')] != call_seal:
        p.append(f'{PROBE_FILE}: its seal is not byte-identical to the calls\'')
    if RESULT_TAG.strip() in text or re.search(r"(?i)RAISE\s+EXCEPTION\s+'R4272_(RESULT|PROBE)", text):
        p.append(f'{PROBE_FILE}: holds a result RAISE')
    for m in SET_CONSTRAINTS.finditer(strip_comments(text)):
        p.append(f'{PROBE_FILE}: {m.group(0)!r}')
    if text.count(NAS_MARKER) != 1 or HOSTED_MARKER in text:
        p.append(f'{PROBE_FILE}: marker rule')
    return p


def seal_scan(sources):
    """[(set name, files, SET CONSTRAINTS hits, DEFERRABLE hits, r4272_seal hits, DISCARD hits)] over every embedded source"""
    out = []
    for setname, d in sources:
        hits = lambda rx: sorted(k for k, v in d.items() if rx.search(strip_comments(v)))
        out.append((setname, len(d), hits(SET_CONSTRAINTS), hits(re.compile(r'(?i)\bDEFERRABLE\b')), hits(SEAL_NAME), hits(DISCARD_STMT)))
    return out


def seal_sources(model, s):
    return [('the 30 chain files as embedded', {c['path']: c['emb'] for c in model['chain']}),
            ('the 39 apply-order migrations', {r['mig']: r['text'] for r in model['rows']}),
            ('the apply files (wrappers) embedded', {r['wrapper']: r['wtext'] for r in model['rows'] if r.get('wrapper')}),
            ('the base fixes', base_fix_texts(model, s)),
            ('the post-checks embedded', {r['pcpath']: rd(r['pcpath']) for r in model['rows'] if r.get('pcpath')} | {FINAL_TEN: rd(FINAL_TEN), FINAL_4268: rd(FINAL_4268), PC_4257: rd(PC_4257)})]


def seal_scan_problems(scan):
    p = []
    for setname, n, sc, df, sn, dc in scan:
        p += [f'seal scan: SET CONSTRAINTS in {setname}: {f}' for f in sc]
        p += [f'seal scan: a name of the seal in {setname}: {f}' for f in sn]
        p += [f'seal scan: DISCARD in {setname}: {f}' for f in dc]
    return p


def seal_scan_lines(scan):
    out = ["command: per file, comments stripped (strip_comments), re.search of SET CONSTRAINTS? | DEFERRABLE | r4272_seal | "
           "DISCARD (ALL|TEMP|TEMPORARY|PLANS|SEQUENCES); rules: SET CONSTRAINTS 0, r4272_seal 0, DISCARD 0; DEFERRABLE reported"]
    for setname, n, sc, df, sn, dc in scan:
        out.append(f'{setname}: {n} files; SET CONSTRAINTS {len(sc)} {sc}; DEFERRABLE {len(df)} {df}; r4272_seal {len(sn)} {sn}; DISCARD {len(dc)} {dc}')
    return out


def call_problems(name, text, steps=None, model=None):
    """static rules over one assembled call text"""
    p = [f'{name}: {x}' for x in cs().rolled_back(text)]
    p += seal_problems(name, text)
    st = cs().statements(text)
    for i, s in enumerate(st):
        head = ' '.join(s.split())[:60]
        if re.match(r'(?is)^SET\s+LOCAL\s+(lock_timeout|statement_timeout|client_connection_check_interval)\s*=\s*\'[^\']*\'$', s):
            continue
        if re.match(r'(?is)^SET\s+(TRANSACTION\s+READ\s+ONLY)$', s):
            p.append(f'{name}: SET TRANSACTION READ ONLY in a call')
            continue
        if re.match(r'(?is)^DO\s+\$r4272_', s):
            if i == len(st) - 1:
                if not cs().result_block(s):
                    p.append(f'{name}: the last statement is not the result RAISE')
                continue
            if 'EXCEPTION WHEN query_canceled OR OTHERS THEN' not in s:
                p.append(f'{name}: a DO block without a query_canceled / OTHERS handler: {head}')
            continue
        p.append(f'{name}: top-level statement of no allowed kind: {head}')
    if re.search(r'(?m)^\\', text):
        p.append(f'{name}: a top-level line starts with a backslash')
    if text.count(NAS_MARKER) != 1:
        p.append(f'{name}: the dry-run marker appears {text.count(NAS_MARKER)} times (want 1)')
    if HOSTED_MARKER in text:
        p.append(f'{name}: the hosted marker appears in full')
    for m in TEMPLATE_LEFT.finditer(text):
        p.append(f'{name}: unsubstituted template token at {text[max(0, m.start() - 30):m.end() + 30]!r}')
    tags = re.findall(r'\$(r4272[A-Za-z0-9_]*)\$', text)
    for tg in set(tags):
        if tags.count(tg) != 2:
            p.append(f'{name}: dollar tag ${tg}$ appears {tags.count(tg)} times (want 2)')
    temp = {}
    for tag, inner in embedded(text):
        p += fragment_problems(f'{name} {tag}', inner)
        for tn in re.findall(r'(?i)CREATE\s+TEMP(?:ORARY)?\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)', strip_comments(inner)):
            temp.setdefault(tn.lower(), []).append(tag)
    for tn, where in temp.items():
        outside = [w for w in where if not re.match(r'r4272[xr]_(d\d|od)', w)]
        if len(outside) > 1:
            p.append(f'{name}: temp table {tn} created by {len(outside)} embedded texts: {outside}')
    if model is not None and steps is not None:
        p += order_problems(name, text, steps, model)
    return p


def order_problems(name, text, steps, model):
    p = []
    sids = [s[0] for s in steps]
    blocks = re.findall(r'(?m)^DO \$r4272_([A-Za-z0-9_]+)\$$', text)
    need_chain = ['ch%02d' % c['step'] for c in model['chain']]
    if [b for b in blocks if b.startswith('ch')] != need_chain:
        p.append(f'{name}: the rollback chain is not the 30 steps in order')
    for c in model['chain']:
        if text.count(c['emb']) < 1:
            p.append(f"{name}: chain file {c['path']} is not embedded byte for byte")
    if 'base' not in blocks:
        p.append(f'{name}: no baseline read')
    else:
        first_apply = next((i for i, b in enumerate(blocks) if re.match(r'^(a|pa)\d\d$', b)), None)
        if first_apply is not None and blocks.index('base') > first_apply:
            p.append(f'{name}: the baseline read comes after an apply')
        if blocks.index('base') < blocks.index('bf3'):
            p.append(f'{name}: the baseline read comes before the base fixes')
    for i, b in enumerate(blocks):
        m = re.match(r'^a(\d\d)$', b)
        if m and not (i + 1 < len(blocks) and blocks[i + 1] in ('p' + m.group(1), 's' + m.group(1))):
            p.append(f'{name}: post-check {m.group(1)} does not follow apply {m.group(1)} at once')
    prefix, block = CALL_SHAPE[name]
    for line in (prefix or []) + block:
        if line in APPLIED_ON_PRODUCTION:
            continue
        r = model['by_line'][line]
        src = r['wtext'] if r['wrapper'] else r['text']
        if src not in text:
            p.append(f'{name}: line {line} not embedded byte for byte')
        if r['wrapper'] and r['text'] not in r['wtext']:
            p.append(f'{name}: line {line} apply file does not hold the migration bytes')
    return p


def derived_problems(model):
    """values the calls predict that can be derived from the repository before any send"""
    p = []
    chain = {c['step']: c for c in model['chain']}
    _, b, _ = body_of(chain[25]['text'], 'CREATE OR REPLACE FUNCTION public._sender_rule_set_invalid(', 'AS $fn$', '$fn$;')
    if md5(b) != SENDER_REPO_MD5:
        p.append(f'derived: rollback-4212 restores sender body {md5(b)}, not {SENDER_REPO_MD5} (base fix 2 before)')
    _, b, _ = body_of(chain[13]['text'], 'CREATE OR REPLACE FUNCTION public.snapshot_submission_checklists(', 'AS $$', '$$;')
    if md5(b) != SNAP_OLD_MD5:
        p.append(f'derived: rollback-20261119100000 restores snapshot body {md5(b)}, not F4 {SNAP_OLD_MD5}')
    _, lb, _ = learn_mutant(model)
    if lb != FINGERPRINTS[0][2]:
        p.append(f'derived: the D5 body {lb} is not F1')
    _, tb, _ = tombstone_mutant(model)
    for path in (model['by_line'][23]['pcpath'], FINAL_TEN):
        if f"'{tb}'" not in rd(path):
            p.append(f'derived: {path} does not pin cloud_tombstone at {tb} (D3/D4)')
    _, nb = od_mutants(model)
    if f"'{nb}'" not in rd(model['by_line'][SNAP_MIG_LINE]['pcpath']):
        p.append(f'derived: the release snapshot body {nb} is not pinned by its post-check')
    if not re.search(r"DELETE FROM vault\.secrets WHERE name IN \([^)]*'" + ERASE_URL_SECRET + "'", chain[11]['text']):
        p.append(f'derived: chain step 11 does not remove {ERASE_URL_SECRET} (D1 and the vault step need it absent)')
    if re.search(r'(?i)\bmcp_|cloud_autosave_settings|member_addons', strip_comments(model['by_line'][9]['text'])):
        p.append('derived: line 9 names a line-8 or line-10 object (D6 applies it alone)')
    return p


TRIGGER_RE = r'(?is)CREATE\s+(?:OR\s+REPLACE\s+)?(?:CONSTRAINT\s+)?TRIGGER\s+(\w+)\s+(.{0,200}?)\bON\s+public\.'


def bf0_trigger_lines():
    """triggers (created at top level of a migration) on the four base-fix-0 tables and the tables their cascades reach"""
    reach = [t for t, _, _ in BF0_TABLES] + ['mcp_authorization_codes', 'mcp_tokens']
    out = []
    for f in sorted(os.listdir(os.path.join(REPO, 'supabase/migrations'))):
        if not f.endswith('.sql'):
            continue
        s = rd('supabase/migrations/' + f)
        for t in reach:
            for m in re.finditer(TRIGGER_RE + t + r'\b', s):
                out.append((f[:14], t, m.group(1), ' '.join(m.group(2).split())))
    return out


def model_problems(model, s):
    """the generator's own rules over its inputs"""
    p = derived_problems(model)
    p += seal_scan_problems(seal_scan(seal_sources(model, s)))
    for v, t, name, when in bf0_trigger_lines():
        if re.search(r'(?i)\bDELETE\b', when):
            p.append(f'RC4: trigger {name} on {t} ({v}) fires on DELETE: base fix 0 would run it')
    try:
        check_sender(s)
    except Rule as e:
        p.append(str(e))
    # RC9: the stripped files differ from the original only in the listed lines
    for c in model['chain']:
        if c['path'] in STRIP:
            ls, es = c['text'].split('\n'), c['emb'].split('\n')
            want = [l for i, l in enumerate(ls, 1) if i not in STRIP[c['path']]]
            if es != want or len(ls) - len(es) != len(STRIP[c['path']]):
                p.append(f"strip: {c['path']} embedded text is not the original minus lines {sorted(STRIP[c['path']])}")
            for n, w in STRIP[c['path']].items():
                if ls[n - 1] != w or w not in ('BEGIN;', 'COMMIT;'):
                    p.append(f"strip: {c['path']}:{n} is {ls[n - 1]!r}")
        elif c['emb'] != c['text']:
            p.append(f"strip: {c['path']} changed though it is not listed")
    # every fragment: the 39 migrations, the 30 chain files (as embedded), the apply files, base fixes and controls
    for r in model['rows']:
        p += fragment_problems(r['mig'], r['text'])
        if r.get('wrapper'):
            p += fragment_problems(r['wrapper'], r['wtext'])
    for c in model['chain']:
        p += fragment_problems(c['path'] + ' (as embedded)', c['emb'])
    # RC8: the tables rollback-4265 touches are each dropped by a later chain step
    rb = next(c for c in model['chain'] if c['path'].endswith('rollback-20261123160000.sql'))
    for t in sorted(set(re.findall(r'public\.(\w+)', rb['text']))):
        if t.endswith('_seq'):
            continue
        line = next((r['line'] for r in model['rows'] if re.search(r'(?:^|, )table public\.' + t + r'(?:,|$)', r['creates'])), None)
        if line is None:
            p.append(f'RC8: {t} (named by rollback-4265) is not created by any apply-order line')
            continue
        later = [c for c in model['chain'] if line in c['lines']]
        if not later or later[0]['step'] <= rb['step'] or not re.search(r'(?i)DROP TABLE[^;]*\bpublic\.' + t + r'\b', later[0]['text']):
            p.append(f'RC8: {t} is not dropped by a later chain step')
    # RC4: the four lane tables; FKs pointing at them come only from tables the 39 create
    lane_tables = {m for r in model['rows'] for m in re.findall(r'table public\.(\w+)', r['creates'])}
    for t, stmt, _ in BF0_TABLES:
        if t not in lane_tables:
            p.append(f'RC4: {t} is not a lane table')
        if not re.match(r'^DELETE FROM public\.' + t + r'\b', stmt):
            p.append(f'RC4: base fix 0 statement on another table: {stmt}')
    for f in sorted(os.listdir(os.path.join(REPO, 'supabase/migrations'))):
        if not f.endswith('.sql'):
            continue
        txt = rd('supabase/migrations/' + f)
        for t, _, _ in BF0_TABLES:
            for m in re.finditer(r'(?i)REFERENCES\s+public\.' + t + r'\b', txt):
                tbl = re.findall(r'(?is)CREATE TABLE (?:IF NOT EXISTS )?public\.(\w+)[^;]*$', txt[:m.start()])
                owner = tbl[-1] if tbl else None
                if owner not in lane_tables:
                    p.append(f'RC4: {f}: a foreign key to {t} from {owner}, not a lane table')
    # the objects this generator's own statements name exist in the state they run in
    created = {}
    for r in model['rows']:
        for m in re.findall(r'(table|function) public\.(\w+)', r['creates']):
            created.setdefault(m[1], r['line'])
    for t, _, _ in BF0_TABLES:
        if created.get(t, 99) > NAS_LEDGER_LINE:
            p.append(f'objects: base fix 0 names {t}, which the dry-run database does not hold')
    if created.get('cloud_tombstone', 99) > 23:
        p.append('objects: D3 names cloud_tombstone before it exists')
    for t in ('submission_checklists', 'submission_checklist_items', 'submission_checklist_links', 'submission_checklist_link_members',
              'submission_messages', 'submission_attachments', 'transaction_submissions', 'feature_definitions', 'organization_plans',
              'scim_tokens', 'sender_rule_sets', 'plans', 'organizations', 'organization_members', 'users'):
        if t in created:
            p.append(f'objects: {t} is created by a pending line, not pre-lane')
        elif not any(re.search(r'(?i)(?:CREATE|ALTER) TABLE (?:IF NOT EXISTS )?(?:public\.)?' + t + r'\b', rd('supabase/migrations/' + f))
                     for f in os.listdir(os.path.join(REPO, 'supabase/migrations')) if f.endswith('.sql') and f[:14] < '20261112170000'):
            p.append(f'objects: {t} is not named by any earlier migration (CREATE or ALTER TABLE)')
    # refusal texts are found verbatim in their source
    for sid, src in refusal_sources(model).items():
        want = {'d1': 'BACKLOG-4263 E3: set vault secret cloud_blob_erase_url for this environment first',
                'd2': 'MIGRATION 20261203110000: 20261203100000 is not applied'}[sid]
        if f"'{want}'" not in src:
            p.append(f'refusal {sid}: predicted text not found verbatim in its source')
    return p


def do_body_problems(name, text):
    """a COMMIT or ROLLBACK statement inside this generator's own DO bodies (outside the embedded texts)"""
    p = []
    for s in cs().statements(text):
        m = re.match(r'(?is)^DO\s+(\$[A-Za-z_0-9]*\$)(.*)\1\s*$', s)
        if not m:
            continue
        body = m.group(2)
        for tag, inner in embedded(body):
            body = body.replace(f'${tag}${inner}${tag}$', "''", 1)
        code = cs()._code_words(body)
        words = [w.upper() for w in code]
        for i, w in enumerate(words):
            if w in ('COMMIT', 'ROLLBACK') and (i == 0 or words[i - 1] in (';', 'THEN', 'ELSE', 'LOOP', 'BEGIN')):
                p.append(f'{name}: {w} inside a DO body ({" ".join(s.split())[:50]})')
    return p


def base_fix_texts(model, s):
    return {'BF0': ';\n'.join(st for _, st, _ in BF0_TABLES) + ';\n',
            'BF1': f"DELETE FROM supabase_migrations.schema_migrations WHERE version IN ({', '.join(lit(v) for v in LEDGER_LEFT)});\n",
            'BF2': bf2_sql(s, s['body']) + '\n',
            'BF3': bf3_block(),
            'vault step': vault_block()}


P1 = re.compile(r'BEGIN;|COMMIT;|ROLLBACK;|START TRANSACTION;')
P2 = re.compile(r'ADD VALUE|CONCURRENTLY|VACUUM')


def scan_report(model, s):
    """term 3: the plain scan of the 39 files applied to every set, and the top-level scan beside it"""
    sets = [('the 39 apply-order files', {r['mig']: r['text'] for r in model['rows']}),
            ('the 30 chain files as in the repository', {c['path']: c['text'] for c in model['chain']}),
            ('the 30 chain files as embedded', {c['path']: c['emb'] for c in model['chain']}),
            ('the apply files embedded', {r['wrapper']: r['wtext'] for r in model['rows'] if r.get('wrapper')}),
            ('the base fixes', base_fix_texts(model, s)),
            ('the post-checks embedded', {r['pcpath']: rd(r['pcpath']) for r in model['rows'] if r.get('pcpath')} | {FINAL_TEN: rd(FINAL_TEN), FINAL_4268: rd(FINAL_4268)})]
    out = ["command: P1='BEGIN;|COMMIT;|ROLLBACK;|START TRANSACTION;' P2='ADD VALUE|CONCURRENTLY|VACUUM'; <files> | xargs command grep -lE \"$P1\" / \"$P2\"; "
           "top level: call_shape.txn_control (comments, strings and dollar texts skipped; BEGIN, COMMIT, END, ROLLBACK, ABORT, "
           "START TRANSACTION, SAVEPOINT, RELEASE, PREPARE TRANSACTION)"]
    for name, d in sets:
        p1 = sorted(k for k, v in d.items() if P1.search(v))
        p2 = sorted(k for k, v in d.items() if P2.search(v))
        tl = sorted(k for k, v in d.items() if cs().txn_control(v))
        out.append(f'{name}: {len(d)} files; P1 hits {len(p1)} {p1}; P2 hits {len(p2)} {p2}; top-level transaction control {len(tl)} {tl}')
    return out


# ================================================================================================ outputs
RATE_BYTES_PER_S = 627649 / 2.079     # stage-4257-nas.sql on the dry-run database (window mf-250, call m02)


def build(model=None, kit=None):
    model = model or load()
    s = sender_transform()
    check_sender(s)
    kit = kit or kit_model()
    files, steps_of, preds = {}, {}, {}
    for c in CALLS:
        text, steps = build_call(model, c, s)
        files[CALL_FILE[c]] = text
        steps_of[c] = steps
        preds[c] = call_predictions(model, c, steps, s)
    files[PROBE_FILE] = probe_text()
    s1 = s1_files(model)
    for k, (t, _) in s1.items():
        files[f's1/{k}.sql'] = t
    s1p = s1_predictions(model, kit)
    files['PREDICTIONS.txt'] = predictions_text(model, preds, s1p, files)
    files['MANIFEST.txt'] = manifest_text(model, s, files, s1)
    files['README.md'] = readme_text(model, files, s1)
    return files, {'model': model, 's': s, 'steps': steps_of, 'preds': preds, 's1p': s1p, 's1': s1}


def rule_text(rule):
    parts = []
    for k, v in rule.items():
        if k == 'measure' and not v:
            continue
        parts.append(f'{k}={json.dumps(v)}')
    return '; '.join(parts)


def predicted_answer_bytes(preds):
    return {c: 200 * len(p) + 8000 for c, p in preds.items()}


def predictions_text(model, preds, s1p, files):
    L = [f'# PREDICTIONS.txt (generated by {REL}/gen.py; do not hand-edit). Written before any send.',
         '# Calls: `gen.py read <call> <answer>`. OK only when every line holds. An answer that is not an error (HTTP 200) =',
         '# the transaction COMMITTED: STOP. HTTP 599, a lost or killed answer: STOP, read r0 + P14 + P15, never re-send.',
         '# Rules per step (the reader applies them): r = the step result; exact = values that must match; control =',
         '# md5 before / applied / after of the mutated object (proven applied, then undone); base_red / read_red = the exact',
         '# red lines of the baseline read or the pre-read; pc_red = the exact post-check error (its REPORT ONLY part is the',
         '# green run\'s report_only, or "none"); refusal = the exact refusal text, ledger unchanged; stage = green |',
         '# unproven; MEASURE = printed, not judged. A post-check is green when it returns postcheck = ok (report_only is',
         "# MEASURE, predicted '').",
         '# A red can mean an inexact rollback file as well as a wrong pin. Each red is traced to one or the other -- the chain',
         "# file's own post-check, the object's md5 against the migration that wrote it, gen.py re-derivation -- before any kit",
         '# file changes. A green at stage k is the evidence this rehearsal exists for.', '']
    sizes = predicted_answer_bytes(preds)
    for c in CALLS:
        L.append(f'== {c} ({CALL_FILE[c]}, md5 {md5(files[CALL_FILE[c]])}, {len(files[CALL_FILE[c]].encode())} bytes; predicted answer about {sizes[c]} bytes)')
        L.append(f'   checks: {CALL_WHAT[c]}')
        for sid, (label, rule) in preds[c].items():
            L.append(f'   {sid:<12} {label} :: {rule_text(rule)}')
        L.append('')
    L.append(f'== seal-probe ({PROBE_FILE}, md5 {md5(files[PROBE_FILE])}, {len(files[PROBE_FILE].encode())} bytes)')
    L.append(f'   answer       an error (HTTP 400) whose text carries {SEAL_TEXT!r} (its commit refused by the seal); '
             'HTTP 200 = STOP, the seal does not work; any other error = NOT OK')
    L.append('')
    L.append('== s1 (the read-only first pass: not the rehearsal). HTTP 200 with one row is its green; a post-check FAILED error')
    L.append('   is a red. ids = the exact set of MUST HOLD assertions predicted to fail (from the kit model at line 43, plus the')
    L.append('   inactive lane cron jobs); subset = ids that must appear when the model cannot give the whole set; lines = predicted')
    L.append('   texts (MEASURE).')
    for k in sorted(s1p):
        p = s1p[k]
        L.append(f"   {k:<34} {p['kind']}" + (f" ids={json.dumps(p['ids'])}" if p.get('ids') is not None else '')
                 + (f" subset={json.dumps(p['subset'])}" if p.get('subset') else '') + f"  ({p.get('note', '')})")
        for i, t in sorted((p.get('lines') or {}).items()):
            L.append(f'      line: {t}')
    return '\n'.join(L) + '\n'


def manifest_text(model, s, files, s1):
    L = [f'# MANIFEST.txt (generated by {REL}/gen.py; do not hand-edit)',
         f'# migration md5s are taken from the rows of {AO}, each checked against the file; held-files kit wired: {HELD_KIT_WIRED}',
         '# EMBEDDED INPUTS: path | original md5 | embedded md5 | bytes | used in | note', '']
    L.append('## rollback chain (30 files, newest first)')
    for c in model['chain']:
        note = ''
        if c['removed']:
            note = 'STRIPPED lines ' + ', '.join(f'{n} {t!r}' for n, t in c['removed'])
        if c['step'] == 30:
            v = variant_4238(c['emb'])
            note = f'variant when the role drop is refused: lines 47-56 removed (md5 {md5(v)})'
        L.append(f"chain {c['step']:>2} | lines {','.join(str(x) for x in c['lines'])} | {c['path']} | {md5(c['text'])} | {md5(c['emb'])} | {len(c['text'].encode())} | {note}")
    L.append('')
    L.append('## applies (apply-order lines 8-46 without 11-14)')
    for n in model['pending']:
        r = model['by_line'][n]
        src = r['wrapper'] or r['mig']
        how = 'apply file' if r['wrapper'] else 'migration text + ledger row (version, name, ARRAY[]::text[])'
        L.append(f"line {n} | {r['version']} | {src} | {md5(r['wtext'] if r['wrapper'] else r['text'])} | migration md5 {r['md5']} | {how}")
    L.append('')
    L.append('## post-checks')
    for n in model['pending']:
        r = model['by_line'][n]
        L.append(f"line {n} | {r['pcpath'] or '(slot: the held-files kit)'} | {md5(rd(r['pcpath'])) if r['pcpath'] else '-'}")
    for p in (FINAL_TEN, FINAL_4268):
        L.append(f'final | {p} | {md5(rd(p))}')
    L.append('')
    L.append('## base fixes and controls (sources)')
    L.append(f"BF2 source | {SENDER_MIG} | body md5 {SENDER_REPO_MD5} | full-line comments removed: {s['removed']} | result md5 {s['md5']} | bytes {len(s['repo_body'])} -> {len(s['body'])}")
    for name, sched, src, cmd in CRON6:
        L.append(f"BF3 cron | {name} | {sched} | " + (f'command from {src}' if src else f'NAME AND SCHEDULE ONLY: command stand-in {STANDIN_COMMAND!r}'))
    stmt, b, a = tombstone_mutant(model)
    L.append(f'D3/D4 mutant | {TOMBSTONE} from line 23 | body md5 {b} -> {a}')
    stmt, b, a = learn_mutant(model)
    L.append(f'D5 mutant | public._learn_pilot_report_invalid(jsonb) from 20261112130000 | body md5 {b} -> {a}')
    muts, nb = od_mutants(model)
    L.append(f'old-desktop | release body md5 {nb} | ' + ' | '.join(f"{m['id']} md5 {m['md5']}" for m in muts))
    for c in OD_FIXTURE_CITES:
        L.append(f'old-desktop fixture | {c}')
    L.append('')
    L.append('## term 3: transaction control and non-transactional statements')
    L += scan_report(model, s)
    L.append('')
    L.append('## triggers on the base-fix-0 tables and the tables their cascades reach (none may fire on DELETE)')
    L += [f'{v} | {t} | {n} | {w}' for v, t, n, w in bf0_trigger_lines()] or ['(none)']
    L.append('')
    L.append('## outputs')
    for k in sorted(files):
        if k in ('MANIFEST.txt',):
            continue
        L.append(f'{k} | {md5(files[k])} | {len(files[k].encode())} bytes' +
                 (f' | projected wall {len(files[k].encode()) / RATE_BYTES_PER_S:.0f} s at the stage-4257 rate (UNTRACED; upper bound x5)' if k.endswith('.sql') and not k.startswith('s1/') else ''))
    for k, (_, src) in sorted(s1.items()):
        if src:
            L.append(f's1 source | s1/{k}.sql | {src} | {md5(rd(src))}')
    return '\n'.join(L) + '\n'


def readme_text(model, files, s1):
    rows = '\n'.join(f'| `{CALL_FILE[c]}` | rolled_back | {CALL_WHAT[c]} |' for c in CALLS)
    rows += f'\n| `{PROBE_FILE}` | commits | the commit seal on the server: guard, limits and the seal exactly as every call arms it, no final RAISE; its commit must be refused by the seal |'
    return f"""# backlog-4272-rehearsal

Generated by `gen.py` (do not hand-edit). Staged, rolled-back rehearsal calls of the 35 pending server migrations
(`{AO}` lines 8-46 without lines 11-14) for the dry-run (NAS) database, and a read-only first pass.

## Call classes

| File | Class | What it checks |
|---|---|---|
{rows}

`s1/*.sql` (read-only first pass): each a `SET TRANSACTION READ ONLY` call: the guard, then one post-check exactly as it
is in the kit. Not the rehearsal: it proves the pins that no later applied line changes.

## Each call, in order

0. The commit seal, the first statement: one block that creates a temporary table, a temporary trigger function that
   raises `{SEAL_TEXT}`, a `DEFERRABLE INITIALLY DEFERRED` constraint trigger on that table (enabled `ALWAYS`), and
   inserts one row. The deferred check runs at any commit and fails it, so the transaction can only end in an error;
   the call's own final RAISE ends it first. The seal makes the outcome independent of whether the whole call text
   arrives: any part of a call that runs is rolled back. A failure to arm refuses the call (`{REFUSED_TAG.strip()} seal`);
   `init` reads the seal back from `pg_trigger` (`seal: armed`) and refuses otherwise. An answer carrying `R4272_SEAL`
   is its own outcome: a commit was attempted and refused, nothing committed; stop, never re-send, read the state.
   `seal-probe.sql` (`gen.py read-probe <answer>`) measures the seal on the server once, before the first call:
   predicted an error answer carrying `{SEAL_TEXT}`; a success answer means the seal does not work (stop).
1. Statement-level limits only: `lock_timeout` 3s, `statement_timeout` 120s (per top-level statement, so per step),
   `client_connection_check_interval` 2s. No `transaction_timeout` (it ends the session, and such a call returns
   nothing).
2. Guard: refuses (`{REFUSED_TAG.strip()}`) unless the dry-run database marker is present, the hosted marker absent, no
   tracker rows, user and database `postgres`.
3. Capture table `r4272_out` (temporary, dropped at the end of the transaction); `init` records the limits, the start
   state and the seal read.
4. Base fix 0: counts, then deletes rows in four lane tables only (`mcp_message_reads`, `cloud_message_files`,
   `mcp_connections` with `notice_version >= 2`, `cloud_blob_erase_runs`); rule sets carrying the 4212 key are
   counted, never deleted.
5. The 30-file rollback chain, newest first, each file embedded byte for byte (two test-lane files without their own
   `BEGIN;`/`COMMIT;` lines: MANIFEST.txt lists both md5s and the removed lines). If `rollback-4238.sql` is refused at
   its role drop, its variant without lines 47-56 runs and the report names it.
6. Base fixes 1-3: the three ledger rows three rollback files leave; `_sender_rule_set_invalid` with the production text
   (the 4175 body minus its five full-line comments, md5 `{SENDER_PROD_MD5}`); the six production cron jobs (names and
   schedules; commands from the repository where a migration creates the job, else a stand-in, MANIFEST.txt).
7. Baseline read: F1-F7 (function body md5s), F8 (the `scim_tokens` policy), R1 (no `cloud_*`, `mcp_*`, `ai_app_*`
   relation in `public`), R2 (the three feature keys absent), R3 (none of the 35 in the ledger); the scheduled jobs
   must be exactly production's six, all active, nothing else (`named.cron`); every remaining difference is printed
   as a named value. A call counts only when F1-F8 and R1-R3 read the same as production.
8. The block: apply k (its apply file, or the migration text plus its ledger row), then post-check k as the next step,
   nothing between them.
9. Controls, each in a sub-transaction that is rolled back by raising, the mutated object's md5 printed before, applied
   and after: D0, D6 (C0); D5 (C1); D3, D4 (C2); the old-desktop stage with M1-M3 and D1 (C3); D2 (C4).
10. `RAISE '{RESULT_TAG.strip()} <json>'`: every step, in order, with its own result.

A failed step in the chain, a base fix or an apply stops the call's later steps: each is reported `unproven`, never
skipped silently. A failed post-check does not stop the block. Every stage of a block call is reported green, red or
unproven; an unproven stage is proven by a later call before the rehearsal counts as done.

## What the baseline read cannot see (named differences)

- the role `mcp_reader`, when the server refuses its drop (then `rollback-4238.sql` runs without lines 47-56);
- a ledger-only production row with no repository file (its functions equal the repository text; no call names them);
- production text of earlier files that differs from the repository outside the eight fingerprints;
- state that only the dry-run database holds: an extra role and its grants, other lanes' committed rows, invented plans
  and admin roles, objects outside the release that differ;
- default privileges of `postgres` in `public` (printed, not compared);
- vault secret names and count (printed; `cloud_blob_erase_url` must be absent).

## Result format and the limit

`python3 gen.py read <call> <answer>` prints `OK <label>: ...` / `NOT OK <label>: ...` per prediction and exits 0 only
when every line is OK. `python3 gen.py read-s1 <label> <answer>` does the same for a first-pass answer.

A red here can mean an inexact rollback file as well as a wrong pin. Each red is traced to one or the other -- the
chain file's own post-check, the object's md5 against the migration that wrote it, `gen.py` re-derivation -- before any
kit file changes. A green at stage k is the evidence this rehearsal exists for.

## Order and stop rules

Order: `seal-probe.sql`, S1 (read-only), C0, C2, C3, C4 (or C4a then C4b), C1 after the held-files kit names its post-checks in
`apply-order.txt` (then regenerate: C1 wires them itself).

- Sender limit 150 s per call; the calls set no transaction-level timeout of their own.
- Any answer that is not an error (HTTP 200) on C0-C4: the transaction committed. STOP, read the state, never re-send.
- Transport failure (HTTP 599), a hang or a kill: STOP, read the state, never re-send.
- Any line the reader prints NOT OK: STOP and classify it (rollback file or pin) before anything changes.
- Split C4 when C2's measured rate projects C4 above 100 s: projected = C4 bytes / (C2 bytes / C2 wall).
- Database growth: stop when measured growth times the remaining sends would pass the agreed figure.

## Files

| File | md5 |
|---|---|
""" + '\n'.join(f'| `{k}` | `{md5(v)}` |' for k, v in sorted(files.items()) if k not in ('README.md', 'MANIFEST.txt')) + '\n'


def write(files):
    for k, v in files.items():
        p = os.path.join(HERE, k)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w', encoding='utf-8') as f:
            f.write(v)


def all_problems(files, ctx):
    p = model_problems(ctx['model'], ctx['s'])
    for c in CALLS:
        t = files[CALL_FILE[c]]
        p += call_problems(c, t, ctx['steps'][c], ctx['model'])
        p += do_body_problems(c, t)
    c0_first = cs().statements(files[CALL_FILE['c0']])[0]
    for c in CALLS:
        if cs().statements(files[CALL_FILE[c]])[0] != c0_first:
            p.append(f'{c}: its seal differs from c0\'s')
    p += probe_problems(files[PROBE_FILE], c0_first)
    for k, t in files.items():
        if k.startswith('s1/'):
            p += [f'{k}: {x}' for x in cs().commits(t)]
            if t.count(NAS_MARKER) != 1 or HOSTED_MARKER in t:
                p.append(f'{k}: marker rule')
            if not t.startswith('-- ') or 'SET TRANSACTION READ ONLY;' not in t:
                p.append(f'{k}: not a read-only call')
            src = ctx['s1'][k[3:-4]][1]
            if src and not t.endswith(rd(src)):
                p.append(f'{k}: the post-check is not embedded as it is')
    sizes = predicted_answer_bytes(ctx['preds'])
    for c, n in sizes.items():
        if n > 1000000:
            p.append(f'{c}: predicted answer {n} bytes is above 1 MB')
    return p


def check():
    files, ctx = build()
    bad = []
    for k, v in files.items():
        p = os.path.join(HERE, k)
        if not os.path.exists(p) or open(p, encoding='utf-8').read() != v:
            bad.append(f'differs: {REL}/{k}')
    on_disk = set()
    for dp, _, fs in os.walk(HERE):
        for f in fs:
            if f.endswith(('.sql', '.txt', '.md')):
                on_disk.add(os.path.relpath(os.path.join(dp, f), HERE))
    bad += [f'not generated: {REL}/{x}' for x in sorted(on_disk - set(files))]
    probs = all_problems(files, ctx)
    classes = {**{CALL_FILE[c]: 'rolled_back' for c in CALLS}, PROBE_FILE: 'commits'}
    shape_ok = cs().gen_check(HERE, classes)
    for x in bad + probs:
        print(x)
    for line in scan_report(ctx['model'], ctx['s']):
        print('term 3 scan: ' + line)
    for line in seal_scan_lines(seal_scan(seal_sources(ctx['model'], ctx['s']))):
        print('seal scan: ' + line)
    for c in CALLS + ['probe']:
        t = files[PROBE_FILE] if c == 'probe' else files[CALL_FILE[c]]
        code = strip_comments(t)
        ndef = len(DEFERRABLE_RE.findall(code))
        print(f"seal count {c}: seal statements {sum(1 for x in cs().statements(t) if x.startswith('DO $r4272_seal$'))}, "
              f"SET CONSTRAINTS {len(SET_CONSTRAINTS.findall(code))}, DEFERRABLE {ndef}, "
              f"session_replication_role {code.count('session_replication_role')}")
    print(f'check: {len(files)} files, {len(bad)} differ, {len(probs)} rule problem(s), call shape {"ok" if shape_ok else "FAILED"}')
    return 1 if bad or probs or not shape_ok else 0


# ================================================================================================ selftest
def answer(res, code='400'):
    """the sender's answer shape, transcribed from a recorded dry-run answer (window mf-250, call m02): one JSON line
    {"message": "Failed to run sql query: ERROR:  P0001: <text>\\nCONTEXT: ..."} and the status line"""
    if code == '400':
        msg = f'Failed to run sql query: ERROR:  P0001: {RESULT_TAG}{json.dumps(res)}\nCONTEXT:  PL/pgSQL function inline_code_block line 2 at RAISE\n'
        return json.dumps({'message': msg}) + '\nkt-sql: HTTP 400\n'
    if code == '200':
        return json.dumps([{'line': 'DO'}]) + '\nkt-sql: HTTP 200\n'
    return json.dumps({'message': 'nas-sql: transport failure (exit 255): x'}) + '\nkt-sql: HTTP 599\n'


def synth(preds, call):
    """a report that meets every prediction of the call"""
    steps = []
    for sid, (label, rule) in preds[call].items():
        v = {'r': 'ok'}
        if 'exact' in rule:
            v.update(rule['exact'])
        if 'same_as' in rule:
            v['acl'] = '{postgres=X/postgres}'
        if sid == 'bf2_before':
            v['acl'] = '{postgres=X/postgres}'
        if 'base_red' in rule and 'control' not in rule:
            v = {'r': 'read', 'read': {'red': rule['base_red'], 'named': {**dict(rule.get('named_exact') or {}), **{k: list(w) for k, w in (rule.get('named_set') or {}).items()}}}}
        if 'read_red' in rule and 'control' not in rule:
            v = {'r': 'read', 'read': {'red': rule['read_red']}}
        if 'control' in rule:
            v = {'r': 'done', **rule['control'], 'control_error': None}
            if 'base_red' in rule:
                v['got'] = {'read': {'red': rule['base_red'], 'named': {}}}
            if 'read_red' in rule:
                v['got'] = {'read': {'red': rule['read_red']}}
            if 'pc_red' in rule:
                v['got'] = {'error': rule['pc_red'][0] + 'none"'}
        if rule.get('pc_ok'):
            v = {'r': 'row', 'row': {'postcheck': 'ok', 'report_only': ''}}
        if 'stage' in rule:
            v = {'result': rule['stage'], 'apply': 'ok', 'postcheck': 'ok'}
        if 'refusal' in rule:
            v = {'r': 'done', 'refusal': rule['refusal'], 'ledger_before': 230, 'ledger_after': 230, 'ledger_row_absent': True}
        if 'od' in rule:
            v = {'r': 'done', **rule['od'], 'answer_old': rule['predicted_answer'],
                 'mutants': {m: {'applied': w['applied'], 'diff': w['diff']} for m, w in (rule.get('mutants') or {}).items()}}
        steps.append({'k': sid, 'v': v})
    return {'steps': steps, 'report_bytes': 1000}


def edit(res, sid, fn):
    r = json.loads(json.dumps(res))
    for s in r['steps']:
        if s['k'] == sid:
            fn(s)
    return r


def selftest(green_ok=False):
    files, ctx = build()
    preds = ctx['preds']
    PRED_CACHE.update(preds)
    S1_PRED_CACHE.update(ctx['s1p'])
    bad = 0
    n = 0

    def case(name, got_ok, want_ok):
        nonlocal bad, n
        n += 1
        flag = 'ok ' if got_ok == want_ok else 'BAD'
        bad += got_ok != want_ok
        print(f'{flag} {name}: reader ok={got_ok}, expected {want_ok}')

    def all_ok(lines):
        return bool(lines) and all(x[0] for x in lines)

    for c in CALLS:
        g = synth(preds, c)
        case(f'{c}: every prediction met', all_ok(read_call(c, answer(g))), True)
    g = synth(preds, 'c2')
    stage = next(s['k'] for s in g['steps'] if s['k'].startswith('s2'))
    neg = [
        ('success-shaped answer (HTTP 200): STOP', answer(g, '200')),
        ('transport failure (HTTP 599): STOP', answer(g, '599')),
        ('empty answer', ''),
        ('two status lines', answer(g) + 'kt-sql: HTTP 400\n'),
        ('no status line', answer(g).split('\nkt-sql')[0]),
        ('refusal by the guard', json.dumps({'message': f'Failed to run sql query: ERROR:  P0001: {REFUSED_TAG}{GUARD_REFUSALS[2]}'}) + '\nkt-sql: HTTP 400\n'),
        ('no result marker', json.dumps({'message': 'Failed to run sql query: ERROR:  42P01: relation "x" does not exist'}) + '\nkt-sql: HTTP 400\n'),
        ('truncated JSON', json.dumps({'message': f'Failed to run sql query: ERROR:  P0001: {RESULT_TAG}' + json.dumps(g)[:200]}) + '\nkt-sql: HTTP 400\n'),
        ('one stage missing', answer({**g, 'steps': [s for s in g['steps'] if s['k'] != stage]})),
        ('an extra step', answer({**g, 'steps': g['steps'] + [{'k': 'x', 'v': {}}]})),
        ('a halt', answer({**g, 'steps': g['steps'] + [{'k': 'halt', 'v': {'at': 'a21'}}]})),
        ('a stage red', answer(edit(g, stage, lambda s: s['v'].update(result='red')))),
        ('a stage unproven', answer(edit(g, stage, lambda s: s['v'].update(result='unproven')))),
        ('an apply error', answer(edit(g, 'a21', lambda s: s.update(v={'r': 'error', 'state': '42P01', 'msg': 'x'})))),
        ('a chain step unproven', answer(edit(g, 'ch05', lambda s: s.update(v={'r': 'unproven'})))),
        ('post-check failed', answer(edit(g, 'p21', lambda s: s.update(v={'r': 'error', 'msg': 'POSTCHECK 20261118100000 FAILED: x'})))),
        ('baseline red', answer(edit(g, 'base', lambda s: s['v']['read'].update(red=['F1 x: want a, got b'])))),
        ('D3 red on two lines', answer(edit(g, 'd3', lambda s: s['v'].update(got={'error': s['v']['got']['error'].replace(' || REPORT', ' | x: want a, got b || REPORT')})))),
        ('D3 not proven applied', answer(edit(g, 'd3', lambda s: s['v'].update(applied=s['v']['before'])))),
        ('D3 not undone', answer(edit(g, 'd3', lambda s: s['v'].update(after=s['v']['applied'])))),
        ('D4 passed (the control did not turn red)', answer(edit(g, 'd4', lambda s: s['v'].update(got={'row': {'postcheck': 'ok', 'report_only': ''}})))),
        ('limits: transaction_timeout set', answer(edit(g, 'init', lambda s: s['v'].update(transaction_timeout='140s')))),
        ('sender ACL changed by base fix 2', answer(edit(g, 'bf2_after', lambda s: s['v'].update(acl='{x}')))),
    ]
    for name, raw in neg:
        case(f'c2: {name}', all_ok(read_call('c2', raw)), False)
    STOPs = [read_call('c2', answer(g, '200')), read_call('c2', answer(g, '599'))]
    case('HTTP 200 and 599 are labelled STOP', all(l[0][1] == STOP for l in STOPs), True)
    g0 = synth(preds, 'c0')
    for name, fn in [('D0 red on no line', lambda s: s['v']['got']['read'].update(red=[])),
                     ('D0 red on two lines', lambda s: s['v']['got']['read'].update(red=s['v']['got']['read']['red'] + ['F1 x'])),
                     ('D0 control error', lambda s: s['v'].update(control_error='permission denied'))]:
        case(f'c0: {name}', all_ok(read_call('c0', answer(edit(g0, 'd0', fn)))), False)
    case('c0: D6 red only on R3', all_ok(read_call('c0', answer(edit(g0, 'd6', lambda s: s['v']['got']['read'].update(red=s['v']['got']['read']['red'][1:]))))), False)
    case('c0: init without seal: armed', all_ok(read_call('c0', answer(edit(g0, 'init', lambda s: s['v'].pop('seal'))))), False)
    case('c0: init seal read shows one row fewer', all_ok(read_call('c0', answer(edit(g0, 'init', lambda s: s['v'].update(seal_read={**SEAL_ARMED, 'rows': 0}))))), False)
    # the scheduled-job set (SF1), typed here independently of CRON6
    six = ['billing-drain-live | * * * * * | active', 'cleanup-expired-token-claims | */5 * * * * | active',
           'purge-audit-log-pii | 23 * * * * | active', 'purge-expired-support-attachments | 17 * * * * | active',
           'purge-learn-pilot-reports | 17 4 * * * | active', 'submission-sweep | 41 * * * * | active']
    setcron = lambda jobs: (lambda s: s['v']['read']['named'].update(cron=jobs))
    case('c0: cron = the six production jobs (typed in the test)', all_ok(read_call('c0', answer(edit(g0, 'base', setcron(six))))), True)
    case('c0: cron = the six in another order', all_ok(read_call('c0', answer(edit(g0, 'base', setcron(list(reversed(six))))))), True)
    case('c0: cron with a seventh job', all_ok(read_call('c0', answer(edit(g0, 'base', setcron(six + ['billing-drain-test-qa | * * * * * | active']))))), False)
    case('c0: cron with a wrong schedule', all_ok(read_call('c0', answer(edit(g0, 'base', setcron([x.replace('41 * * * *', '42 * * * *') for x in six]))))), False)
    case('c0: cron with an inactive job', all_ok(read_call('c0', answer(edit(g0, 'base', setcron([six[0].replace('active', 'inactive')] + six[1:]))))), False)
    case('c0: cron with one job missing', all_ok(read_call('c0', answer(edit(g0, 'base', setcron(six[1:]))))), False)
    case('c0: cron with a job twice', all_ok(read_call('c0', answer(edit(g0, 'base', setcron(six + six[:1]))))), False)
    case('c0: cron not read', all_ok(read_call('c0', answer(edit(g0, 'base', lambda s: s['v']['read']['named'].pop('cron'))))), False)
    # the seal probe reader and the seal outcome of a call
    pw = lambda msg: json.dumps({'message': msg}) + '\nkt-sql: HTTP 400\n'
    seal_ans = pw(f'Failed to run sql query: ERROR:  P0001: {SEAL_TEXT}\nCONTEXT:  PL/pgSQL function pg_temp_3.r4272_seal_fn() line 3 at RAISE\n')
    case('probe: the seal text in an HTTP 400 answer is NOT a pass (the seal fired inside the file, not at commit)', all_ok(read_probe(seal_ans)), False)
    case('probe: success-shaped answer (STOP)', all_ok(read_probe(answer({}, '200'))), False)
    case('probe: success-shaped answer is labelled STOP', read_probe(answer({}, '200'))[0][1] == STOP, True)
    case('probe: another error', all_ok(read_probe(pw('Failed to run sql query: ERROR:  42601: syntax error at or near "x"'))), False)
    case('probe: refused by the guard', all_ok(read_probe(pw(f'Failed to run sql query: ERROR:  P0001: {REFUSED_TAG}{GUARD_REFUSALS[2]}'))), False)
    seal599 = lambda msg: json.dumps({'message': msg}) + '\nkt-sql: HTTP 599\n'
    # REAL answer: file r-seal-probe.out of the sitting of 2026-12-11 06:21 UTC, md5 3016579406c0eb22f8bb7a9b97b63f8c, transcribed byte for byte
    real_ans = '{"message": "nas-sql: transport failure (exit 3): ERROR:  P0001: R4272_SEAL: this call never commits\\nCONTEXT:  PL/pgSQL function pg_temp_53.r4272_seal_fn() line 3 at RAISE\\nLOCATION:  exec_stmt_raise, pl_exec.c:3911"}\nkt-sql: HTTP 599\n'
    p599 = real_ans.split('"')[3].encode().decode('unicode_escape')   # the message text of the real answer
    p599psql = p599.replace('(exit 3): ', '(exit 3): psql: ', 1)         # the same answer with "psql: " before ERROR (the form first predicted)
    case('probe: the REAL answer (exit 3, no "psql: ")', all_ok(read_probe(real_ans)), True)
    case('probe: the same with "psql: " before ERROR', all_ok(read_probe(seal599(p599psql))), True)
    # a real success answer: the first three lines of r-state-before.out (md5 32ec2962217b8c7dcbc4a93d203fc92f, HTTP 200, read through the sender in the same sitting); its row is omitted
    case('probe: a REAL success answer (HTTP 200, three SET lines) is STOP', read_probe('[{"line": "SET"}, {"line": "SET"}, {"line": "SET"}]\nkt-sql: HTTP 200\n')[0][1] == STOP, True)
    case('probe: a success answer with a COMMIT tag and no error (the seal not armed) is STOP', read_probe('[{"line": "SET"}, {"line": "COMMIT"}]\nkt-sql: HTTP 200\n')[0][1] == STOP, True)
    case('probe: the seal text together with HTTP 200 is STOP', read_probe('[{"line": "' + SEAL_TEXT + '"}]\nkt-sql: HTTP 200\n')[0][1] == STOP, True)
    case('probe: the seal text with a COMMIT tag line (HTTP 599) is not OK', all_ok(read_probe(seal599(p599 + '\nCOMMIT'))), False)
    case('probe: exit 3, the seal text after a file-line prefix (a seal firing INSIDE the file)', all_ok(read_probe(seal599(p599.replace('(exit 3): ', '(exit 3): psql:<stdin>:12: ', 1)))), False)
    case('probe: exit 3, text before the seal sentence on the same line', all_ok(read_probe(seal599(p599.replace('P0001: ', 'P0001: x ', 1)))), False)
    case('probe: exit 3, a different SQLSTATE', all_ok(read_probe(seal599(p599.replace('P0001', '42601', 1)))), False)
    case('probe: exit 3, the seal text only in a CONTEXT line', all_ok(read_probe(seal599('nas-sql: transport failure (exit 3): ERROR:  P0001: something else\nCONTEXT:  ' + SEAL_TEXT))), False)
    case('probe: exit 3, text between "(exit 3): " and ERROR', all_ok(read_probe(seal599(p599.replace('(exit 3): ', '(exit 3): extra ', 1)))), False)
    case('probe: exit 2 with the seal text', all_ok(read_probe(seal599(p599.replace('(exit 3)', '(exit 2)')))), False)
    case('probe: exit 3 without the ERROR text', all_ok(read_probe(seal599(p599.replace('ERROR:  ', '', 1)))), False)
    case('probe: exit 3 with the seal text and R4272_REFUSED', all_ok(read_probe(seal599(p599 + '\n' + REFUSED_TAG + 'seal: x'))), False)
    case('probe: the old transport shape (HTTP 599)', all_ok(read_probe(seal599('nas-sql: transport failure (exit 255): ssh: connect to host: Connection refused'))), False)
    case('probe: empty answer', all_ok(read_probe('')), False)
    case('probe: HTTP 200 is still STOP', read_probe(answer({}, '200'))[0][1] == STOP, True)
    case('probe: refused at arming', all_ok(read_probe(pw(f'Failed to run sql query: ERROR:  P0001: {REFUSED_TAG}seal: permission denied'))), False)
    case('probe: seal fired at arming (R4272_REFUSED seal: R4272_SEAL)', all_ok(read_probe(pw(f'Failed to run sql query: ERROR:  P0001: {REFUSED_TAG}seal: {SEAL_TEXT}'))), False)
    case('probe: transport failure', all_ok(read_probe(answer({}, '599'))), False)
    case('c0: an answer carrying R4272_SEAL is STOP', read_call('c0', seal_ans)[0][1] == STOP and not all_ok(read_call('c0', seal_ans)), True)
    case('c0: old-desktop probe as another user', all_ok(read_call('c0', answer(edit(g0, 'odprobe', lambda s: s['v'].update(user_after='authenticated'))))), False)
    g3 = synth(preds, 'c3')
    case('c3: mutant m2 did not turn red', all_ok(read_call('c3', answer(edit(g3, 'od', lambda s: s['v']['mutants']['m2'].update(diff=[]))))), False)
    case('c3: mutant m1 not proven applied', all_ok(read_call('c3', answer(edit(g3, 'od', lambda s: s['v']['mutants']['m1'].update(applied='x'))))), False)
    case('c3: mutant m3 red elsewhere (still red: OK, MEASURE)', all_ok(read_call('c3', answer(edit(g3, 'od', lambda s: s['v']['mutants']['m3'].update(diff=['members']))))), True)
    case('c3: old and new differ', all_ok(read_call('c3', answer(edit(g3, 'od', lambda s: s['v'].update(diff=['items']))))), False)
    case('c3: D1 refusal text differs', all_ok(read_call('c3', answer(edit(g3, 'd1', lambda s: s['v'].update(refusal='x'))))), False)
    case('c3: D1 ledger moved', all_ok(read_call('c3', answer(edit(g3, 'd1', lambda s: s['v'].update(ledger_after=231))))), False)
    g1 = synth(preds, 'c1')
    case('c1: a slot stage reported green (not predicted)', all_ok(read_call('c1', answer(edit(g1, 's08', lambda s: s['v'].update(result='green'))))) if 's08' in preds['c1'] and preds['c1']['s08'][1].get('stage') == 'unproven' else False, False)
    # the first pass
    s1p = ctx['s1p']
    ok_label = next(k for k, p in s1p.items() if p['kind'] == 'ok')
    red_label = next(k for k, p in s1p.items() if p['kind'] == 'failed' and p.get('ids'))
    sub_label = 's1-postcheck-20261209100000'
    rows_ok = json.dumps([{'line': 'SET'}, {'line': 'SET'}, {'line': 'SET'}, {'line': 'DO'}, {'line': 'ok|'}]) + '\nkt-sql: HTTP 200\n'

    def failed(ids, v='20261118110000'):
        must = ' | '.join(f'{i}: want a, got b' for i in sorted(ids))
        return json.dumps({'message': f'Failed to run sql query: ERROR:  22P02: invalid input syntax for type integer: "POSTCHECK {v} FAILED: {must} || REPORT ONLY: none"\nCONTEXT:  x\n'}) + '\nkt-sql: HTTP 400\n'
    case(f's1: {ok_label} ok', all_ok(read_s1(ok_label, rows_ok)), True)
    case(f's1: {ok_label} failed', all_ok(read_s1(ok_label, failed(['x']))), False)
    case(f's1: {red_label} the predicted ids', all_ok(read_s1(red_label, failed(s1p[red_label]['ids']))), True)
    case(f's1: {red_label} one id more', all_ok(read_s1(red_label, failed(s1p[red_label]['ids'] + ['zzz extra']))), False)
    case(f's1: {red_label} ok instead of red', all_ok(read_s1(red_label, rows_ok)), False)
    case(f's1: {sub_label} subset present', all_ok(read_s1(sub_label, failed(s1p[sub_label]['subset'] + ['x'], '20261209100000'))), True)
    case(f's1: {sub_label} subset missing', all_ok(read_s1(sub_label, failed(['x'], '20261209100000'))), False)
    case('s1: two rows', all_ok(read_s1(ok_label, json.dumps([{'line': 'ok|'}, {'line': 'ok|'}]) + '\nkt-sql: HTTP 200\n')), False)
    case('s1: transport failure', all_ok(read_s1(ok_label, answer({}, '599'))), False)
    case('s1: unknown label', all_ok(read_s1('nope', rows_ok)), False)
    case('s1: counts are MEASURE', all_ok(read_s1('s1-a4-counts', json.dumps([{'line': 'DO'}, {'line': '{"cloud_message_files": 0}'}]) + '\nkt-sql: HTTP 200\n')), True)
    MODEL_CACHE['model'] = ctx['model']
    red = edit(g, 'p23', lambda s: s.update(v={'r': 'error', 'state': '22P02', 'msg': 'invalid input syntax for type integer: "POSTCHECK 20261118120000 FAILED: '
                                                'function cloud_tombstone(uuid,uuid,text,uuid[]) md5: want a, got b || REPORT ONLY: none"'}))
    tl = [x[2] for x in read_call('c2', answer(red)) if x[1] == 'p23' and x[2].startswith('red ')]
    print('   ' + (tl[0] if tl else '(no trace line)'))
    case('a red post-check is traced: object, chain file and its result, migration',
         len(tl) == 1 and '| object cloud_tombstone |' in tl[0] and '(step ' in tl[0] and '20261118120000_' in tl[0] and '(line 23)' in tl[0], True)
    MODEL_CACHE.clear()
    if green_ok:
        case('CONTROL: a success-shaped answer read as OK', all_ok(read_call('c2', answer(g, '200'))), True)
    # static rules: the built files hold, and planted texts are refused
    probs = all_problems(files, ctx)
    case(f'static rules over the {len(files)} generated files ({len(probs)} problem(s))', not probs, True)
    for p in probs[:20]:
        print('   ' + p)
    t2 = files[CALL_FILE['c2']]
    end = t2.index('DO $r4272_end$')
    plants = [('an inserted top-level COMMIT;', t2[:end] + 'COMMIT;\n' + t2[end:]),
              ('an inserted top-level abort;', t2[:end] + 'abort;\n' + t2[end:]),
              ('a stray \\c line', t2[:end] + '\\c postgres\n' + t2[end:]),
              ('a statement after the RAISE', t2 + 'SELECT 1;\n'),
              ('a DO block without a handler', t2[:end] + 'DO $r4272_x$ BEGIN PERFORM 1; END $r4272_x$;\n' + t2[end:]),
              ('the dry-run marker twice', t2 + '-- ' + NAS_MARKER + '\n'),
              ('the hosted marker in full', t2.replace('-- DRY-RUN', '-- ' + HOSTED_MARKER + ' DRY-RUN', 1)),
              ('a COMMIT inside an embedded text', t2.replace("$r4272x_bf1$", "$r4272x_bf1$COMMIT;\n", 1) if '$r4272x_bf1$' in t2 else t2.replace('$r4272x_ch05$', '$r4272x_ch05$COMMIT;\n', 1)),
              ('VACUUM inside an embedded text', t2.replace('$r4272x_ch05$', '$r4272x_ch05$VACUUM;\n', 1)),
              ('dblink inside an embedded text', t2.replace('$r4272x_ch05$', '$r4272x_ch05$SELECT dblink(1);\n', 1)),
              ('a session-ending setting', t2.replace('$r4272x_ch05$', "$r4272x_ch05$SET LOCAL idle_session_timeout = '1s';\n", 1)),
              ('an unsubstituted token', t2.replace('-- DRY-RUN', '-- {put( DRY-RUN', 1))]
    seal_stmt = re.search(r'(?s)DO \$r4272_seal\$.*?\$r4272_seal\$;\n', t2).group(0)
    plants += [('a call without the seal', t2.replace(seal_stmt, '', 1)),
               ('a call with two seals', t2.replace(seal_stmt, seal_stmt + seal_stmt, 1)),
               ('a statement before the seal', t2.replace(seal_stmt, "SET LOCAL lock_timeout = '3s';\n" + seal_stmt, 1)),
               ('a seal without its insert', t2.replace('  INSERT INTO pg_temp.r4272_seal_t (n) VALUES (1);\n', '', 1)),
               ('a seal without INITIALLY DEFERRED', t2.replace('DEFERRABLE INITIALLY DEFERRED FOR EACH ROW', 'DEFERRABLE FOR EACH ROW', 1)),
               ('a seal whose handler swallows the error', t2.replace("    RAISE EXCEPTION 'R4272_REFUSED seal: %', SQLERRM;\n", '    NULL;\n', 1)),
               ('a seal whose text holds the result marker', t2.replace("RAISE EXCEPTION 'R4272_SEAL: this call never commits';", "RAISE EXCEPTION 'R4272_SEAL: this call never commits R4272_RESULT';", 1)),
               ('init without the seal refusal', re.sub(r"(?s)    IF seal IS DISTINCT FROM .*?    END IF;\n", '', t2, count=1)),
               ('the seal after base fix 0', t2.replace(seal_stmt, '', 1).replace('DO $r4272_ch01$', seal_stmt + 'DO $r4272_ch01$', 1)),
               ('SET CONSTRAINTS in a call', t2.replace('$r4272x_ch05$', '$r4272x_ch05$SET CONSTRAINTS ALL IMMEDIATE;\n', 1)),
               ('the seal table altered later', t2.replace('DO $r4272_end$', "DO $r4272_zz$ BEGIN BEGIN ALTER TABLE pg_temp.r4272_seal_t DISABLE TRIGGER ALL; EXCEPTION WHEN query_canceled OR OTHERS THEN NULL; END; END $r4272_zz$;\nDO $r4272_end$", 1))]
    for name, txt in plants:
        pr = call_problems('c2', txt) + do_body_problems('c2', txt)
        case(f'static rule refuses {name}', not pr, False)
    case('static rule refuses a COMMIT in a base-fix DO body',
         not do_body_problems('c2', t2.replace('      DELETE FROM supabase_migrations.schema_migrations WHERE version IN',
                                               '      COMMIT;\n      DELETE FROM supabase_migrations.schema_migrations WHERE version IN', 1)), False)
    nb = t2.replace(re.search(r'(?s)DO \$r4272_base\$.*?\$r4272_base\$;\n', t2).group(0), '', 1)
    case('static rule refuses a call without the baseline read', not call_problems('c2', nb, ctx['steps']['c2'], ctx['model']), False)
    print(f'selftest: {n} cases, ' + ('OK' if not bad else f'{bad} FAILED'))
    return 1 if bad else 0


# ================================================================================================ planted faults
def negative():
    """each planted fault must be caught (a Rule raised, or a rule problem reported); exit 0 only when all are"""
    caught, n = 0, 0
    model = load()
    kit = kit_model()

    def expect(name, fn):
        nonlocal caught, n
        n += 1
        try:
            r = fn()
            hit = bool(r)
        except Rule as e:
            hit, r = True, str(e)
        print(f"{'caught ' if hit else 'MISSED '} {name}: {str(r)[:200]}")
        caught += hit

    def with_chain(drop=None, mutate=None):
        global CHAIN
        old = CHAIN
        try:
            ch = [c for c in old if c[0] != drop]
            if mutate:
                ch = mutate(ch)
            CHAIN = ch
            return load()
        finally:
            CHAIN = old
    expect('one chain file dropped', lambda: with_chain(drop=17) and False)
    expect('one chain file moved (md5)', lambda: with_chain(mutate=lambda ch: [(a, b, c, ('0' * 32 if a == 5 else d)) for a, b, c, d in ch]) and False)

    def byte_changed():
        global rd
        real = rd
        target = 'supabase/migrations/' + model['by_line'][25]['file']
        try:
            rd = lambda rel: real(rel).replace('\n', '\n ', 1) if rel == target else real(rel)
            load()
            return False
        finally:
            rd = real
    expect('one embedded byte of a migration changed', byte_changed)

    def strip_wrong():
        global STRIP
        old = STRIP
        try:
            STRIP = {**old, 'supabase/tests/backlog-4245/rollback-4245.sql': {5: 'BEGIN;', 12: 'COMMIT;'}}
            load()
            return False
        finally:
            STRIP = old
    expect('a strip line that is not BEGIN;/COMMIT;', strip_wrong)

    def four_lines():
        s = sender_transform()
        s['removed'] = 4
        check_sender(s)
        return False
    expect('the comment-strip transform removes 4 lines', four_lines)

    def wrong_md5():
        s = sender_transform()
        s['md5'] = SENDER_REPO_MD5
        check_sender(s)
        return False
    expect('the sender transform gives the repository md5', wrong_md5)
    files, ctx = build(model, kit)
    t2 = files[CALL_FILE['c2']]
    nb = t2.replace(re.search(r'(?s)DO \$r4272_base\$.*?\$r4272_base\$;\n', t2).group(0), '', 1)
    expect('the baseline read removed from a call', lambda: call_problems('c2', nb, ctx['steps']['c2'], model))
    seal_stmt = re.search(r'(?s)DO \$r4272_seal\$.*?\$r4272_seal\$;\n', t2).group(0)
    expect('the seal removed from a call', lambda: call_problems('c2', t2.replace(seal_stmt, '', 1)))
    expect('a statement moved before the seal', lambda: call_problems('c2', t2.replace(seal_stmt, "SET LOCAL lock_timeout = '3s';\n" + seal_stmt, 1)))
    srcs = seal_sources(model, sender_transform())
    planted = [(n, ({**d, next(iter(d)): d[next(iter(d))] + '\nSET CONSTRAINTS ALL IMMEDIATE;\n'} if n.startswith('the 30 chain') else d)) for n, d in srcs]
    expect('an embedded chain file containing SET CONSTRAINTS', lambda: seal_scan_problems(seal_scan(planted)))
    planted2 = [(n, ({**d, next(iter(d)): d[next(iter(d))] + '\nSET CONSTRAINTS ALL IMMEDIATE;\n'} if n.startswith('the post-checks') else d)) for n, d in srcs]
    expect('an embedded post-check containing SET CONSTRAINTS', lambda: seal_scan_problems(seal_scan(planted2)))
    expect('init without the seal refusal', lambda: call_problems('c2', re.sub(r"(?s)    IF seal IS DISTINCT FROM .*?    END IF;\n", '', t2, count=1)))
    pt = files[PROBE_FILE]
    c0s = cs().statements(files[CALL_FILE['c0']])[0]
    expect('the probe without its seal', lambda: probe_problems(pt.replace(seal_stmt, '', 1), c0s))
    expect('the probe with a final RAISE', lambda: probe_problems(pt + "DO $r4272_end$\nBEGIN\n  RAISE EXCEPTION 'R4272_RESULT x';\nEND\n$r4272_end$;\n", c0s))
    expect('the probe with a write to a non-temp object', lambda: probe_problems(pt + 'DELETE FROM public.cloud_message_files;\n', c0s))
    expect('the probe with a different seal text than the calls', lambda: probe_problems(pt.replace("'R4272_SEAL: this call never commits'", "'R4272_SEAL: this probe never commits'", 1), c0s))
    expect('a COMMIT; added to base fix 1', lambda: do_body_problems('c2', t2.replace(
        '      DELETE FROM supabase_migrations.schema_migrations WHERE version IN', '      COMMIT;\n      DELETE FROM supabase_migrations.schema_migrations WHERE version IN', 1)))
    expect('a COMMIT; added to base fix 2 (embedded)', lambda: call_problems('c2', t2.replace('$r4272x_bf2$', '$r4272x_bf2$COMMIT;\n', 1)))
    ap = re.search(r'(?s)(DO \$r4272_a2[12]\$.*?\$r4272_a2[12]\$;\n)(DO \$r4272_p2[12]\$)', t2)
    swapped = t2.replace(ap.group(1), '', 1).replace('DO $r4272_measure$', ap.group(1) + 'DO $r4272_measure$', 1)
    expect('a post-check not right after its apply', lambda: call_problems('c2', swapped, ctx['steps']['c2'], model))
    PRED_CACHE.update(ctx['preds'])
    g = synth(ctx['preds'], 'c2')
    expect('a reader given a success-shaped answer', lambda: [l for l in read_call('c2', answer(g, '200')) if l[1] == STOP])
    stage = next(s['k'] for s in g['steps'] if s['k'].startswith('s2'))
    expect('a reader given a report with one stage missing', lambda: [l for l in read_call('c2', answer({**g, 'steps': [s for s in g['steps'] if s['k'] != stage]})) if not l[0]])
    print(f'negative: {n} planted faults, {caught} caught' + ('' if caught == n else f', {n - caught} MISSED'))
    return 0 if caught == n else 1


# ================================================================================================ main
def main(a):
    if a[:1] == ['build']:
        files, ctx = build()
        probs = all_problems(files, ctx)
        if probs:
            print('\n'.join(probs))
            print(f'build: {len(probs)} rule problem(s); nothing written')
            return 1
        write(files)
        for k in sorted(files):
            print('written', f'{REL}/{k}', md5(files[k]), len(files[k].encode()))
        return 0
    if a[:1] == ['check']:
        return check()
    if a[:1] == ['selftest']:
        return selftest(green_ok='--control-green-ok' in a[1:])
    if a[:1] == ['negative']:
        return negative()
    if a[:1] == ['read'] and len(a) == 3 and a[1] in CALLS:
        files, ctx = build()
        PRED_CACHE.update(ctx['preds'])
        MODEL_CACHE['model'] = ctx['model']
        lines = read_call(a[1], open(a[2], encoding='utf-8').read())
        for ok, lab, txt in lines:
            print(f"{'OK' if ok else 'NOT OK'} {lab}: {txt}")
        good = bool(lines) and all(x[0] for x in lines)
        unp = [x[1] for x in lines if 'unproven' in x[2] and x[1].startswith('s')]
        print(f'READ {a[1]}: ' + ('OK, as predicted' if good else 'NOT OK')
              + (f'; {len(unp)} stage(s) unproven ({", ".join(unp)}): the rehearsal is not done until a later call proves them' if unp else ''))
        return 0 if good else 1
    if a[:1] == ['read-probe'] and len(a) == 2:
        lines = read_probe(open(a[1], encoding='utf-8').read())
        for ok, lab, txt in lines:
            print(f"{'OK' if ok else 'NOT OK'} {lab}: {txt}")
        good = bool(lines) and all(x[0] for x in lines)
        print('READ seal-probe: ' + ('OK, as predicted' if good else 'NOT OK'))
        return 0 if good else 1
    if a[:1] == ['read-s1'] and len(a) == 3:
        files, ctx = build()
        S1_PRED_CACHE.update(ctx['s1p'])
        lines = read_s1(a[1], open(a[2], encoding='utf-8').read())
        for ok, lab, txt in lines:
            print(f"{'OK' if ok else 'NOT OK'} {lab}: {txt}")
        good = bool(lines) and all(x[0] for x in lines)
        print(f'READ {a[1]}: ' + ('OK' if good else 'NOT OK'))
        return 0 if good else 1
    print(__doc__)
    return 2


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except Rule as e:
        print('RULE:', e)
        sys.exit(1)
