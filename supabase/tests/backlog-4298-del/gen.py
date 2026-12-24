#!/usr/bin/env python3
"""BACKLOG-4298: writes pins-read.sql, preread.sql, apply.sql, postread.sql, vacuum-read.sql, vacuum-analyze-*.sql and REMOVAL-LIST.txt from pins.json.

  python3 -I gen.py write           write the files of this folder
  python3 -I gen.py check           exit 1 when a file differs from what this script renders or the list block is off; 2 when a TODO-PIN is left
  python3 -I gen.py fill-pins FILE  fill pins.json from the saved answer of pins-read.sql; writes nothing on any mismatch
  python3 -I gen.py write-list      put entries 449-452 after entry 448 of RELEASE-LIST.txt; 001-448 stay byte for byte
  python3 -I gen.py selftest        planted faults in the answer and in the list; --control-green-ok must make it fail

A pin that is null in pins.json is a TODO-PIN: preread.sql reports the value it finds, apply.sql refuses to run.
"""
import copy, hashlib, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
REL = 'supabase/tests/backlog-4298-del'
PROBE = 'supabase/tests/backlog-4272-release/probe-session.sql'
LIST_PATH = os.path.join(HERE, '..', 'backlog-4272-release', 'RELEASE-LIST.txt')
BASE_MD5 = '199e89ae4f6968222023584963d270c7'  # RELEASE-LIST.txt through entry 448, as armed on 2026-12-24
FIRST = 449
QUIET_MINUTES = 10
APPLY_TIMEOUT = '150s'

# table, class, source of one owner id per row. del: the function deletes the account's rows; keep: stays; tally: deleted,
# but the rows of other accounts can change at any moment, so only this transaction's own row counts are compared.
TABLES = [
    ('cloud_deals', 'del', 'SELECT owner_user_id FROM public.cloud_deals'),
    ('cloud_deal_parties', 'del', 'SELECT owner_user_id FROM public.cloud_deal_parties'),
    ('cloud_deal_checklists', 'del', 'SELECT owner_user_id FROM public.cloud_deal_checklists'),
    ('cloud_deal_checklist_items', 'del', 'SELECT owner_user_id FROM public.cloud_deal_checklist_items'),
    ('cloud_deal_messages', 'del', 'SELECT owner_user_id FROM public.cloud_deal_messages'),
    ('cloud_deal_files', 'del', 'SELECT owner_user_id FROM public.cloud_deal_files'),
    ('cloud_messages', 'del', 'SELECT owner_user_id FROM public.cloud_messages'),
    ('cloud_message_links', 'del', 'SELECT owner_user_id FROM public.cloud_message_links'),
    ('cloud_message_files', 'del', 'SELECT owner_user_id FROM public.cloud_message_files'),
    ('cloud_todo_history', 'del', 'SELECT owner_user_id FROM public.cloud_todo_history'),
    ('cloud_todo_ops', 'del', 'SELECT owner_user_id FROM public.cloud_todo_ops'),
    ('cloud_removed_installs', 'del', 'SELECT owner_user_id FROM public.cloud_removed_installs'),
    ('cloud_todo_feed_head', 'del', 'SELECT owner_user_id FROM public.cloud_todo_feed_head'),
    ('cloud_off_purges', 'del', 'SELECT owner_user_id FROM public.cloud_off_purges'),
    ('mcp_connections', 'del', 'SELECT user_id FROM public.mcp_connections'),
    ('mcp_authorization_requests', 'tally', 'SELECT claimed_by FROM public.mcp_authorization_requests'),
    ('mcp_tokens', 'tally', 'SELECT c.user_id FROM public.mcp_tokens x JOIN public.mcp_connections c ON c.id = x.connection_id'),
    ('mcp_authorization_codes', 'tally', 'SELECT c.user_id FROM public.mcp_authorization_codes x JOIN public.mcp_connections c ON c.id = x.connection_id'),
    ('cloud_blobs', 'keep', 'SELECT owner_user_id FROM public.cloud_blobs'),
    ('cloud_autosave_settings', 'keep', 'SELECT user_id FROM public.cloud_autosave_settings'),
    ('transaction_submissions', 'keep', 'SELECT submitted_by FROM public.transaction_submissions'),
    ('submission_messages', 'keep', 'SELECT s.submitted_by FROM public.submission_messages x JOIN public.transaction_submissions s ON s.id = x.submission_id'),
    ('submission_attachments', 'keep', 'SELECT s.submitted_by FROM public.submission_attachments x JOIN public.transaction_submissions s ON s.id = x.submission_id'),
    ('internal_roles', 'keep', 'SELECT user_id FROM public.internal_roles'),
]


def q(s):
    return "'" + s.replace("'", "''") + "'"


def tables_values(pins):
    rows = []
    for name, cls, src in TABLES:
        c = pins['target_counts']
        want = 'NULL::bigint' if c.get(name) is None else f'{c[name]}::bigint'
        todo = 'true' if name in c and c[name] is None else 'false'
        mark = '  -- TODO-PIN' if todo == 'true' else ''
        rows.append((f"    ({q(name)}, {q(cls)}, {want}, {todo}, {q(src)})", mark))
    return '\n'.join(r + (',' if i < len(rows) - 1 else '') + m for i, (r, m) in enumerate(rows))


def fn_values(pins):
    items = list(pins['function_md5'].items())
    out = []
    for i, (sig, m) in enumerate(items):
        exp = pins['expected_from_main'].get(sig)
        line = f"    ({q(sig)}, {q(m) if m else 'NULL::text'}, {q(exp) if exp else 'NULL::text'})" + (',' if i < len(items) - 1 else '')
        out.append(line + ('' if m else '  -- TODO-PIN'))
    return '\n'.join(out)


# The one account: exactly one user holds exactly the pinned deals, messages and links, and that user has Keepr Cloud on
# and holds an internal_roles row. Never prints an id.
def pick(pins):
    c = pins['target_counts']
    return f"""  SELECT coalesce(array_agg(d.o), '{{}}') INTO by_counts
    FROM (SELECT owner_user_id AS o, count(*) AS n FROM public.cloud_deals GROUP BY 1) d
    JOIN (SELECT owner_user_id AS o, count(*) AS n FROM public.cloud_messages GROUP BY 1) m ON m.o = d.o
    JOIN (SELECT owner_user_id AS o, count(*) AS n FROM public.cloud_message_links GROUP BY 1) l ON l.o = d.o
   WHERE d.n = {c['cloud_deals']} AND m.n = {c['cloud_messages']} AND l.n = {c['cloud_message_links']};
  SELECT coalesce(array_agg(u.o), '{{}}') INTO by_rule
    FROM unnest(by_counts) u(o)
   WHERE EXISTS (SELECT 1 FROM public.cloud_autosave_settings s WHERE s.user_id = u.o AND s.enabled)
     AND EXISTS (SELECT 1 FROM public.internal_roles r WHERE r.user_id = u.o);
"""


FN_CHECK = """  FOR f IN SELECT * FROM (VALUES
{fns}
    ) v(sig, want, from_main) LOOP
    SELECT md5(p.prosrc) INTO got FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(f.sig);
    IF f.want IS NULL THEN
      todo := todo || jsonb_build_object(f.sig, jsonb_build_object('found', got, 'equals_main', CASE WHEN f.from_main IS NOT NULL THEN got IS NOT DISTINCT FROM f.from_main END));
    ELSIF got IS DISTINCT FROM f.want THEN
      bad := bad || (f.sig || ' body is ' || coalesce(got, 'missing'));
    END IF;
  END LOOP;
"""

HEAD = '-- {name}  (generated by supabase/tests/backlog-4298-del/gen.py from pins.json; do not hand-edit)\n'


# shared by pins-read.sql and preread.sql
FN_CTE = 'fn AS (SELECT p.*, (SELECT md5(x.prosrc) FROM pg_catalog.pg_proc x WHERE x.oid = pg_catalog.to_regprocedure(p.sig)) AS got FROM pin p),'
T_CTE = 't AS (SELECT r.o FROM by_rule r WHERE (SELECT count(*) FROM by_counts) = 1),'


def preread(pins):
    c = pins['target_counts']
    del_tables = ', '.join(f"to_regclass('public.{n}')" for n, k, _ in TABLES if k != 'keep')
    return HEAD.format(name='preread.sql') + f"""-- BACKLOG-4298 cloud copy removal: the read before apply.sql; read-only. Prints counts only, never an id. One SELECT.
-- Raises (the sender then stops) unless: every pinned function body matches; exactly one account matches the rule in
-- README.md; every pinned count of that account matches; no trigger fires on DELETE on a table the function deletes from;
-- the erase job is not live; the database is quiet (no cloud write in the last {QUIET_MINUTES} minutes, no active API request, no idle
-- transaction, no waiting lock, no vacuum or DDL lock on a cloud_ or mcp_ table). A refusal reads:
--   invalid input syntax for type integer: "PREREAD 4298 REFUSED: <term> | ..."
-- A TODO-PIN does not raise here: the answer lists the value found under todo. apply.sql refuses while one is left.
WITH
pin(sig, want, from_main) AS (VALUES
{fn_values(pins)}
    ),
{FN_CTE}
by_counts AS MATERIALIZED (
{pick_counts(pins)}),
by_rule AS MATERIALIZED (
{PICK_RULE}),
{T_CTE}
cnt AS (
{union_counts(pins)}),
last AS (SELECT greatest((SELECT max(x.updated_at) FROM public.cloud_deals x), (SELECT max(x.updated_at) FROM public.cloud_messages x),
                         (SELECT max(x.updated_at) FROM public.cloud_message_links x), (SELECT max(x.applied_at) FROM public.cloud_todo_ops x)) AS at),
quiet AS (SELECT
    (SELECT count(*) FROM pg_catalog.pg_stat_activity a WHERE a.usename = 'authenticator' AND a.state = 'active') AS api_active,
    (SELECT count(*) FROM pg_catalog.pg_stat_activity a WHERE a.state LIKE 'idle in transaction%') AS idle_tx,
    (SELECT count(*) FROM pg_catalog.pg_locks k WHERE NOT k.granted) AS waiting,
    (SELECT count(*) FROM pg_catalog.pg_locks k JOIN pg_catalog.pg_class c ON c.oid = k.relation
      WHERE k.mode IN ('ShareUpdateExclusiveLock', 'ShareLock', 'ShareRowExclusiveLock', 'ExclusiveLock', 'AccessExclusiveLock')
        AND c.relnamespace = 'public'::regnamespace AND (c.relname LIKE 'cloud\\_%' OR c.relname LIKE 'mcp\\_%')) AS vacuum_or_ddl),
bad(o, term) AS (
  SELECT 1, 'accounts with exactly the pinned counts: ' || (SELECT count(*) FROM by_counts) || ', of them with Keepr Cloud on and an internal role: '
         || (SELECT count(*) FROM by_rule) || ', accounts with Keepr Cloud on: ' || (SELECT count(*) FROM public.cloud_autosave_settings s WHERE s.enabled)
   WHERE NOT EXISTS (SELECT 1 FROM t)
  UNION ALL SELECT 2, f.sig || ' body is ' || coalesce(f.got, 'missing') FROM fn f WHERE f.want IS NOT NULL AND f.got IS DISTINCT FROM f.want
  UNION ALL SELECT 3, c.tbl || ': the account has ' || c.account || ' rows, pinned ' || c.want FROM cnt c WHERE EXISTS (SELECT 1 FROM t) AND c.want IS NOT NULL AND c.account <> c.want
  UNION ALL SELECT 4, 'a trigger fires on DELETE: ' || g.tgname FROM pg_catalog.pg_trigger g WHERE NOT g.tgisinternal AND (g.tgtype & 8) = 8
     AND g.tgrelid IN ({del_tables})
  UNION ALL SELECT 5, 'the erase job is live: messages could be left to it' WHERE public._cloud_erase_job_live()
  UNION ALL SELECT 6, 'a cloud write in the last {QUIET_MINUTES} minutes' FROM last l WHERE l.at > pg_catalog.now() - interval '{QUIET_MINUTES} minutes'
  UNION ALL SELECT 7, 'not quiet: ' || to_jsonb(z)::text FROM quiet z WHERE z.api_active + z.idle_tx + z.waiting + z.vacuum_or_ddl > 0)
SELECT CASE WHEN EXISTS (SELECT 1 FROM bad) THEN ('PREREAD 4298 REFUSED: ' || (SELECT string_agg(b.term, ' | ' ORDER BY b.o, b.term) FROM bad b))::int::text
            ELSE 'ok' END AS preread,
       jsonb_build_object(
         'functions', (SELECT jsonb_object_agg(f.sig, jsonb_build_object('found', f.got, 'equals_main', CASE WHEN f.from_main IS NOT NULL THEN f.got IS NOT DISTINCT FROM f.from_main END)) FROM fn f WHERE f.want IS NULL),
         'counts', (SELECT jsonb_object_agg(c.tbl, c.account) FROM cnt c WHERE c.is_todo)) AS todo,
       (SELECT jsonb_object_agg(c.tbl, jsonb_build_object('account', c.account, 'others', c.others)) FROM cnt c) AS counts,
       (SELECT to_jsonb(z) || jsonb_build_object('last_write', (SELECT l.at FROM last l)) FROM quiet z) AS quiet,
       (SELECT jsonb_build_object('active_computer_set', s.active_install_id IS NOT NULL,
                 'one_computer', (SELECT w.one_computer FROM public.cloud_release_switches w WHERE w.id),
                 'licensed', (SELECT l.licensed FROM public._cloud_autosave_license(s.user_id) l),
                 'submissions_total', (SELECT count(*) FROM public.transaction_submissions))
          FROM public.cloud_autosave_settings s WHERE s.user_id = (SELECT t.o FROM t)) AS facts;
"""


def pins_read(pins):
    names = ', '.join(q(n) for n in pins['target_counts'])
    return HEAD.format(name='pins-read.sql') + f"""-- BACKLOG-4298 cloud copy removal: the value of every pin in pins.json, for gen.py fill-pins; read-only, never listed.
-- One SELECT, one row, one JSON column. Counts and md5s only, never an id. The account, the counts and the md5s are read by
-- the same text as in preread.sql. Raises nothing: with no account by the rule, target_counts is null.
WITH
pin(sig, want, from_main) AS (VALUES
{fn_values(pins)}
    ),
{FN_CTE}
by_counts AS MATERIALIZED (
{pick_counts(pins)}),
by_rule AS MATERIALIZED (
{PICK_RULE}),
{T_CTE}
cnt AS (
{union_counts(pins)})
SELECT jsonb_build_object(
         'accounts_with_pinned_counts', (SELECT count(*) FROM by_counts),
         'accounts_by_rule', (SELECT count(*) FROM by_rule),
         'target_counts', (SELECT jsonb_object_agg(c.tbl, c.account) FROM cnt c WHERE c.tbl IN ({names}) AND EXISTS (SELECT 1 FROM t)),
         'function_md5', (SELECT jsonb_object_agg(f.sig, f.got) FROM fn f)) AS pins;
"""


def fill(pins, a):
    """(filled pins, number filled, problems). A problem: a missing or unknown key, a malformed value, a pinned value that
    differs, a body with a known text on main that is not it, or not exactly one account by the rule."""
    pins, bad, n = copy.deepcopy(pins), [], 0
    while isinstance(a, list) and len(a) == 1:
        a = a[0]
    if isinstance(a, dict) and set(a) == {'pins'}:
        a = json.loads(a['pins']) if isinstance(a['pins'], str) else a['pins']
    if not isinstance(a, dict):
        return pins, 0, ['the file is not the one row of pins-read.sql']
    for k in ('accounts_with_pinned_counts', 'accounts_by_rule'):
        if a.get(k) != 1:
            bad.append(f'{k} is {a.get(k)}, not 1')
    for part in ('target_counts', 'function_md5'):
        got = a.get(part) or {}
        bad += [f'{part}: {k} is not a pin' for k in got if k not in pins[part]]
        for k, have in pins[part].items():
            v = got.get(k)
            if k not in got:
                bad.append(f'{part}: {k} is missing')
            elif not (type(v) is int and v >= 0 if part == 'target_counts' else isinstance(v, str) and re.fullmatch('[0-9a-f]{32}', v)):
                bad.append(f'{part}: {k} has the value {v!r}')
            elif have is not None and v != have:
                bad.append(f'{part}: {k} is pinned {have}, the read returned {v}')
            elif part == 'function_md5' and pins['expected_from_main'].get(k, v) != v:
                bad.append(f'{part}: {k} is {v}, main has {pins["expected_from_main"][k]}')
            else:
                n += have is None
                pins[part][k] = v
    return pins, n, bad


def fill_pins(path):
    pins, n, bad = fill(load(), json.load(open(path)))
    if bad:
        sys.exit('fill-pins REFUSED, nothing written:\n  ' + '\n  '.join(bad))
    with open(os.path.join(HERE, 'pins.json'), 'w') as f:
        f.write(json.dumps(pins, indent=2) + '\n')
    print(f'{n} pins filled; now run gen.py write and gen.py check')


def pick_counts(pins):
    c = pins['target_counts']
    return f"""  SELECT d.o
    FROM (SELECT owner_user_id AS o, count(*) AS n FROM public.cloud_deals GROUP BY 1) d
    JOIN (SELECT owner_user_id AS o, count(*) AS n FROM public.cloud_messages GROUP BY 1) m ON m.o = d.o
    JOIN (SELECT owner_user_id AS o, count(*) AS n FROM public.cloud_message_links GROUP BY 1) l ON l.o = d.o
   WHERE d.n = {c['cloud_deals']} AND m.n = {c['cloud_messages']} AND l.n = {c['cloud_message_links']}"""


PICK_RULE = """  SELECT u.o FROM by_counts u
   WHERE EXISTS (SELECT 1 FROM public.cloud_autosave_settings s WHERE s.user_id = u.o AND s.enabled)
     AND EXISTS (SELECT 1 FROM public.internal_roles r WHERE r.user_id = u.o)"""


def union_counts(pins):
    c, out = pins['target_counts'], []
    for name, _, src in TABLES:
        todo = name in c and c[name] is None
        want = 'NULL::bigint' if c.get(name) is None else f'{c[name]}::bigint'
        cols = ' AS want, {} AS is_todo'.format('true' if todo else 'false') if not out else ', {}'.format('true' if todo else 'false')
        head = f"SELECT {q(name)}{' AS tbl' if not out else ''}, {want}{cols}"
        out.append(f"  {'UNION ALL ' if out else ''}{head}, count(*) FILTER (WHERE q.o = (SELECT t.o FROM t)){' AS account' if not out else ''},"
                   f" count(*) FILTER (WHERE q.o IS DISTINCT FROM (SELECT t.o FROM t)){' AS others' if not out else ''} FROM ({src}) q(o){'  -- TODO-PIN' if todo else ''}")
    return '\n'.join(out)


def apply(pins):
    return HEAD.format(name='apply.sql').rstrip('\n') + ' marker: removal4298apply\n' + f"""-- BACKLOG-4298 cloud copy removal: turns Keepr Cloud off for one account by calling public.set_my_cloud_autosave(..., false)
-- with that account's identity in transaction-local claims, as the app's "Turn off and delete online copy" does.
-- PERMANENT once committed. One transaction. No DDL, no TRUNCATE, no DELETE of its own. Prints counts only, never an id.
-- Refuses, nothing changed: a TODO-PIN left, a function body off its pin, not exactly one account by the rule, a count
-- off its pin (re-read after the account's settings row is locked).
-- Rolls everything back: the function answers anything but success; a row of the account left in a table the function
-- empties; Keepr Cloud not off; a count of the other accounts changed; a submission changed; this transaction deleted,
-- inserted or updated any row outside the expected set (every user table is compared).
-- Locks: row locks on the account's own rows, ROW EXCLUSIVE on the tables written. No table lock that blocks others.
SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '{APPLY_TIMEOUT}';
SET LOCAL application_name = 'removal4298apply';  -- postread.sql looks for it

DO $removal4298apply$
DECLARE bad text[] := '{{}}'; todo jsonb := '{{}}'; f record; got text; by_counts uuid[]; by_rule uuid[]; t uuid; v_install uuid;
        n_t bigint; n_o bigint; before jsonb := '{{}}'; after jsonb := '{{}}'; tally0 jsonb; tally1 jsonb; r jsonb; x record;
        d_ins bigint; d_upd bigint; d_del bigint; t0 timestamptz := clock_timestamp(); t1 timestamptz; t2 timestamptz;
BEGIN
{FN_CHECK.format(fns=fn_values(pins))}{pick(pins)}  IF cardinality(by_counts) <> 1 OR cardinality(by_rule) <> 1 THEN
    RAISE EXCEPTION 'APPLY 4298 REFUSED, nothing changed: accounts with exactly the pinned counts: %, of them with Keepr Cloud on and an internal role: %',
      cardinality(by_counts), cardinality(by_rule);
  END IF;
  t := by_rule[1];
  -- the function locks the same row; from here no upload of this account can commit (writers take it FOR SHARE)
  SELECT s.active_install_id INTO v_install FROM public.cloud_autosave_settings s WHERE s.user_id = t AND s.enabled FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'APPLY 4298 REFUSED, nothing changed: Keepr Cloud is no longer on'; END IF;
  CREATE_COUNTS(before)
  IF todo <> '{{}}'::jsonb THEN bad := bad || ('TODO-PIN left: ' || (SELECT string_agg(k, ', ') FROM jsonb_object_keys(todo) k)); END IF;
  IF cardinality(bad) > 0 THEN RAISE EXCEPTION 'APPLY 4298 REFUSED, nothing changed: %', bad; END IF;
  SELECT jsonb_object_agg(s.schemaname || '.' || s.relname, jsonb_build_array(s.n_tup_ins, s.n_tup_upd, s.n_tup_del)) INTO tally0
    FROM pg_catalog.pg_stat_xact_user_tables s;

  t1 := clock_timestamp();
  PERFORM pg_catalog.set_config('request.jwt.claim.sub', t::text, true);
  PERFORM pg_catalog.set_config('request.jwt.claims', jsonb_build_object('sub', t, 'role', 'authenticated')::text, true);
  r := public.set_my_cloud_autosave(t, false, NULL, v_install);
  PERFORM pg_catalog.set_config('request.jwt.claim.sub', '', true);
  PERFORM pg_catalog.set_config('request.jwt.claims', '', true);
  t2 := clock_timestamp();

  IF r->>'success' IS DISTINCT FROM 'true' OR r->>'enabled' IS DISTINCT FROM 'false' THEN
    bad := bad || ('the function answered ' || coalesce(r->>'error', 'no success'));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM public.cloud_autosave_settings s WHERE s.user_id = t AND NOT s.enabled AND s.active_install_id IS NULL) THEN
    bad := bad || 'Keepr Cloud is not off'::text;
  END IF;
  SELECT jsonb_object_agg(s.schemaname || '.' || s.relname, jsonb_build_array(s.n_tup_ins, s.n_tup_upd, s.n_tup_del)) INTO tally1
    FROM pg_catalog.pg_stat_xact_user_tables s;
  CREATE_COUNTS(after)
  FOR x IN SELECT k.key AS tbl, k.value->>'cls' AS cls, (k.value->>'account')::bigint AS b_t, (k.value->>'others')::bigint AS b_o,
                  (after->k.key->>'account')::bigint AS a_t, (after->k.key->>'others')::bigint AS a_o FROM jsonb_each(before) k LOOP
    IF x.cls = 'keep' AND x.a_t <> x.b_t THEN bad := bad || format('%s: the account had %s rows, now %s', x.tbl, x.b_t, x.a_t); END IF;
    IF x.cls <> 'keep' AND x.a_t <> 0 THEN bad := bad || format('%s: %s rows of the account left', x.tbl, x.a_t); END IF;
    IF x.cls <> 'tally' AND x.a_o <> x.b_o THEN bad := bad || format('%s: other accounts had %s rows, now %s', x.tbl, x.b_o, x.a_o); END IF;
  END LOOP;
  -- this transaction's own writes, over every user table
  FOR x IN SELECT k.key AS tbl, k.value AS v FROM jsonb_each(tally1) k LOOP
    d_ins := (x.v->>0)::bigint - coalesce((tally0->x.tbl->>0)::bigint, 0);
    d_upd := (x.v->>1)::bigint - coalesce((tally0->x.tbl->>1)::bigint, 0);
    d_del := (x.v->>2)::bigint - coalesce((tally0->x.tbl->>2)::bigint, 0);
    n_t := CASE WHEN x.tbl LIKE 'public.%' AND before->substr(x.tbl, 8)->>'cls' <> 'keep' THEN (before->substr(x.tbl, 8)->>'account')::bigint ELSE 0 END;
    IF d_del <> n_t THEN bad := bad || format('%s: this transaction deleted %s rows, expected %s', x.tbl, d_del, n_t); END IF;
    IF d_ins <> (CASE WHEN x.tbl = 'public.mcp_call_log' THEN 1 ELSE 0 END) THEN bad := bad || format('%s: this transaction inserted %s rows', x.tbl, d_ins); END IF;
    IF d_upd > (CASE x.tbl WHEN 'public.cloud_autosave_settings' THEN 3 WHEN 'public.cloud_blobs' THEN (before->'cloud_blobs'->>'account')::bigint ELSE 0 END) THEN
      bad := bad || format('%s: this transaction updated %s rows', x.tbl, d_upd);
    END IF;
  END LOOP;
  IF cardinality(bad) > 0 THEN RAISE EXCEPTION 'APPLY 4298 STOPPED, everything rolled back: %', bad; END IF;
  PERFORM pg_catalog.set_config('keepr4298.apply', jsonb_build_object('before', before, 'after', after, 'function_answer', r,
    'checks_before_ms', round(extract(epoch FROM t1 - t0) * 1000), 'function_ms', round(extract(epoch FROM t2 - t1) * 1000),
    'checks_after_ms', round(extract(epoch FROM clock_timestamp() - t2) * 1000),
    'statement_timeout', pg_catalog.current_setting('statement_timeout'))::text, true);
END
$removal4298apply$;

SELECT pg_catalog.current_setting('keepr4298.apply')::jsonb AS removal;
""".replace('  CREATE_COUNTS(before)\n', counts_loop(pins, 'before', True)).replace('  CREATE_COUNTS(after)\n', counts_loop(pins, 'after', False))


def counts_loop(pins, var, pinned):
    check = """    IF f.is_todo THEN todo := todo || jsonb_build_object(f.tbl, n_t);
    ELSIF f.want IS NOT NULL AND n_t <> f.want THEN bad := bad || format('%s: the account has %s rows, pinned %s', f.tbl, n_t, f.want);
    END IF;
""" if pinned else ''
    return f"""  FOR f IN SELECT * FROM (VALUES
{tables_values(pins)}
    ) v(tbl, cls, want, is_todo, src) LOOP
    EXECUTE format('SELECT count(*) FILTER (WHERE q.o = $1), count(*) FILTER (WHERE q.o IS DISTINCT FROM $1) FROM (%s) q(o)', f.src)
      INTO n_t, n_o USING t;
    {var} := {var} || jsonb_build_object(f.tbl, jsonb_build_object('cls', f.cls, 'account', n_t, 'others', n_o));
{check}  END LOOP;
"""


def postread(pins):
    totals = '\n    UNION ALL '.join(f"SELECT {q(n)}, count(*) FROM public.{n}" for n, _, _ in TABLES)
    return HEAD.format(name='postread.sql') + f"""-- BACKLOG-4298 cloud copy removal: the read after apply.sql, and the judge when its answer was lost; read-only. Raises
-- nothing on a verdict. Prints counts only, never an id. One SELECT.
-- verdict: running     = the apply is still active on the server: wait, read again;
--          applied     = no account holds the pinned counts, and exactly one account with an internal role was turned off
--                        in the last 24 hours, holds no deal, message or link, and has its cloud_off log row;
--          not_applied = the account still matches the rule: nothing was deleted. Final only 3 minutes or more after the send;
--          unclear     = anything else: stop and report.
-- totals: rows of every account. After an apply they equal the others column of preread.sql for the emptied tables.
WITH
run AS (SELECT count(*) AS n FROM pg_catalog.pg_stat_activity a WHERE a.application_name = 'removal4298apply'),
by_counts AS MATERIALIZED (
{pick_counts(pins)}),
by_rule AS MATERIALIZED (
{PICK_RULE}),
off AS (SELECT count(*) AS n FROM public.cloud_autosave_settings s
   WHERE NOT s.enabled AND s.active_install_id IS NULL AND s.disabled_at > pg_catalog.now() - interval '24 hours'
     AND EXISTS (SELECT 1 FROM public.internal_roles r WHERE r.user_id = s.user_id)
     AND EXISTS (SELECT 1 FROM public.mcp_call_log g WHERE g.user_id = s.user_id AND g.event = 'cloud_off' AND g.ended_at = s.disabled_at)
     AND NOT EXISTS (SELECT 1 FROM public.cloud_deals d WHERE d.owner_user_id = s.user_id)
     AND NOT EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.owner_user_id = s.user_id)
     AND NOT EXISTS (SELECT 1 FROM public.cloud_message_links l WHERE l.owner_user_id = s.user_id)),
total(tbl, n) AS (
    {totals})
SELECT CASE WHEN (SELECT n FROM run) > 0 THEN 'running'
            WHEN (SELECT count(*) FROM by_counts) = 0 AND (SELECT n FROM off) = 1 THEN 'applied'
            WHEN (SELECT count(*) FROM by_counts) = 1 AND (SELECT count(*) FROM by_rule) = 1 AND (SELECT n FROM off) = 0 THEN 'not_applied'
            ELSE 'unclear' END AS verdict,
       (SELECT count(*) FROM by_counts) AS accounts_with_pinned_counts, (SELECT n FROM off) AS accounts_turned_off, (SELECT n FROM run) AS apply_running,
       (SELECT jsonb_object_agg(z.tbl, z.n) FROM total z) AS totals;
"""


def vacuum_read(pins):
    return HEAD.format(name='vacuum-read.sql') + f"""-- BACKLOG-4298 cloud copy removal: database size, and size, dead rows and vacuum times of every table the function deletes
-- from (the size expressions of backlog-4272-release/size-read-4271.sql); read-only. One
-- SELECT. Raises nothing.
SELECT pg_catalog.now() AS now, pg_catalog.pg_database_size(current_database()) AS db_bytes, s.relname, s.n_live_tup, s.n_dead_tup,
       pg_catalog.pg_relation_size(s.relid) AS heap_bytes, pg_catalog.pg_total_relation_size(s.relid) AS total_bytes,
       s.last_vacuum, s.last_autovacuum, s.autovacuum_count, s.last_analyze, s.last_autoanalyze
  FROM pg_catalog.pg_stat_user_tables s
 WHERE s.schemaname = 'public' AND s.relname IN ({', '.join(q(n) for n, c, _ in TABLES if c == 'del')})
 ORDER BY s.relname;
"""


def vacuum(tbl):
    return f'VACUUM (ANALYZE) public.{tbl};\n'


def render(pins):
    files = {'pins-read.sql': pins_read(pins), 'preread.sql': preread(pins), 'apply.sql': apply(pins), 'postread.sql': postread(pins), 'vacuum-read.sql': vacuum_read(pins),
             'vacuum-analyze-links.sql': vacuum('cloud_message_links'), 'vacuum-analyze-messages.sql': vacuum('cloud_messages')}
    files['REMOVAL-LIST.txt'] = ('# REMOVAL-LIST.txt (BACKLOG-4298), written by gen.py. seq|kind|path|md5|bytes, the format of RELEASE-LIST.txt.\n'
                                 '# keepr-prod-apply.js reads only RELEASE-LIST.txt: see README.md, "How it is sent".\n'
                                 + '\n'.join(list_lines(files, 1, True)) + '\n')
    return files


def list_lines(files, first, probe):
    ents = [('read', 'preread.sql'), ('apply', 'apply.sql'), ('read', 'postread.sql'), ('read', 'vacuum-read.sql')]
    rows = [(k, f'{REL}/{n}', files[n].encode()) for k, n in ents]
    if probe:
        rows.insert(0, ('read', PROBE, open(os.path.join(HERE, '..', '..', '..', PROBE), 'rb').read()))
    return [f'{first + i:03d}|{k}|{p}|{hashlib.md5(b).hexdigest()}|{len(b)}' for i, (k, p, b) in enumerate(rows)]


def list_block(files):
    return (f"# Entries {FIRST}-{FIRST + 3} (BACKLOG-4298): the cloud copy removal, on a new arm. See ../backlog-4298-del/README.md.\n"
            f"# Made by {REL}/gen.py write-list from pins.json; its check recomputes md5 and bytes.\n" + '\n'.join(list_lines(files, FIRST, False)) + '\n')


def list_split(text):
    """(entries before the block, the block, what follows it)"""
    i = text.find(f'\n# Entries {FIRST}-')
    if i < 0:
        return text, '', ''
    j = text.find('\n# Entries ', i + 1)
    return (text[:i + 1], text[i + 1:], '') if j < 0 else (text[:i + 1], text[i + 1:j + 1], text[j + 1:])


def list_problems(text, files):
    base, block, _ = list_split(text)
    bad = []
    if hashlib.md5(base.encode()).hexdigest() != BASE_MD5:
        bad.append('RELEASE-LIST.txt: entries 001-448 are not byte for byte the armed list')
    if block != list_block(files):
        bad.append('RELEASE-LIST.txt: entries 449-452 differ from what gen.py write-list makes')
    return bad


def selftest(green_ok):
    files, text, pins = render(load()), open(LIST_PATH, encoding='utf-8').read(), load()
    empty = copy.deepcopy(pins)
    for part, keep in (('target_counts', 5), ('function_md5', 6)):
        for k in list(empty[part])[keep:]:
            empty[part][k] = None
    good = {'accounts_with_pinned_counts': 1, 'accounts_by_rule': 1, 'target_counts': pins['target_counts'], 'function_md5': pins['function_md5']}

    def answer(change):
        a = copy.deepcopy(good)
        change(a)
        return lambda: fill(empty, [{'pins': a}])[2]
    sig, lic = 'public.set_my_cloud_autosave(uuid,boolean,integer,uuid)', 'public._cloud_autosave_license(uuid)'
    line = next(l for l in text.split('\n') if l.startswith('450|'))
    first = next(l for l in text.split('\n') if l.startswith('100|'))
    cases = [('the answer the pins came from', answer(lambda a: None), ''),
             ('a count missing', answer(lambda a: a['target_counts'].pop('cloud_blobs')), 'cloud_blobs is missing'),
             ('a body missing', answer(lambda a: a['function_md5'].pop('auth.uid()')), 'auth.uid() is missing'),
             ('an unknown key', answer(lambda a: a['target_counts'].update(x=1)), 'x is not a pin'),
             ('a pinned count off by one', answer(lambda a: a['target_counts'].update(cloud_messages=34617)), 'cloud_messages is pinned'),
             ('a pinned body changed', answer(lambda a: a['function_md5'].update({sig: 'b' * 32})), 'is pinned'),
             ('a body that is not the one on main', answer(lambda a: a['function_md5'].update({lic: 'b' * 32})), 'main has'),
             ('a null count', answer(lambda a: a['target_counts'].update(cloud_todo_ops=None)), 'has the value None'),
             ('no account by the rule', answer(lambda a: a.update(accounts_by_rule=0)), 'accounts_by_rule is 0'),
             ('the list as written', lambda: list_problems(text, files), ''),
             ('the md5 of entry 450 changed', lambda: list_problems(text.replace(line, line.replace(line.split('|')[3], '0' * 32)), files), '449-452 differ'),
             ('entry 100 dropped', lambda: list_problems(text.replace(first + '\n', ''), files), '001-448'),
             ('entries 449-452 missing', lambda: list_problems(list_split(text)[0], files), '449-452 differ')]
    wrong = 0
    for i, (name, f, need) in enumerate(cases):
        got, want = f(), bool(need) and not (green_ok and i == 1)
        ok = bool(got) == want and (not want or any(need in g for g in got))
        wrong += not ok
        print('ok   ' if ok else 'WRONG', name, '->', got[0] if got else 'accepted')
    print(f'selftest: {"OK" if not wrong else f"{wrong} WRONG"} ({len(cases)} cases)')
    return 1 if wrong else 0


def load():
    return json.load(open(os.path.join(HERE, 'pins.json')))


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    if cmd == 'fill-pins' and len(sys.argv) == 3:
        fill_pins(sys.argv[2])
        sys.exit(0)
    pins = load()
    out = render(pins)
    todo = [k for d in ('target_counts', 'function_md5') for k, v in pins[d].items() if v is None]
    if cmd == 'write':
        for n, s in out.items():
            open(os.path.join(HERE, n), 'w').write(s)
    elif cmd == 'check':
        bad = [f'{n} differs from what gen.py write makes' for n, s in out.items()
               if not os.path.exists(os.path.join(HERE, n)) or open(os.path.join(HERE, n)).read() != s]
        bad += list_problems(open(LIST_PATH, encoding='utf-8').read(), out)
        print('\n'.join(bad) if bad else 'the files and entries 449-452 match pins.json')
        print(f'TODO-PIN left: {len(todo)}: ' + ', '.join(todo) if todo else 'no TODO-PIN left')
        sys.exit(1 if bad else 2 if todo else 0)
    elif cmd == 'write-list':
        if todo:
            sys.exit('write-list REFUSED: a TODO-PIN is left')
        base, _, tail = list_split(open(LIST_PATH, encoding='utf-8').read())
        if hashlib.md5(base.encode()).hexdigest() != BASE_MD5:
            sys.exit('write-list REFUSED: entries 001-448 are not the armed list')
        open(LIST_PATH, 'w', encoding='utf-8').write(base + list_block(out) + tail)
        print('RELEASE-LIST.txt', hashlib.md5(open(LIST_PATH, 'rb').read()).hexdigest())
    elif cmd == 'selftest':
        sys.exit(selftest('--control-green-ok' in sys.argv))
    else:
        sys.exit(__doc__)
