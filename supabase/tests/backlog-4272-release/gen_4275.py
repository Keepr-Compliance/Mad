#!/usr/bin/env python3
"""BACKLOG-4275 production release list, migrations 20261221100000, 110000 and 115000 (sitting 1). No database access.

Writes and checks:
  preread-4275.sql             read, raises: what the three migrations' own pre-checks need and can be read before the first
                               apply, the exact ledger end and row count; reports counts and locks.
  midread-4275.sql             read, raises: the same for 20261221115000, just before it; and no old transaction holding a
                               lock on storage.objects or auth.users.
  postread-4275.sql            read, raises: ledger end and row count, one transaction per migration.
  rollback-preread-4275f1/f2/f3.sql   never listed: the read before each rollback in the draft lists.
  marker-read-4275.sql         never listed: the lost-answer read.
  harness-4275-card-rehearsal.sql     never listed: one rolled-back call for the hosted test database (harness_4275card.py).
  ../backlog-4275/DRAFT-ROLLBACK-LIST-{100000,110000,115000}.txt   one draft rollback list per stop point (never armed).
  README.md                    the section between the gen_4275 begin / end lines.
  RELEASE-LIST.txt             entries 454-465, only by write-list.
The applies and rollbacks are made by ../backlog-4275/gen_f1.py, gen_f2.py, gen_f3.py and pinned here by md5; the post-checks
are read from disk (../backlog-4263-prod/gen.py makes them).

Usage: gen_4275.py [write | write-list | check | selftest [--control-green-ok] | judge <saved answer>]
"""
import os
import re
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_4276 as g76                                                                                  # noqa: E402

REPO, REL, PROD, rd, rt, md5, sql_lit = g76.REPO, g76.REL, g76.PROD, g76.rd, g76.rt, g76.md5, g76.sql_lit
KIT = 'supabase/tests/backlog-4275'
V1, V2, V3 = VERSIONS = ('20261221100000', '20261221110000', '20261221115000')
PREV = '20261220200000'
LIST_PATH, README_PATH = g76.LIST_PATH, g76.README_PATH
TAG = {V1: 'f1', V2: 'f2', V3: 'f3'}
PREREAD, MIDREAD, POSTREAD = (f'{REL}/{x}-4275.sql' for x in ('preread', 'midread', 'postread'))
MARKER_READ = f'{REL}/marker-read-4275.sql'
REHEARSAL = f'{REL}/harness-4275-card-rehearsal.sql'
RB_PREREAD = {v: f'{REL}/rollback-preread-4275{TAG[v]}.sql' for v in VERSIONS}
APPLY = {v: f'{KIT}/apply-{v}.sql' for v in VERSIONS}
ROLLBACK = {v: f'{KIT}/rollback-{v}.sql' for v in VERSIONS}
KIT_POST = {v: f'{PROD}/postcheck-{v}.sql' for v in VERSIONS}
FINAL = {v: f'{PROD}/postcheck-final-4275{TAG[v]}.sql' for v in VERSIONS}
DRAFT = {v: f'{KIT}/DRAFT-ROLLBACK-LIST-{v[8:]}.txt' for v in VERSIONS}
# migration md5s: the copies applied on the hosted test database (tracker rows e58f023a, 9d8efed1)
MIGRATION_MD5 = {V1: 'f23f96514b2b81acc6c0d947363b4730', V2: '13ddd1f415b67a842933665d6a8d09e3', V3: '51980008237076732ff5d391eebe99b3'}
# apply files: (whole file, the file without the line-1 marker = the bytes sent on the hosted test database)
APPLY_PIN = {V1: ('ef7b172be8e225c9c84e5ece89560da7', 'cb7781c63fae7f9ae04466a5b439fa1c'),
             V2: ('530f17d4d54c9b8f5d5a1b50155472d1', '87f582e34c058e61db6034e616d36236'),
             V3: ('0999f9e6acd6f234556960d64815850f', 'deb0410d21314ae161d20a0c00393681')}
ROLLBACK_PIN = {V1: '18a41f42c2d48ac47fd3b27778b61929', V2: '7822d051650fd7116da1f7d3ee80a076', V3: '84cd0d32df948c69c88d741852e7e126'}
BASE_MD5 = 'dc9ee4cdc55c33af992d9da14d5a416a'      # RELEASE-LIST.txt through entry 453, as on develop
FIRST = 454
ROWS_BEFORE = 375                                  # ledger rows after entry 450
REHEARSAL_RUN_MD5 = 'a71a907f04cd858f125a146f6c422b39'   # the bytes sent on the hosted test database (tracker row 8f9079aa)
APPLY_STOP_S = 10                                  # ruling 413fade7: stop when the 115000 apply took longer than this
ENTRIES = [('read', PREREAD, 'pre-read: raises unless the database is in the state the three migrations need'),
           ('apply', APPLY[V1], f'migration {V1} unchanged and its ledger row (marker `pre4275f1`)'),
           ('read', KIT_POST[V1], f'post-check of {V1}; raises'),
           ('read', FINAL[V1], f'cumulative post-check, state through {V1}; raises'),
           ('apply', APPLY[V2], f'migration {V2} unchanged and its ledger row (marker `pre4275f2`)'),
           ('read', KIT_POST[V2], f'post-check of {V2}; raises'),
           ('read', FINAL[V2], f'cumulative post-check, state through {V2}; raises'),
           ('read', MIDREAD, f'mid-read: what {V3} needs, and the locks on `storage.objects` and `auth.users`; raises'),
           ('apply', APPLY[V3], f'migration {V3} unchanged and its ledger row (marker `pre4275f3`)'),
           ('read', KIT_POST[V3], f'post-check of {V3}; raises'),
           ('read', POSTREAD, 'post-read: ledger, one transaction per migration; raises'),
           ('read', FINAL[V3], f'cumulative post-check, state through {V3}; raises')]
LAST = FIRST + len(ENTRIES) - 1
HEAD_START = f'# Entries {FIRST}-'
SEQ = {p: FIRST + i for i, (_, p, _) in enumerate(ENTRIES)}
NEVER = [*RB_PREREAD.values(), MARKER_READ, REHEARSAL, *ROLLBACK.values(), *DRAFT.values()]
BEGIN_LINE = f'<!-- gen_4275 begin: generated by {REL}/gen_4275.py; do not hand-edit -->'
END_LINE = '<!-- gen_4275 end -->'
LEDGER = 'supabase_migrations.schema_migrations'
TABLES = ('public.cloud_autosave_settings', 'public.cloud_release_switches', 'public.cloud_message_files', 'storage.objects', 'auth.users')
# one function each migration writes that no later migration of the card writes again
WITNESS = {V1: 'public._mcp_files_open(uuid)', V2: 'public.cloud_register_blob(uuid,uuid,text,bigint,text)', V3: 'public.set_my_cloud_files(uuid,uuid,boolean)'}
POLICY = 'Cloud deal files: owner uploads registered blob'


# ------------------------------------------------------------------------------------------------ what the migrations pin
def block(text, tag):
    a, b = text.index(f'DO ${tag}$\n'), text.index(f'\n${tag}$;\n')
    assert text.count(f'DO ${tag}$\n') == 1 and b > a, tag
    return text[a:b]


PIN_RE = re.compile(r"to_regprocedure\('(public\.[^']+)'\)\);\n  IF \(f ->> 'md5' = '([0-9a-f]{32})' AND f ->> 'owner' = '(\w+)' AND f -> 'secdef' = '(true|false)'::jsonb"
                    r" AND f ->> 'vol' = '(\w)'\n      AND f -> 'config' = to_jsonb\(ARRAY\['search_path=\"\"'\]\)\) IS NOT TRUE")
RB_PIN_RE = re.compile(r"to_regprocedure\('(public\.[^']+)'\)\);\n  IF v IS DISTINCT FROM '([0-9a-f]{32})' THEN")


def pre_block(v):
    return block(rt(APPLY[v]), f'pre4275{TAG[v]}')


def pins(v):
    """[(signature, 'md5 owner mode volatility search_path')] of the migration's own pre-check"""
    p = PIN_RE.findall(pre_block(v))
    assert len(p) == {V1: 4, V2: 5, V3: 5}[v] == pre_block(v).count("f ->> 'md5' = "), (v, len(p))
    return [(s, f"{m} {o} {'definer' if d == 'true' else 'invoker'} {vol} search_path=\"\"") for s, m, o, d, vol in p]


def written_before(sig, want, v):
    """the body md5 is what an earlier migration of this card writes: that version, else None"""
    w = g76.writer(g76.fname(sig), v)
    assert w is not None and w[1] == [want.split(' ')[0]], (sig, want, w)
    return w[0] if w[0] in VERSIONS else None


def live_pins():
    """the pins that can be read before the first apply; the others name a body this card writes (checked here, not read)"""
    return [(s, w) for v in VERSIONS for s, w in pins(v) if written_before(s, w, v) is None]


def in_card_pins():
    return [(v, s, w, written_before(s, w, v)) for v in VERSIONS for s, w in pins(v) if written_before(s, w, v)]


def rb_pins(v):
    """the bodies the rollbacks from v down need, as they are while v is the newest: (signature, md5)"""
    out = {}
    for x in VERSIONS[:VERSIONS.index(v) + 1]:
        p = RB_PIN_RE.findall(rt(ROLLBACK[x]).split('SET ROLE')[0])
        assert p, x
        out.update(dict(p))                    # a later migration's body replaces the earlier one
    return sorted(out.items())


# ------------------------------------------------------------------------------------------------ terms
LEDGER_MAX = f"(SELECT max(m.version) FROM {LEDGER} m)"
LEDGER_ROWS = f"(SELECT count(*) FROM {LEDGER} m)"
ledger_terms = lambda end, n: [(f'ledger ends at {end}', f"{LEDGER_MAX} IS NOT DISTINCT FROM '{end}'"), (f'ledger has {n} rows', f"{LEDGER_ROWS} = {n}")]
no_fn = lambda sig: (f'{sig} absent', f"NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{sig}'))")
no_col = lambda t, c: (f'public.{t}.{c} absent', "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = "
                       f"pg_catalog.to_regclass('public.{t}') AND a.attname = '{c}' AND NOT a.attisdropped)")
no_con = lambda c: (f'constraint {c} absent', f"NOT EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conrelid = pg_catalog.to_regclass('public.cloud_message_files') AND k.conname = '{c}')")
NEW_COLS = [('cloud_autosave_settings', 'files_enabled'), ('cloud_autosave_settings', 'files_changed_at'), ('cloud_release_switches', 'files_upload'),
            ('cloud_message_files', 'text_content'), ('cloud_message_files', 'text_state')]
NEW_CONS = {V1: ['cloud_message_files_text_content_ck', 'cloud_message_files_text_state_ck', 'cloud_message_files_removed_text_ck'], V2: ['cloud_message_files_removed_meta_ck']}
NEW_FNS = {V1: ['public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamp with time zone,uuid,boolean)', 'public._mcp_r_get_message(uuid,integer,boolean)',
                'public._mcp_files_min_notice()', 'public._mcp_conn_files(uuid)', 'public._mcp_files_open(uuid)', 'public._cloud_message_file_text_clear()', 'public._cloud_file_quota_mb(uuid)'],
           V2: ['public._cloud_files_gate(uuid,uuid)', 'public._cloud_files_quota(uuid,text,bigint)'],
           V3: ['public._cloud_files_upload_open(text)', 'public.set_my_cloud_files(uuid,uuid,boolean)']}
NO_TRIGGER = ('trigger cloud_message_files_text_clear absent', "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgrelid = pg_catalog.to_regclass('public.cloud_message_files') AND t.tgname = 'cloud_message_files_text_clear')")
NO_KEY = ('plan key cloud_file_quota_mb absent', "NOT EXISTS (SELECT 1 FROM public.feature_definitions fd WHERE fd.key = 'cloud_file_quota_mb')")
NO_TABLE = ('public.cloud_file_purges absent', "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_class c WHERE c.oid = pg_catalog.to_regclass('public.cloud_file_purges'))")
REMOVED_ROWS = ('no removed file row holds a name, type, size or blob', "NOT EXISTS (SELECT 1 FROM public.cloud_message_files f WHERE f.removed_at IS NOT NULL"
                " AND (f.filename IS NOT NULL OR f.mime_type IS NOT NULL OR f.size_bytes IS NOT NULL OR f.blob_id IS NOT NULL))")
WITH_CHECK = (f"(SELECT p.with_check FROM pg_catalog.pg_policies p WHERE p.schemaname = 'storage' AND p.tablename = 'objects' AND p.policyname = '{POLICY}'"
              " AND p.cmd = 'INSERT' AND p.roles::text = '{authenticated}')")
POLICY_HAS = ["bucket_id = 'cloud-deal-files'", 'split_part(', 'cloud_autosave_entitled()', 'b.uploaded_at IS NULL', 'b.purge_requested_at IS NULL']
POLICY_HAS_NOT = '_cloud_files_upload_open'
POLICY_TERM = ('the storage upload policy is the 20261112190000 one', f"(SELECT " + ' AND '.join(f"strpos(x.w, {sql_lit(n)}) > 0" for n in POLICY_HAS)
               + f" AND strpos(x.w, '{POLICY_HAS_NOT}') = 0 FROM (SELECT {WITH_CHECK} AS w) x)")
GRANTS = "pg_catalog.current_setting('supautils.policy_grants', true)"
GRANTS_TERM = ('supautils.policy_grants names storage.objects', f"strpos({GRANTS}, 'storage.objects') > 0")
PAGE_TERM = ('the approval page and every connection are below version 5', "((SELECT s.notice_version FROM public.mcp_settings s WHERE s.id) < 5"
             " AND NOT EXISTS (SELECT 1 FROM public.mcp_connections c WHERE c.notice_version >= 5))")
FORCE_TERM = ('row security is not forced on the three tables the gate reads', "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_class c WHERE c.relforcerowsecurity"
              " AND c.oid IN (pg_catalog.to_regclass('public.mcp_connections'), pg_catalog.to_regclass('public.cloud_autosave_settings'), pg_catalog.to_regclass('public.cloud_release_switches')))")
OLD_LOCK_TERM = ('no transaction older than 10 seconds holds a lock on storage.objects or auth.users',
                 "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_locks l JOIN pg_catalog.pg_stat_activity a ON a.pid = l.pid WHERE l.granted AND a.pid <> pg_catalog.pg_backend_pid()"
                 " AND l.relation IN (pg_catalog.to_regclass('storage.objects'), pg_catalog.to_regclass('auth.users')) AND extract(epoch FROM (pg_catalog.now() - a.xact_start)) > 10)")
same_tx = lambda v: (f'one transaction wrote the ledger row of {v} and {g76.fname(WITNESS[v])}',
                     f"(SELECT m.xmin FROM {LEDGER} m WHERE m.version = '{v}') = (SELECT p.xmin FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{WITNESS[v]}'))")
# what the rollbacks refuse on, by the migration whose rollback does
RB_TERMS = {
    V1: [('no web message wrapper calls the readers', "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = (SELECT n.oid FROM pg_catalog.pg_namespace n WHERE n.nspname = 'public')"
                                                      " AND p.proname IN ('web_list_deal_messages', 'web_get_message'))"),
         ('no file row holds text or a text state', "NOT EXISTS (SELECT 1 FROM public.cloud_message_files f WHERE f.text_content IS NOT NULL OR f.text_state <> 'none')"),
         ('nobody changed the attachments setting', 'NOT EXISTS (SELECT 1 FROM public.cloud_autosave_settings s WHERE s.files_enabled IS NOT TRUE OR s.files_changed_at IS NOT NULL)'),
         ('the release switch files_upload is off', 'NOT EXISTS (SELECT 1 FROM public.cloud_release_switches w WHERE w.files_upload)'),
         ('no edited plan row of cloud_file_quota_mb', "NOT EXISTS (SELECT 1 FROM public.plan_features pf JOIN public.feature_definitions fd ON fd.id = pf.feature_id"
                                                       " WHERE fd.key = 'cloud_file_quota_mb' AND (pf.value IS DISTINCT FROM '5120' OR pf.enabled IS NOT TRUE))"),
         ('no organization override of cloud_file_quota_mb', "NOT EXISTS (SELECT 1 FROM public.organization_plans op WHERE strpos(op.feature_overrides::text, '\"cloud_file_quota_mb\"') > 0)")],
    V2: [],
    V3: [('no attachments purge is owed', 'NOT EXISTS (SELECT 1 FROM public.cloud_file_purges p)')]}


def pre_terms():
    fns = [no_fn(s) for v in VERSIONS for s in NEW_FNS[v]]
    return (ledger_terms(PREV, ROWS_BEFORE) + fns + [no_col(t, c) for t, c in NEW_COLS] + [no_con(c) for v in (V1, V2) for c in NEW_CONS[v]]
            + [NO_TRIGGER, NO_KEY, NO_TABLE, REMOVED_ROWS, POLICY_TERM, GRANTS_TERM, PAGE_TERM, FORCE_TERM])


def mid_terms():
    return ledger_terms(V2, ROWS_BEFORE + 2) + [no_fn(s) for s in NEW_FNS[V3]] + [NO_TABLE, POLICY_TERM, GRANTS_TERM, OLD_LOCK_TERM]


def post_terms():
    return ledger_terms(V3, ROWS_BEFORE + 3) + [same_tx(v) for v in VERSIONS]


def rb_terms(v):
    below = VERSIONS[:VERSIONS.index(v) + 1]
    return [(f'ledger ends at {v}', f"{LEDGER_MAX} IS NOT DISTINCT FROM '{v}'")] + [t for x in below for t in RB_TERMS[x]]


# ------------------------------------------------------------------------------------------------ the reads
def report(done):
    """reported values: counts and settings, never an id. done = the migrations applied when the read runs"""
    count = lambda t, w='': f"(SELECT count(*) FROM {t}{' WHERE ' + w if w else ''})"
    grouped = lambda e, f: f"(SELECT coalesce(jsonb_object_agg(k.g, k.n), '{{}}'::jsonb) FROM (SELECT {e} AS g, count(*) AS n FROM {f} GROUP BY 1) k)"
    tabs = ', '.join(f"pg_catalog.to_regclass('{t}')" for t in TABLES)
    rows = [('ledger_max', LEDGER_MAX), ('ledger_rows', LEDGER_ROWS),
            ('ledger_tail', f"(SELECT jsonb_agg(m.version ORDER BY m.version) FROM {LEDGER} m WHERE m.version >= '{PREV}')"),
            ('plans', count('public.plans')), ('feature_definitions', count('public.feature_definitions')), ('plan_features', count('public.plan_features')),
            ('quota_plan_rows', "(SELECT count(*) FROM public.plan_features pf JOIN public.feature_definitions fd ON fd.id = pf.feature_id WHERE fd.key = 'cloud_file_quota_mb')"),
            ('file_rows', count('public.cloud_message_files')), ('file_rows_removed', count('public.cloud_message_files f', 'f.removed_at IS NOT NULL')),
            ('blobs', count('public.cloud_blobs')), ('blob_bytes', '(SELECT coalesce(sum(b.size_bytes), 0) FROM public.cloud_blobs b)'),
            ('bucket_objects', count('storage.objects o', "o.bucket_id = 'cloud-deal-files'")),
            ('settings_rows', count('public.cloud_autosave_settings')), ('cloud_off_purges', count('public.cloud_off_purges')),
            ('erase_job_live', 'public._cloud_erase_job_live()'),
            ('notice_version', '(SELECT s.notice_version FROM public.mcp_settings s WHERE s.id)'),
            ('connections_by_notice_version', grouped('c.notice_version::text', 'public.mcp_connections c'))]
    if V1 in done:
        rows += [('files_upload', '(SELECT w.files_upload FROM public.cloud_release_switches w WHERE w.id)'),
                 ('files_enabled_not_true', count('public.cloud_autosave_settings s', 's.files_enabled IS NOT TRUE')),
                 ('files_setting_changed', count('public.cloud_autosave_settings s', 's.files_changed_at IS NOT NULL'))]
    if V3 in done:
        rows += [('file_purges_owed', count('public.cloud_file_purges'))]
    rows += [('locks', "(SELECT coalesce(jsonb_agg(jsonb_build_object('table', k.t, 'mode', k.mode, 'granted', k.granted, 'sessions', k.n)), '[]'::jsonb)"
              " FROM (SELECT l.relation::regclass::text AS t, l.mode, l.granted, count(*) AS n FROM pg_catalog.pg_locks l"
              f" WHERE l.relation IN ({tabs}) AND l.pid <> pg_catalog.pg_backend_pid()"
              " AND l.database = (SELECT d.oid FROM pg_catalog.pg_database d WHERE d.datname = pg_catalog.current_database()) GROUP BY 1, 2, 3) k)"),
             ('waiting_locks', '(SELECT count(*) FROM pg_catalog.pg_locks l WHERE NOT l.granted)'),
             ('idle_in_transaction', "(SELECT count(*) FROM pg_catalog.pg_stat_activity a WHERE a.state LIKE 'idle in transaction%')"),
             ('oldest_transaction_seconds', "(SELECT round(extract(epoch FROM max(pg_catalog.now() - a.xact_start))::numeric, 1) FROM pg_catalog.pg_stat_activity a WHERE a.pid <> pg_catalog.pg_backend_pid())"),
             ('policy_grants_set', f'{GRANTS} IS NOT NULL'),
             ('server_version', "pg_catalog.current_setting('server_version')"),
             ('statement_timeout', "pg_catalog.current_setting('statement_timeout')"), ('now', 'pg_catalog.now()')]
    return ',\n'.join(f"    '{k}', {e}" for k, e in rows)


FACTS = ("pg_catalog.md5(q.prosrc) || ' ' || pg_catalog.pg_get_userbyid(q.proowner) || CASE WHEN q.prosecdef THEN ' definer ' ELSE ' invoker ' END"
         " || q.provolatile::text || ' ' || coalesce(pg_catalog.array_to_string(q.proconfig, ','), '-')")


def raising_read(path, head, label, pin_rows, facts, terms, done):
    term_rows = ',\n'.join(f"    ({sql_lit(k)}, {e})" for k, e in terms)
    pin_cte, pin_bad, pin_col = '', '', ''
    if pin_rows:
        got = f"(SELECT {facts} FROM pg_catalog.pg_proc q WHERE q.oid = pg_catalog.to_regprocedure(p.sig))"
        pin_cte = 'pin(sig, want) AS (VALUES\n' + ',\n'.join(f"    ({sql_lit(s)}, {sql_lit(w)})" for s, w in pin_rows) + '),\n'
        pin_bad = (f"  SELECT 'body ' || p.sig || ' is ' || coalesce({got}, 'missing') || ', expected ' || p.want\n    FROM pin p\n"
                   f"   WHERE {got} IS DISTINCT FROM p.want\n  UNION ALL\n")
        pin_col = '       (SELECT count(*) FROM pin) AS pins_read,\n'
    return (f"-- {os.path.basename(path)}  (generated by {REL}/gen_4275.py; do not hand-edit)\n{head}"
            "-- Raises (the sender records refused and deletes the arm) when a term does not hold, with every reported value in the text:\n"
            f"--   ERROR 22P02 invalid input syntax for type integer: \"{label} REFUSED: <term> | ... || VALUES: {{...}}\"\n"
            "-- Prints counts only, never an id. One SELECT, one row. Writes nothing.\n"
            f"WITH\n{pin_cte}term(k, ok) AS (VALUES\n{term_rows}),\n"
            f"bad(d) AS (\n{pin_bad}  SELECT t.k FROM term t WHERE t.ok IS NOT TRUE),\n"
            f"rep(v) AS (SELECT jsonb_build_object(\n{report(done)}))\n"
            "SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM bad) THEN 'ok'\n"
            f"            ELSE ('{label} REFUSED: ' || (SELECT string_agg(b.d, ' | ' ORDER BY b.d) FROM bad b) || ' || VALUES: ' || (SELECT r.v::text FROM rep r))::integer::text END AS answer,\n"
            + pin_col + "       (SELECT count(*) FROM term) AS terms_read, (SELECT r.v FROM rep r) AS reported;\n")


def preread_text():
    named = ''.join(f"--   {v} pins {s} = {w.split(' ')[0]}: the body {b} writes\n" for v, s, w, b in in_card_pins())
    return raising_read(PREREAD,
                        f"-- BACKLOG-4275; release list entry {SEQ[PREREAD]}: read before apply-{V1}.sql; read-only.\n"
                        f"-- Guards: the ledger ends at {PREV} with {ROWS_BEFORE} rows; {len(live_pins())} function bodies the three pre-checks pin, with owner, mode and settings;\n"
                        "-- every object of the three absent; the storage policy; the approval page. Not readable yet, checked by the generator:\n" + named,
                        'PREREAD 4275', live_pins(), FACTS, pre_terms(), ())


def midread_text():
    return raising_read(MIDREAD,
                        f"-- BACKLOG-4275; release list entry {SEQ[MIDREAD]}: read before apply-{V3}.sql; read-only.\n"
                        f"-- Guards: the ledger ends at {V2} with {ROWS_BEFORE + 2} rows; the five function bodies its pre-check pins; its objects absent; the\n"
                        "-- storage policy; no old transaction holding a lock on storage.objects or auth.users (the apply waits for both).\n",
                        'MIDREAD 4275', pins(V3), FACTS, mid_terms(), (V1, V2))


def postread_text():
    return raising_read(POSTREAD,
                        f"-- BACKLOG-4275; release list entry {SEQ[POSTREAD]}: read after apply-{V3}.sql and its post-check; read-only.\n"
                        f"-- Guards: the ledger ends at {V3} with {ROWS_BEFORE + 3} rows; each migration's ledger row and one function only it\n"
                        "-- writes carry the same transaction id. Settings, switch and plan values are reported only: people may change them.\n",
                        'POSTREAD 4275', [], FACTS, post_terms(), VERSIONS)


def rb_preread_text(v):
    done = VERSIONS[:VERSIONS.index(v) + 1]
    return raising_read(RB_PREREAD[v],
                        f"-- BACKLOG-4275; NOT an entry of RELEASE-LIST.txt; read-only. Read before rollback-{v}.sql in the draft rollback lists.\n"
                        f"-- Guards: {v} is the newest migration; the bodies the rollbacks down to {V1} need; everything those rollbacks refuse on.\n",
                        f'ROLLBACK PREREAD 4275{TAG[v].upper()}', rb_pins(v), 'pg_catalog.md5(q.prosrc)', rb_terms(v), done)


def marker_read_text():
    rows = ''.join(f"    ('apply {v}', 'pre4275' || '{TAG[v]}', '{v}'),\n" for v in VERSIONS)
    rows += ',\n'.join(f"    ('rollback {v}', '-- rollback-' || '{v}.sql (generated', '{v}')" for v in VERSIONS)
    return (f"-- marker-read-4275.sql  (generated by {REL}/gen_4275.py; do not hand-edit)\n"
            "-- BACKLOG-4275; NOT a list entry; read-only. Sent outside the sender, each time fresh, after an apply or a rollback with no\n"
            "-- known result. running: other backends, not idle, whose query text holds the line-1 text of that file. The patterns are built\n"
            "-- by concatenation so this query does not match itself. ledger_row: whether that version is in the ledger. How to judge: README.md.\n"
            "-- One SELECT. Writes nothing.\n"
            f"SELECT m.entry, count(a.pid) AS running,\n       EXISTS (SELECT 1 FROM {LEDGER} s WHERE s.version = m.version) AS ledger_row,\n"
            f"       {LEDGER_MAX.replace(' m)', ' x)').replace('m.version', 'x.version')} AS ledger_max, pg_catalog.clock_timestamp() AS read_at\n"
            f"  FROM (VALUES\n{rows}) m(entry, marker, version)\n"
            "  LEFT JOIN pg_stat_activity a\n"
            "    ON a.pid <> pg_backend_pid() AND a.state IS DISTINCT FROM 'idle' AND strpos(a.query, m.marker) > 0\n"
            " GROUP BY m.entry, m.marker, m.version\n ORDER BY m.version, m.entry;\n")


def sql_files():
    import harness_4275card as H
    H.bind(sys.modules[__name__])
    out = {PREREAD: preread_text(), MIDREAD: midread_text(), POSTREAD: postread_text(), MARKER_READ: marker_read_text(), **{RB_PREREAD[v]: rb_preread_text(v) for v in VERSIONS}}
    out[REHEARSAL] = H.text(out)
    return out


# ------------------------------------------------------------------------------------------------ the lists
def split_list(text):
    """(base, block, what follows)"""
    i = text.find('\n' + HEAD_START)
    if i < 0:
        return text, '', ''
    k = text.find('\n# Entries ', i + 1)
    return (text[:i + 1], text[i + 1:], '') if k < 0 else (text[:i + 1], text[i + 1:k + 1], text[k + 1:])


def line(n, kind, p, fb=rd):
    return f'{n:03d}|{kind}|{p}|{md5(fb(p))}|{len(fb(p))}'


def block_text(fb=rd):
    return (f"{HEAD_START}{LAST} (BACKLOG-4275 {V1}, 110000, 115000): attachments, sitting 1, on a new arm. See README.md in this folder.\n"
            f"# Made by {REL}/gen_4275.py write-list; entries 001-453 are pinned by md5; its check recomputes md5 and bytes.\n"
            + ''.join(line(FIRST + i, k, p, fb) + '\n' for i, (k, p, _) in enumerate(ENTRIES)))


def draft_rows(v):
    """what the draft list for the stop point after v sends from there: per version, newest first, its read and its rollback"""
    out = []
    for x in reversed(VERSIONS[:VERSIONS.index(v) + 1]):
        out += [('read', RB_PREREAD[x]), ('apply', ROLLBACK[x])]
    return out + [('read', PREREAD)]


def draft_text(v, base, fb=rd):
    at = SEQ[APPLY[v]]
    kept = [l for l in block_text(fb).split('\n') if l.startswith('#') or (l and int(l.split('|')[0]) <= at)]
    rows = [line(at + 1 + i, k, p, fb) for i, (k, p) in enumerate(draft_rows(v))]
    return (f"# {os.path.basename(DRAFT[v])} (generated by {REL}/gen_4275.py; do not hand-edit). DRAFT: NOT a release list, never armed,\n"
            "# never referenced by RELEASE-LIST.txt. Used only on the coordinator's go, when the newest applied migration is\n"
            f"# {v}: then it is copied over RELEASE-LIST.txt on a branch, committed, and armed from that commit.\n"
            f"# Entries 001-{at} are RELEASE-LIST.txt's, unchanged; from {at + 1} each rollback after its read, newest first; the last is\n"
            f"# the pre-read of entry {SEQ[PREREAD]} again (the state before the first apply is back).\n"
            + base + '\n'.join(kept) + '\n' + '\n'.join(rows) + '\n')


# ------------------------------------------------------------------------------------------------ README section
def readme_section(base, fb=rd):
    rows = '\n'.join(f'| {FIRST + i} | {k} | `{p}` | `{md5(fb(p))}` | {r} |' for i, (k, p, r) in enumerate(ENTRIES))
    a1, a2, a3 = (SEQ[APPLY[v]] for v in VERSIONS)
    pre, mid, post = SEQ[PREREAD], SEQ[MIDREAD], SEQ[POSTREAD]
    f = [SEQ[FINAL[v]] for v in VERSIONS]
    k = [SEQ[KIT_POST[v]] for v in VERSIONS]
    rbs = '\n'.join(f'- `{ROLLBACK[v]}` (md5 `{ROLLBACK_PIN[v]}`), read first: `{os.path.basename(RB_PREREAD[v])}`; stop point after {v}: `{os.path.basename(DRAFT[v])}`' for v in reversed(VERSIONS))
    return f"""{BEGIN_LINE}
## Entries {FIRST}-{LAST}: BACKLOG-4275, migrations {V1}, {V2}, {V3}

Sitting 1, on a new arm. Production starts at ledger {PREV}, {ROWS_BEFORE} rows. `RELEASE-LIST.txt` through entry {LAST} has
md5 `{md5(base + block_text(fb))}`.

| entry | kind | file | md5 | role |
|---|---|---|---|---|
{rows}

### Before entry {FIRST}

1. The coordinator writes the notice row that accepts the red entry 452. `accept 452 --notice <that row>` records it; it sends
   nothing. Without it the sender sends 452 again and deletes the arm. `accept` works only while the list names 452 at the same
   path and md5, for a read whose last attempt was refused.
2. Arm. The first `next` sends **entry 453**, for real, through the sender: it was never sent before. The go names it. It must
   answer ok: the ledger still ends at {PREV} with {ROWS_BEFORE} rows.
3. Then {FIRST} onward, one `next` at a time.

### Preconditions

- **P1.** Armed from a pushed commit; the before-note states its SHA and the list md5; entries 001-453 are develop's.
- **P2.** Each migration file has the md5 of the copy applied on the hosted test database: {', '.join(f'{v} `{MIGRATION_MD5[v]}`' for v in VERSIONS)}. The apply files differ
  from the ones sent there by the marker at the end of line 1 only.
- **P3.** A quiet window, outside minutes 20 to 26 of the hour (the erase job runs at :23): {V3} makes Storage and sign-ins wait.

No portal or desktop deploy has to go first: the two message tools keep their signatures, and released desktops ignore the new keys
of the state answer.

### Locks

| entry | locks, until the apply commits |
|---|---|
| {a1} | ACCESS EXCLUSIVE on `cloud_autosave_settings`, `cloud_release_switches`, `cloud_message_files` |
| {a2} | ACCESS EXCLUSIVE on `cloud_message_files` |
| {a3} | ACCESS EXCLUSIVE on `storage.objects` (every Storage read and write waits); SHARE ROW EXCLUSIVE on `auth.users` (sign-ups and sign-ins wait) |

`lock_timeout` is 3 s for each lock: a lock not free in that time fails the apply and nothing is applied. On the hosted test
database the three applies took 1.43 s, 1.05 s and 1.74 s, network included. **Expected on production for {a3}: 1 to 3 s.**

Production runs PostgreSQL 17.6 (read from the answers of entries 449 and 453 to 465), the hosted test database 17.11: the same major version. No time
or lock figure here depends on the difference.

### What each read guards

- **{pre}** guards the ledger end and row count; {len(live_pins())} function bodies the three pre-checks pin, with owner, mode and settings; every object
  of the three migrations absent; no removed file row that still holds a name, type, size or blob; the storage policy;
  `supautils.policy_grants` naming `storage.objects`; approval page and connections below version 5; row security not forced.
- **{mid}** guards the same for {V3} alone, and that no transaction older than 10 seconds holds a lock on `storage.objects` or
  `auth.users`.
- **{post}** guards the ledger end and row count (+3) and that one transaction wrote each ledger row and that migration's function.
- Reported only, everywhere: plans, feature definitions, plan rows, file rows, blobs and their bytes, bucket objects, settings,
  the switch `files_upload`, connections by notice version, the erase job's live indicator, locks. Compare {post} with {pre}:
  `feature_definitions` +1; `plan_features` + the number of `plans`; `files_upload` false; `file_purges_owed` 0. A difference
  a person can have made meanwhile is reported, not judged.

### Stop conditions

| entry | stops on | then |
|---|---|---|
| 453 | 22P02 or any other error | stop; report |
| {pre} | 22P02 `PREREAD 4275 REFUSED: ...`; or any other error | nothing was applied; report the terms and values |
| {a1}, {a2}, {a3} | P0001 `MIGRATION <version> REFUSED, nothing changed: ...` or `POST-CHECK <version> FAILED: ...`; or any other SQLSTATE | rolled back, that migration is not applied; report |
| {a1}, {a2}, {a3} | 55P03 or 40P01 | rolled back; the arm is kept. Do not run `next`: report. One re-send only on the coordinator's go, after `state` and `resolve <entry> --read <state answer>` |
| {a1}, {a2}, {a3} | result unknown | the lost-answer procedure below |
| {a3} | **ok, but `elapsed_ms` is above {APPLY_STOP_S * 1000}** (see below) | send nothing further, even on ok; delete the arm file; report the time. The migration is applied: no rollback without a go |
| {k[0]}, {k[1]}, {k[2]} | 22P02 `POSTCHECK <version> FAILED: ...`; or any other error | stop; ask the coordinator before any rollback |
| {f[0]}, {f[1]}, {f[2]} | 22P02 `POSTCHECK final-4275f<n> FAILED: ...`; or any other error | stop; report; no rollback |
| {mid} | 22P02 `MIDREAD 4275 REFUSED: ...`; or any other error | {V3} is not sent; report |
| {post} | 22P02 `POSTREAD 4275 REFUSED: ...`; or any other error | stop; report the terms and values |

- The operator reads every answer before the next `next`. No red is reinterpreted during the sitting.
- `elapsed_ms` of {a3} is only in `~/Library/Logs/keepr-prod-apply/release-4272/{a3}.<attempt>.result`; the sender does not print it. After an ok the arm
  stays: when the time is above the limit, delete the arm file, so that no later `next` can send.
- Check the clock (P3) again right before the `next` that sends {a3}, not only at the start.
- A non-empty `report_only` at {f[0]}, {f[1]} or {f[2]} comes back as `ok`; the one line expected there is the service_role grants of
  `submission_checklist_items` (`../backlog-4263-prod/README.md`, F-12b).
- A stop between two applies leaves a working state: the switch `files_upload` is off, so no file can be written or read.
  {V2} without {V3} must not stay when that switch goes on.

### Lost answer on an apply

1. Never re-send it. Do not run `next`; the sender has deleted the arm.
2. `marker-read-4275.sql`, read-only, outside the sender, at least one minute after the send. `ledger_row` true: applied.
   `ledger_row` false and `running` 0: not applied. `running` above 0: not finished; read again later. While a rollback runs, the
   apply row of the same version can count it too: read the rollback row first.
3. Report. On the coordinator's go: a new arm, one `state`, then `resolve <entry> applied --read <state answer>` when the ledger row
   is present. `resolve <entry> not-applied` followed by `next` sends the apply again: only on a separate go.

### Lost answer on a rollback

The reverse of an apply: `ledger_row` **false** and `running` 0 means the rollback **was applied**; `ledger_row` true and `running` 0 means it was
not. `running` above 0: not finished; read again later. Never re-send it. Report.

### Rollback (not list entries)

Newest first, only on the coordinator's go:

{rbs}

Each draft list keeps the entries up to that stop point, then sends each rollback after its read, then the pre-read again. It is
copied over `RELEASE-LIST.txt` on a branch, committed and armed from there; it is never armed as it is. The rollback of {V3} takes
ACCESS EXCLUSIVE on `storage.objects` and on `auth.users`: every sign-in waits until it commits.

They refuse, changing nothing, when a body is not this card's or a later version of this item is in the ledger. {V1}'s also refuses
while a web message wrapper of 20261231100000 exists (that version goes first), once a person changed the attachments setting,
once the switch is on, once a plan row or an organization override of `cloud_file_quota_mb` was edited, or when a file row holds text.
{V3}'s refuses while an attachments purge is owed.

While these three are applied, the rollback of {PREV} refuses (a later version is in the ledger).

### Rehearsal

`harness-4275-card-rehearsal.sql` is one rolled-back call for the hosted test database, never production. Its order, its
expected answer and what it cannot show are in its header; `gen_4275.py judge <saved answer>` reads the answer.

Result: sent once on 2026-12-25 at commit 43bd37381, file md5 `{REHEARSAL_RUN_MD5}`, judged `rehearsal: OK`; 1,913.7 ms in all,
locks held at most 1,746.3 ms (pm_comments row 8f9079aa, accepted in row 8f12844e). The file here is the one that was sent.

### Result

Sent on production on 2026-12-25: entry 453 and entries {FIRST}-{LAST}, all 13 ok. Entry {a3} took 916 ms. The ledger ends at {V3} with
{ROWS_BEFORE + 3} rows (pm_comments row 35e81fb9).
{END_LINE}
"""


def readme_merge(text, section):
    a, b = text.find(BEGIN_LINE), text.find(END_LINE)
    return text.rstrip('\n') + '\n\n' + section if a < 0 else text[:a] + section + text[b + len(END_LINE) + 1:]


# ------------------------------------------------------------------------------------------------ checks
def no_marker(v, b):
    nl = b.index(b'\n')
    suffix = f' marker: pre4275{TAG[v]}'.encode()
    return b[:nl - len(suffix)] + b[nl:] if b[:nl].endswith(suffix) else None


def pin_problems(fb=rd):
    bad = []
    for v in VERSIONS:
        b, mig = fb(APPLY[v]), fb(g76.mig_path(v))
        if md5(mig) != MIGRATION_MD5[v]:
            bad.append(f'migration {v}: md5 {md5(mig)} is not the applied copy {MIGRATION_MD5[v]}')
        if mig not in b:
            bad.append(f'{APPLY[v]}: does not hold the migration byte for byte')
        plain = no_marker(v, b)
        if plain is None:
            bad.append(f'{APPLY[v]}: line 1 has no marker pre4275{TAG[v]}')
        elif (md5(b), md5(plain)) != APPLY_PIN[v]:
            bad.append(f'{APPLY[v]}: md5 {md5(b)}, without the marker {md5(plain)}, is not the pinned pair')
        if md5(fb(ROLLBACK[v])) != ROLLBACK_PIN[v]:
            bad.append(f'{ROLLBACK[v]}: md5 {md5(fb(ROLLBACK[v]))} is not the pinned {ROLLBACK_PIN[v]}')
    guard = fb(ROLLBACK[V1]).decode().split('SET ROLE')[0]
    if not re.search(r"p\.proname IN \('web_list_deal_messages', 'web_get_message'\)\) THEN[^\n]*\n    bad := bad \|\| ", guard):
        bad.append(f'{ROLLBACK[V1]}: does not refuse while the web message wrappers exist')
    return bad


def list_problems(list_text, fb=rd):
    bad = []
    base, blk, _ = split_list(list_text)
    if md5(base) != BASE_MD5:
        bad.append('RELEASE-LIST.txt: entries 001-453 are not byte for byte the list on develop')
    if not blk:
        return bad + [f'RELEASE-LIST.txt: no {FIRST}-{LAST} block']
    if blk != block_text(fb):
        bad.append(f'RELEASE-LIST.txt: entries {FIRST}-{LAST} differ from what gen_4275.py makes')
    return bad + [f'RELEASE-LIST.txt: {p} must never be listed' for p in NEVER if f'|{p}|' in list_text]


def static_problems():
    bad = []
    for p, t in sql_files().items():
        if not os.path.exists(os.path.join(REPO, p)) or rt(p) != t:
            bad.append(f'{p} differs from what gen_4275.py writes')
    base = split_list(rt(LIST_PATH))[0]
    for v in VERSIONS:
        if not os.path.exists(os.path.join(REPO, DRAFT[v])) or rt(DRAFT[v]) != draft_text(v, base):
            bad.append(f'{DRAFT[v]} differs from what gen_4275.py writes')
    readme = rt(README_PATH)
    a, b = readme.find(BEGIN_LINE), readme.find(END_LINE)
    if a < 0 or readme[a:b + len(END_LINE) + 1] != readme_section(base):
        bad.append('README.md: the gen_4275 section differs from what gen_4275.py makes')
    # every pin is the body the latest earlier migration writes; three of them are this card's own
    if len(live_pins()) != 11 or [(s, w) for _, s, _, w in in_card_pins()] != [
            ('public._cloud_message_file_text_clear()', V1), ('public._cloud_files_gate(uuid,uuid)', V2), ('public._cloud_files_quota(uuid,text,bigint)', V2)]:
        bad.append('the pins readable before the first apply are not 11, or the three written by this card are others')
    # the terms name every object the pre-checks require absent, and the pre-check's policy patterns
    for v in VERSIONS:
        b = pre_block(v)
        if sorted(re.findall(r"to_regprocedure\('([^']+)'\) IS NOT NULL", b)) != sorted(NEW_FNS[v]):
            bad.append(f'{v}: the functions its pre-check requires absent are not the ones the reads name')
        for c in NEW_CONS.get(v, []):
            if f"'{c}'" not in b:
                bad.append(f'{v}: constraint {c} is not in its pre-check')
    if sorted(set(re.findall(r"to_regclass\('public\.(\w+)'\) AND a\.attname = '(\w+)'", pre_block(V1)))) != sorted(NEW_COLS):
        bad.append(f'{V1}: the columns its pre-check requires absent are not the ones the pre-read names')
    likes = re.findall(r"(NOT )?LIKE '%((?:[^']|'')*)%'", pre_block(V3))
    if [x.replace('\\', '').replace("''", "'") for n, x in likes if not n] != POLICY_HAS or [x.replace('\\', '') for n, x in likes if n] != [POLICY_HAS_NOT]:
        bad.append(f'{V3}: the policy patterns of its pre-check are not the ones the reads look for')
    if md5(rd(REHEARSAL)) != REHEARSAL_RUN_MD5:
        bad.append(f'{REHEARSAL}: not the file that was sent and judged; the README states its result')
    for v in VERSIONS:                       # the witness is written by v and by no later migration of the card
        w = g76.fname(WITNESS[v])
        if [x for x in VERSIONS if f'CREATE OR REPLACE FUNCTION public.{w}(' in rt(g76.mig_path(x))] != [v]:
            bad.append(f'{v}: {w} is not written by it alone')
        t = rt(FINAL[v])
        if f'-- State after every lane migration through {v} ' not in t or max(re.findall(r"^\s*\('(\d{14})'\)", t, re.M)) != v or f"('{PREV}')" not in t:
            bad.append(f'{FINAL[v]}: not the state through {v} on a base holding {PREV}')
    return bad


def check():
    bad = pin_problems()                       # first: the files below are made from the pinned ones
    bad = bad or static_problems() + list_problems(rt(LIST_PATH))
    print('\n'.join(bad) if bad else f'BACKLOG-4275 card: entries {FIRST}-{LAST}, the reads, the rehearsal call, the three draft lists and the README section match; list md5 {md5(rd(LIST_PATH))}')
    return 1 if bad else 0


def put(rel, text):
    with open(os.path.join(REPO, rel), 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(text)
    print('wrote', rel, md5(text))


def write(with_list=False):
    base, _, tail = split_list(rt(LIST_PATH))
    bad = pin_problems() + ([] if md5(base) == BASE_MD5 else ['entries 001-453 are not the list on develop'])
    if bad:
        sys.exit('write REFUSED: ' + ' | '.join(bad))
    for p, t in sql_files().items():
        put(p, t)
    if with_list:
        put(LIST_PATH, base + block_text() + tail)
    for v in VERSIONS:
        put(DRAFT[v], draft_text(v, base))
    put(README_PATH, readme_merge(rt(README_PATH), readme_section(base)))
    return check() if with_list else 0


# ------------------------------------------------------------------------------------------------ selftest
def to_sqlite(sql):
    """the guard part of a raising read (the CTEs through bad), as SQLite text"""
    guard = sql[sql.index('WITH\n'):sql.index(',\nrep(v) AS (')]
    parts = re.split(r"('(?:[^']|'')*')", guard)
    for i in range(0, len(parts), 2):
        t = re.sub(r'\b(?:pg_catalog|public|supabase_migrations)\.', '', parts[i])
        t = re.sub(r'::\w+', '', t)
        parts[i] = re.sub(r'extract\(epoch FROM \(now\(\) - a\.xact_start\)\)', 'a.age_s', t)
    return ''.join(parts) + '\nSELECT d FROM bad ORDER BY d'


SCHEMA = {'schema_migrations': 'version, xmin', 'pg_proc': 'oid, prosrc, proowner, prosecdef, provolatile, proconfig, proname, pronamespace, xmin', 'pg_namespace': 'oid, nspname',
          'pg_attribute': 'attrelid, attname, attisdropped', 'pg_constraint': 'conrelid, conname', 'pg_trigger': 'tgrelid, tgname', 'pg_class': 'oid, relforcerowsecurity',
          'pg_policies': 'schemaname, tablename, policyname, cmd, roles, with_check', 'feature_definitions': 'id, key', 'plan_features': 'feature_id, value, enabled',
          'organization_plans': 'feature_overrides', 'cloud_message_files': 'removed_at, filename, mime_type, size_bytes, blob_id, text_content, text_state',
          'mcp_settings': 'id, notice_version', 'mcp_connections': 'notice_version', 'cloud_autosave_settings': 'files_enabled, files_changed_at',
          'cloud_release_switches': 'files_upload', 'cloud_file_purges': 'owner_user_id', 'pg_locks': 'pid, relation, granted', 'pg_stat_activity': 'pid, age_s'}


def run_guard(sql, st):
    db = sqlite3.connect(':memory:')
    for name, n, f in (('md5', 1, lambda x: x), ('to_regclass', 1, lambda x: x), ('to_regprocedure', 1, lambda x: x), ('pg_get_userbyid', 1, lambda x: x),
                       ('array_to_string', 2, lambda a, b: a), ('strpos', 2, lambda a, b: None if a is None or b is None else a.find(b) + 1),
                       ('current_setting', 2, lambda a, b: st['grants']), ('pg_backend_pid', 0, lambda: 1)):
        db.create_function(name, n, f)
    for t, cols in SCHEMA.items():
        db.execute(f'CREATE TABLE {t} ({cols})')
        rows = st.get(t, [])
        if rows:
            db.executemany(f'INSERT INTO {t} VALUES ({",".join("?" * len(rows[0]))})', rows)
    return [r[0] for r in db.execute(to_sqlite(sql))]


def proc(sig, facts, xmin=300):
    m, owner, mode, vol, conf = facts.split(' ')
    return (sig, m, owner, int(mode == 'definer'), vol, conf, g76.fname(sig), 'ns', xmin)


def planted():
    """clean model states: before the card, before the third apply, after the card, and one per rollback read"""
    ledger = [(f'2025{i:010d}', 10) for i in range(ROWS_BEFORE - 1)] + [(PREV, 400)]
    old_wc = "((bucket_id = 'cloud-deal-files'::text) AND split_part(...) AND cloud_autosave_entitled() AND b.uploaded_at IS NULL AND b.purge_requested_at IS NULL)"
    pre = {'schema_migrations': ledger, 'pg_proc': [proc(s, w) for s, w in live_pins()], 'pg_namespace': [('ns', 'public')], 'grants': '{"postgres":["storage.objects"]}',
           'pg_attribute': [('public.cloud_message_files', 'filename', 0)], 'pg_policies': [('storage', 'objects', POLICY, 'INSERT', '{authenticated}', old_wc)],
           'pg_class': [('public.mcp_connections', 0)], 'mcp_settings': [(1, 4)], 'mcp_connections': [(4,), (2,)], 'feature_definitions': [(1, 'ai_team_tools')],
           'cloud_message_files': [(None, 'a.pdf', None, None, None, None, 'none'), ('t', None, None, None, None, None, 'none')], 'pg_stat_activity': [(2, 0)],
           'cloud_autosave_settings': [(1, None)], 'cloud_release_switches': [(0,)], 'plan_features': [(1, 'true', 1)], 'organization_plans': [('{"broker_reports": {}}',)]}
    mid = dict(pre, schema_migrations=ledger + [(V1, 500), (V2, 600)], pg_proc=[proc(s, w) for s, w in pins(V3)])
    after = {V1: ledger + [(V1, 500)], V2: ledger + [(V1, 500), (V2, 600)], V3: ledger + [(V1, 500), (V2, 600), (V3, 700)]}
    post = dict(pre, schema_migrations=after[V3], pg_proc=[proc(WITNESS[v], 'x postgres definer v c', n) for v, n in zip(VERSIONS, (500, 600, 700))])
    rb = {v: dict(pre, schema_migrations=after[v], pg_proc=[proc(s, f'{m} postgres definer v c') for s, m in rb_pins(v)],
                  feature_definitions=[(1, 'ai_team_tools'), (2, 'cloud_file_quota_mb')], plan_features=[(1, 'true', 1), (2, '5120', 1)]) for v in VERSIONS}
    return pre, mid, post, rb


def guard_cases():
    pre, mid, post, rb = planted()
    P, M, Q = rt(PREREAD), rt(MIDREAD), rt(POSTREAD)
    add = lambda st, t, *rows: dict(st, **{t: st.get(t, []) + list(rows)})
    swap = lambda st, i, f: dict(st, pg_proc=[tuple(f if j == i else c for j, c in enumerate(r)) if n == 0 else r for n, r in enumerate(st['pg_proc'])])
    policy = lambda st, wc: dict(st, pg_policies=[st['pg_policies'][0][:5] + (wc,)])
    wc = pre['pg_policies'][0][5]
    first, midfirst = live_pins()[0][0], pins(V3)[0][0]
    # (name, sql, state, the only refusal expected ('' = accepted))
    cs = [('pre-read: before the card', P, pre, ''),
          ('pre-read: ledger already at the first version', P, dict(pre, schema_migrations=pre['schema_migrations'][:-1] + [(V1, 500)]), f'ledger ends at {PREV}'),
          ('pre-read: one ledger row too few', P, dict(pre, schema_migrations=pre['schema_migrations'][1:]), f'ledger has {ROWS_BEFORE} rows'),
          ('pre-read: a body changed', P, swap(pre, 1, 'f' * 32), f'body {first} is '), ('pre-read: an owner changed', P, swap(pre, 2, 'postgres'), f'body {first} is '),
          ('pre-read: a definer made invoker', P, swap(pre, 3, 0), f'body {first} is '), ('pre-read: a volatility changed', P, swap(pre, 4, 'i'), f'body {first} is '),
          ('pre-read: a search_path changed', P, swap(pre, 5, 'search_path=public'), f'body {first} is '),
          ('pre-read: a pinned function missing', P, dict(pre, pg_proc=pre['pg_proc'][1:]), f'body {first} is missing'),
          ('pre-read: the trigger present', P, add(pre, 'pg_trigger', ('public.cloud_message_files', 'cloud_message_files_text_clear')), NO_TRIGGER[0]),
          ('pre-read: the plan key present', P, add(pre, 'feature_definitions', (9, 'cloud_file_quota_mb')), NO_KEY[0]),
          ('pre-read: the purge table present', P, add(pre, 'pg_class', ('public.cloud_file_purges', 0)), NO_TABLE[0]),
          ('pre-read: row security forced', P, add(pre, 'pg_class', ('public.cloud_release_switches', 1)), FORCE_TERM[0]),
          ('pre-read: policy_grants not set', P, dict(pre, grants=None), GRANTS_TERM[0]), ('pre-read: policy_grants without storage', P, dict(pre, grants='{"postgres":["auth.users"]}'), GRANTS_TERM[0]),
          ('pre-read: approval page 5', P, dict(pre, mcp_settings=[(1, 5)]), PAGE_TERM[0]), ('pre-read: no settings row', P, dict(pre, mcp_settings=[]), PAGE_TERM[0]),
          ('pre-read: a connection at page 5', P, add(pre, 'mcp_connections', (5,)), PAGE_TERM[0]),
          ('pre-read: the policy missing', P, dict(pre, pg_policies=[]), POLICY_TERM[0]), ('pre-read: the policy already new', P, policy(pre, wc + ' _cloud_files_upload_open('), POLICY_TERM[0])]
    cs += [(f'pre-read: the policy without {n}', P, policy(pre, wc.replace(n, '')), POLICY_TERM[0]) for n in POLICY_HAS]
    cs += [(f'pre-read: a removed row with column {i}', P, add(pre, 'cloud_message_files', tuple('t' if j == 0 else 'x' if j == i else None for j in range(7))), REMOVED_ROWS[0]) for i in (1, 2, 3, 4)]
    cs += [(f'pre-read: {t}.{c} present', P, add(pre, 'pg_attribute', (f'public.{t}', c, 0)), f'public.{t}.{c} absent') for t, c in NEW_COLS]
    cs += [(f'pre-read: {c} present', P, add(pre, 'pg_constraint', ('public.cloud_message_files', c)), f'constraint {c} absent') for v in (V1, V2) for c in NEW_CONS[v]]
    cs += [(f'pre-read: {s} present', P, add(pre, 'pg_proc', proc(s, 'x postgres definer v c')), f'{s} absent') for v in VERSIONS for s in NEW_FNS[v]]
    lock = lambda st, rel, age: dict(st, pg_locks=[(7, rel, 1)], pg_stat_activity=[(7, age)])
    cs += [('mid-read: before the third apply', M, mid, ''), ('mid-read: ledger one short', M, dict(mid, schema_migrations=pre['schema_migrations'] + [(V1, 500)] + [('20250101999999', 1)]), f'ledger ends at {V2}'),
           ('mid-read: a ledger row too many', M, add(mid, 'schema_migrations', ('20250101999999', 1)), f'ledger has {ROWS_BEFORE + 2} rows'),
           ('mid-read: a body changed', M, swap(mid, 1, 'f' * 32), f'body {midfirst} is '), ('mid-read: the purge table present', M, add(mid, 'pg_class', ('public.cloud_file_purges', 0)), NO_TABLE[0]),
           ('mid-read: the policy changed', M, policy(mid, wc.replace('b.uploaded_at IS NULL', '')), POLICY_TERM[0]), ('mid-read: policy_grants not set', M, dict(mid, grants=None), GRANTS_TERM[0]),
           ('mid-read: a short lock on storage.objects', M, lock(mid, 'storage.objects', 1), ''), ('mid-read: an old lock on another table', M, lock(mid, 'public.users', 60), ''),
           ('mid-read: an old lock on storage.objects', M, lock(mid, 'storage.objects', 60), OLD_LOCK_TERM[0]), ('mid-read: an old lock on auth.users', M, lock(mid, 'auth.users', 11), OLD_LOCK_TERM[0])]
    cs += [(f'mid-read: {s} present', M, add(mid, 'pg_proc', proc(s, 'x postgres definer v c')), f'{s} absent') for s in NEW_FNS[V3]]
    cs += [('post-read: after the card', Q, post, ''), ('post-read: a later version', Q, dict(post, schema_migrations=post['schema_migrations'][1:] + [('20261222100000', 800)]), f'ledger ends at {V3}'),
           ('post-read: one ledger row too few', Q, dict(post, schema_migrations=post['schema_migrations'][1:]), f'ledger has {ROWS_BEFORE + 3} rows')]
    for i, v in enumerate(VERSIONS):
        cs.append((f'post-read: the ledger row of {v} written again', Q, dict(post, schema_migrations=[(a, 900 if a == v else x) for a, x in post['schema_migrations']]), same_tx(v)[0]))
        cs.append((f'post-read: the witness of {v} missing', Q, dict(post, pg_proc=[r for j, r in enumerate(post['pg_proc']) if j != i]), same_tx(v)[0]))
        R, st = rt(RB_PREREAD[v]), rb[v]
        cs += [(f'rollback read {TAG[v]}: nothing in the way', R, st, ''), (f'rollback read {TAG[v]}: a later version', R, add(st, 'schema_migrations', ('20261222100000', 800)), f'ledger ends at {v}'),
               (f'rollback read {TAG[v]}: a body changed', R, swap(st, 1, 'f' * 32), f'body {rb_pins(v)[0][0]} is '),
               (f'rollback read {TAG[v]}: a web wrapper', R, add(st, 'pg_proc', proc('public.web_get_message(text,integer)', 'x postgres definer v c')), RB_TERMS[V1][0][0]),
               (f'rollback read {TAG[v]}: a row with text', R, add(st, 'cloud_message_files', (None, 'a', None, None, None, 'x', 'none')), RB_TERMS[V1][1][0]),
               (f'rollback read {TAG[v]}: a row with a text state', R, add(st, 'cloud_message_files', (None, 'a', None, None, None, None, 'empty')), RB_TERMS[V1][1][0]),
               (f'rollback read {TAG[v]}: attachments turned off', R, add(st, 'cloud_autosave_settings', (0, None)), RB_TERMS[V1][2][0]),
               (f'rollback read {TAG[v]}: attachments turned off and on', R, add(st, 'cloud_autosave_settings', (1, 't')), RB_TERMS[V1][2][0]),
               (f'rollback read {TAG[v]}: the switch on', R, dict(st, cloud_release_switches=[(1,)]), RB_TERMS[V1][3][0]),
               (f'rollback read {TAG[v]}: a quota edited', R, add(st, 'plan_features', (2, '100', 1)), RB_TERMS[V1][4][0]),
               (f'rollback read {TAG[v]}: a quota override', R, add(st, 'organization_plans', ('{"cloud_file_quota_mb": {"value": "1"}}',)), RB_TERMS[V1][5][0])]
    cs.append(('rollback read f3: a purge owed', rt(RB_PREREAD[V3]), dict(rb[V3], cloud_file_purges=[('u',)]), RB_TERMS[V3][0][0]))
    return cs


def selftest(green_ok=False):
    import harness_4275card as H
    H.bind(sys.modules[__name__])
    base = split_list(rt(LIST_PATH))[0]
    blk = block_text()
    ls = blk.split('\n')
    flip = lambda path: (lambda p: rd(p)[:900] + b'~' + rd(p)[901:] if p == path else rd(p))
    unmark = lambda p: rd(p).replace(b' marker: pre4275f2\n', b'\n', 1) if p == APPLY[V2] else rd(p)
    unguard = lambda p: re.sub(rb"  IF EXISTS \(SELECT 1 FROM pg_catalog\.pg_proc p WHERE p\.pronamespace.*?  END IF;\n", b'', rd(p), count=1, flags=re.S) if p == ROLLBACK[V1] else rd(p)
    assert unmark(APPLY[V2]) != rd(APPLY[V2]) and unguard(ROLLBACK[V1]) != rd(ROLLBACK[V1])
    entry100 = next(l for l in base.split('\n') if l.startswith('100|'))
    cases = [('list: as made', lambda: list_problems(base + blk), ''),
             ('list: two applies swapped', lambda: list_problems(base + '\n'.join(ls[:3] + [ls[6]] + ls[4:6] + [ls[3]] + ls[7:])), f'entries {FIRST}-{LAST} differ'),
             ('list: entry 100 dropped', lambda: list_problems((base + blk).replace(entry100 + '\n', '')), '001-453'),
             ('list: an entry of this card before 454', lambda: list_problems(base.replace('453|', ls[3].replace('455|', '453|') + '\n454|') + blk), '001-453'),
             ('list: the block missing', lambda: list_problems(base), f'no {FIRST}-{LAST} block'),
             ('list: a rollback listed', lambda: list_problems(base + blk + line(LAST + 1, 'apply', ROLLBACK[V3]) + '\n'), 'must never be listed'),
             ('list: the rehearsal listed', lambda: list_problems(base + blk + line(LAST + 1, 'read', REHEARSAL) + '\n'), 'must never be listed'),
             ('list: one byte of an apply changed after the list was made', lambda: list_problems(base + blk, flip(APPLY[V1])), f'entries {FIRST}-{LAST} differ'),
             ('list: a later block with its own header', lambda: list_problems(base + blk + '# Entries 466-466 (x): another block.\n466|read|x.sql|' + '0' * 32 + '|1\n'), ''),
             ('pins: as written', pin_problems, ''), ('pins: a marker missing', lambda: pin_problems(unmark), 'line 1 has no marker'),
             ('pins: the web wrapper guard missing', lambda: pin_problems(unguard), 'does not refuse while the web message wrappers exist')]
    cases += [(f'one byte changed: {p}', (lambda q: lambda: pin_problems(flip(q)))(p), 'is not the pinned') for p in (*APPLY.values(), *ROLLBACK.values())]
    guards = guard_cases()
    cases += [(n, (lambda s, x: lambda: run_guard(s, x))(sql, st), want) for n, sql, st, want in guards]
    wrong = 0
    exact = {n for n, *_ in guards}
    for i, (name, f, need) in enumerate(cases):
        if green_ok and i == 1:
            need = ''                 # negative control: a refused case declared acceptable must make the selftest fail
        got = f()
        good = not got if not need else (len(got) == 1 and got[0].startswith(need) if name in exact else any(need in g for g in got))
        wrong += not good
        if not good or name not in exact:
            print('ok   ' if good else 'WRONG', name, '->', 'refused: ' + ' | '.join(got)[:170] if got else 'accepted')
    # every term is needed: with its own line made true, the cases that only it refuses are accepted
    n = 0
    for path, terms in ((PREREAD, pre_terms()), (MIDREAD, mid_terms()), (POSTREAD, post_terms()), *((RB_PREREAD[v], rb_terms(v)) for v in VERSIONS)):
        text = rt(path)
        for k, e in terms:
            row = f"    ({sql_lit(k)}, {e})"
            assert text.count(row) == 1, k
            mutant = text.replace(row, f"    ({sql_lit(k)}, 1)")
            mine = [st for _, sql, st, want in guards if sql == text and want == k]
            if not mine or any(run_guard(mutant, st) for st in mine):
                wrong += 1
                print('WRONG', f'{path}: term {k!r} neutralised, still refused or no case for it')
            n += 1
    wrong += H.selftest()
    print(f'{len(guards)} guard cases on planted rows; terms neutralised one at a time: {n}')
    print(f'selftest: {"OK" if not wrong else f"{wrong} WRONG"} ({len(cases)} cases)')
    return 1 if wrong else 0


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'write'
    if cmd in ('write', 'write-list'):
        return write(cmd == 'write-list')
    if cmd == 'check':
        return check()
    if cmd == 'selftest':
        return selftest(green_ok=len(argv) > 2 and argv[2] == '--control-green-ok')
    if cmd == 'judge' and len(argv) == 3:
        import harness_4275card as H
        H.bind(sys.modules[__name__])
        bad = H.judge(open(argv[2], encoding='utf-8').read())
        print('\n'.join(bad) if bad else 'rehearsal: OK (every step as expected, every mutation red where named)')
        return 1 if bad else 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
