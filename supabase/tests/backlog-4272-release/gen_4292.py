#!/usr/bin/env python3
"""BACKLOG-4292 production release list, migrations 20261222100000, 110000, 120000 and 130000 (sitting 2). No database access.

Writes and checks:
  preread-4292.sql             read, raises: what the four migrations need and can be read before the first apply.
  postcheck-4292d1..d4.sql     read, raises: the state right after each migration. It compares the decision functions, the five
                               tables and the two sequences with what the migrations' text makes (model_4292.py); what it
                               compares and what it does not is in the README section.
  postread-4292.sql            read, raises: ledger end, one transaction per migration, the owner list, the older tracker objects.
  rollback-preread-4292d1..d4.sql   never listed: the read before each rollback in the draft lists.
  marker-read-4292.sql         never listed: the lost-answer read.
  harness-4292-card-rehearsal.sql   never listed: one rolled-back call for the hosted test database (harness_4292card.py).
  ../backlog-4292/DRAFT-ROLLBACK-LIST-{100000,110000,120000,130000}.txt   one draft rollback list per stop point (never armed).
  README.md                    the section between the gen_4292 begin / end lines.
  RELEASE-LIST.txt             entries 466-476, only by write-list.
The applies and rollbacks are made by ../backlog-4292/gen.py, gen_r.py, gen_v.py and pinned here by md5.

Usage: gen_4292.py [write | write-list | check | selftest [--control-green-ok] | judge <saved answer>]
"""
import os
import re
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_4275 as g75                                                                                  # noqa: E402
import harness_4275card as H75                                                                          # noqa: E402
import model_4292 as M                                                                                  # noqa: E402

g76, REPO, REL, PROD, rd, rt, md5, sql_lit, line = g75.g76, g75.REPO, g75.REL, g75.PROD, g75.rd, g75.rt, g75.md5, g75.sql_lit, g75.line
KIT = 'supabase/tests/backlog-4292'
VERSIONS = ('20261222100000', '20261222110000', '20261222120000', '20261222130000')
V1, V2, V3, V4 = VERSIONS
PREV = '20261221115000'
LIST_PATH, README_PATH = g75.LIST_PATH, g75.README_PATH
TAG = {v: f'd{i + 1}' for i, v in enumerate(VERSIONS)}
PREREAD, POSTREAD, MARKER_READ = (f'{REL}/{x}-4292.sql' for x in ('preread', 'postread', 'marker-read'))
REHEARSAL = f'{REL}/harness-4292-card-rehearsal.sql'
POSTCHECK = {v: f'{REL}/postcheck-4292{TAG[v]}.sql' for v in VERSIONS}
RB_PREREAD = {v: f'{REL}/rollback-preread-4292{TAG[v]}.sql' for v in VERSIONS}
APPLY = {v: f'{KIT}/apply-{v}.sql' for v in VERSIONS}
ROLLBACK = {v: f'{KIT}/rollback-{v}.sql' for v in VERSIONS}
DRAFT = {v: f'{KIT}/DRAFT-ROLLBACK-LIST-{v[8:]}.txt' for v in VERSIONS}
CLOSING = f'{PROD}/postcheck-final-4275f3.sql'
# migration md5s: the copies applied on the hosted test database (pm_comments rows 970adf9b, 4b810952, dd6bd797, b5f62684)
MIGRATION_MD5 = {V1: 'cb03f00a28321c1c57c6c600e07b01b8', V2: '0d7462786912a55fb17329964e83dada', V3: '594bab2b628650c92268f2374ab1836e', V4: 'a569ae86f9191b3a86ea3ff5bec43db8'}
# apply files: (whole file, the file without the line-1 marker = the bytes sent on the hosted test database)
APPLY_PIN = {V1: ('dbbd3fac783dae7a2fdd99db1045515c', '60933fba097e96009426740a155b983f'), V2: ('649f0ce29b1788c660b7184808020b13', '05b9fb1581241137a39fe4031f87ed02'),
             V3: ('3946f4452ef40eb60d6d774f801eeb14', '2004ef968f37ffbf6d5c075a69797af5'), V4: ('b0b402910357e5209cfbfff5accc1e30', '800358251a3a793ddba4bea543bd0d89')}
ROLLBACK_PIN = {V1: '2067cd60e78aa5bf764a61b296558be3', V2: 'ea3c997fd1b258b5399a63b47821538f', V3: '389b3c0037c46d7544dc7d1599091206', V4: 'd8dca218b28bd756ddd55a849ab0c0f9'}
BASE_MD5 = 'e218af07d852ec86544cc8f72d061140'      # RELEASE-LIST.txt through entry 465
FIRST = 466
ROWS_BEFORE = 378                                  # ledger rows after entry 462
OWNERS = 2                                         # the owner list the first migration seeds on production
APPLY_STOP_S = 10
REHEARSAL_RUN_MD5 = '08c63f5b712e60df70cf1ec8e12ee7b0'   # the bytes sent on the hosted test database (tracker row 4c77a7d7)
ARM = '~/Library/Application Support/keepr-prod-apply/arm.json'
ENTRIES = [('read', PREREAD, 'pre-read: raises unless the database is in the state the four migrations need')]
for _v in VERSIONS:
    ENTRIES += [('apply', APPLY[_v], f'migration {_v} unchanged, its own post-check and its ledger row (marker `pre4292{TAG[_v]}`)'),
                ('read', POSTCHECK[_v], f'state after {_v}: every decision object, both ways; raises')]
ENTRIES += [('read', POSTREAD, 'post-read: ledger, one transaction per migration, owner list, older tracker objects untouched; raises'),
            ('read', CLOSING, f'the cumulative post-check of entry {g75.LAST} again: this card disturbed nothing it covers; raises')]
LAST = FIRST + len(ENTRIES) - 1
HEAD_START = f'# Entries {FIRST}-'
SEQ = {p: FIRST + i for i, (_, p, _) in enumerate(ENTRIES)}
NEVER = [*RB_PREREAD.values(), MARKER_READ, REHEARSAL, *ROLLBACK.values(), *DRAFT.values()]
BEGIN_LINE = f'<!-- gen_4292 begin: generated by {REL}/gen_4292.py; do not hand-edit -->'
END_LINE = '<!-- gen_4292 end -->'
LEDGER = 'supabase_migrations.schema_migrations'
LEDGER_MAX, LEDGER_ROWS, ledger_terms = g75.LEDGER_MAX, g75.LEDGER_ROWS, g75.ledger_terms
WITNESS = {V1: 'public.pm_decision_options_ok(jsonb)', V2: 'public.pm_reopen_decision(uuid)', V3: 'public.pm_decision_check_rev(bigint,bigint)', V4: 'public.pm_decision_viewer_is_owner()'}


def state(v):
    """the facts the migrations up to v leave, by name"""
    n = VERSIONS.index(v) + 1 if v else 0
    return M.facts(M.replay(H75.statements, [rt(g76.mig_path(x)) for x in VERSIONS[:n]]))


# ------------------------------------------------------------------------------------------------ terms
ITEMS = "pg_catalog.to_regclass('public.pm_backlog_items')"
TRACKER = f"{ITEMS}, pg_catalog.to_regclass('public.pm_comments'), pg_catalog.to_regclass('public.pm_events')"
OLDER_FN = (f"p.pronamespace = 'public'::regnamespace AND NOT {M.IS_DECISION} AND (strpos(p.prosrc, 'pm_backlog_items') > 0 OR p.oid IN"
            f" (SELECT t.tgfoid FROM pg_catalog.pg_trigger t WHERE t.tgrelid IN ({TRACKER}) AND NOT t.tgisinternal))")
COUNTS = ("(SELECT (SELECT count(*) FROM public.internal_roles r) || '/' || (SELECT count(DISTINCT r.user_id) FROM public.internal_roles r) || '/' || (SELECT count(DISTINCT r.role_id) FROM public.internal_roles r)"
          " || '/' || (SELECT count(DISTINCT r.user_id) FROM public.internal_roles r JOIN public.admin_role_permissions rp ON rp.role_id = r.role_id JOIN public.admin_permissions ap ON ap.id = rp.permission_id WHERE ap.key = 'pm.view')"
          " || '/' || (SELECT count(*) FROM public.internal_roles r WHERE r.role_id IS NULL))")
NO_FN = ('no decision function exists', f"NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND {M.IS_DECISION})")
NO_REL = ('no decision table or sequence exists', "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_class c WHERE c.relnamespace = 'public'::regnamespace AND left(c.relname::text, 11) = 'pm_decision')")
NO_LED = ('no 20261222 version in the ledger', f"NOT EXISTS (SELECT 1 FROM {LEDGER} m WHERE left(m.version, 8) = '20261222')")
AUTHENTICATOR = ('role authenticator exists', "EXISTS (SELECT 1 FROM pg_catalog.pg_roles r WHERE r.rolname = 'authenticator')")
STATUS_CHECK = ('every status CHECK of pm_backlog_items admits waiting_for_user', f"NOT EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conrelid = {ITEMS} AND k.contype = 'c'"
                " AND strpos(pg_catalog.pg_get_constraintdef(k.oid), 'status') > 0 AND strpos(pg_catalog.pg_get_constraintdef(k.oid), 'waiting_for_user') = 0)")
ROLE_COUNTS = ('internal_roles is as the owner was told: 2 rows, 2 people, 1 role, 2 who can open Projects, 0 without a role', f"{COUNTS} = '2/2/1/2/0'")
ITEM_LOCK = ('no transaction older than 10 seconds holds a write lock on pm_backlog_items',
             "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_locks l JOIN pg_catalog.pg_stat_activity a ON a.pid = l.pid WHERE l.granted AND a.pid <> pg_catalog.pg_backend_pid()"
             f" AND l.relation = {ITEMS} AND l.mode NOT IN ('AccessShareLock', 'RowShareLock') AND extract(epoch FROM (pg_catalog.now() - a.xact_start)) > 10)")
OWNER_ROWS = (f'the owner list has {OWNERS} rows', f"(SELECT count(*) FROM public.pm_decision_owners o) = {OWNERS}")
_young = lambda x: f"pg_catalog.age({x}.xmin) <= (SELECT pg_catalog.age(m.xmin) FROM {LEDGER} m WHERE m.version = '{V1}')"
UNTOUCHED = ('no older function, trigger or CHECK of the tracker was written since the first apply',
             f"(NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE {OLDER_FN} AND {_young('p')})"
             f" AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgrelid IN ({TRACKER}) AND NOT t.tgisinternal AND {_young('t')})"
             f" AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conrelid = {ITEMS} AND k.contype = 'c' AND {_young('k')}))")
NO_ROWS = ('no decision, comment, event or hold row exists', 'NOT EXISTS (SELECT 1 FROM public.pm_decisions d) AND NOT EXISTS (SELECT 1 FROM public.pm_decision_comments d)'
           ' AND NOT EXISTS (SELECT 1 FROM public.pm_decision_events d) AND NOT EXISTS (SELECT 1 FROM public.pm_decision_item_holds d)')
same_tx = lambda v: (f'one transaction wrote the ledger row of {v} and {g76.fname(WITNESS[v])}',
                     f"(SELECT m.xmin FROM {LEDGER} m WHERE m.version = '{v}') = (SELECT p.xmin FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{WITNESS[v]}'))")
PRE_TERMS = ledger_terms(PREV, ROWS_BEFORE) + [NO_LED, NO_FN, NO_REL, AUTHENTICATOR, STATUS_CHECK, ROLE_COUNTS, ITEM_LOCK]
POST_TERMS = ledger_terms(V4, ROWS_BEFORE + 4) + [same_tx(v) for v in VERSIONS] + [OWNER_ROWS, UNTOUCHED]


def check_terms(v):
    return ledger_terms(v, ROWS_BEFORE + 1 + VERSIONS.index(v)) + [same_tx(v), OWNER_ROWS, UNTOUCHED]


def rb_terms(v):
    return [(f'ledger ends at {v}', f"{LEDGER_MAX} IS NOT DISTINCT FROM '{v}'"), NO_ROWS]


# ------------------------------------------------------------------------------------------------ the reads
def report(applied):
    """reported values: counts, names and md5s, never an id"""
    n = lambda t: f'(SELECT count(*) FROM {t})'
    rows = [('ledger_max', LEDGER_MAX), ('ledger_rows', LEDGER_ROWS), ('internal_roles_counts', COUNTS),
            ('older_tracker_functions', f"(SELECT count(*) || ' ' || pg_catalog.md5(string_agg(p.oid::regprocedure::text || ':' || pg_catalog.md5(p.prosrc), ',' ORDER BY p.oid::regprocedure::text COLLATE \"C\")) FROM pg_catalog.pg_proc p WHERE {OLDER_FN})"),
            ('tracker_triggers', "(SELECT jsonb_agg(c.relname::text || '.' || t.tgname::text || ' ' || t.tgenabled::text || ' ' || q.proname::text || ' ' || pg_catalog.md5(q.prosrc) ORDER BY c.relname::text COLLATE \"C\", t.tgname::text COLLATE \"C\")"
             f" FROM pg_catalog.pg_trigger t JOIN pg_catalog.pg_class c ON c.oid = t.tgrelid JOIN pg_catalog.pg_proc q ON q.oid = t.tgfoid WHERE t.tgrelid IN ({TRACKER}) AND NOT t.tgisinternal)"),
            ('public_functions', "(SELECT count(*) FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace)")]
    if applied:
        rows += [('decisions', n('public.pm_decisions')), ('comments', n('public.pm_decision_comments')), ('events', n('public.pm_decision_events')),
                 ('holds', n('public.pm_decision_item_holds')), ('owners', n('public.pm_decision_owners'))]
    rows += [('item_locks', "(SELECT coalesce(jsonb_agg(jsonb_build_object('mode', k.mode, 'granted', k.granted, 'sessions', k.n)), '[]'::jsonb) FROM (SELECT l.mode, l.granted, count(*) AS n FROM pg_catalog.pg_locks l"
              f" WHERE l.relation = {ITEMS} AND l.pid <> pg_catalog.pg_backend_pid() GROUP BY 1, 2) k)"),
             ('waiting_locks', '(SELECT count(*) FROM pg_catalog.pg_locks l WHERE NOT l.granted)'),
             ('idle_in_transaction', "(SELECT count(*) FROM pg_catalog.pg_stat_activity a WHERE a.state LIKE 'idle in transaction%')"),
             ('server_version', "pg_catalog.current_setting('server_version')"), ('now', 'pg_catalog.now()')]
    return ',\n'.join(f"    '{k}', {e}" for k, e in rows)


TAIL = ("SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM bad) THEN 'ok'\n"
        "            ELSE ('{L} REFUSED: ' || (SELECT string_agg(b.d, ' | ' ORDER BY b.d) FROM bad b) || ' || VALUES: ' || (SELECT r.v::text FROM rep r))::integer::text END AS answer,\n"
        "       (SELECT count(w.k) FROM want w) AS facts_read, (SELECT count(*) FROM term) AS terms_read, (SELECT r.v FROM rep r) AS reported;\n")
GOT_OPEN, GOT_CLOSE = 'got(k, g) AS (\n', '\n),\nbad(d) AS (\n'


def raising_read(path, head, label, facts, terms, applied):
    want = ',\n'.join(f'    ({sql_lit(k)}, {sql_lit(w)})' for k, w in sorted(facts.items())) if facts else '    (NULL::text, NULL::text)'
    got = M.FACTS_SQL if facts else '  SELECT NULL::text, NULL::text WHERE false'
    return (f"-- {os.path.basename(path)}  (generated by {REL}/gen_4292.py; do not hand-edit)\n{head}"
            "-- Raises (the sender records refused and deletes the arm) when anything does not hold, with every reported value in the text:\n"
            f"--   ERROR 22P02 invalid input syntax for type integer: \"{label} REFUSED: <fact or term> | ... || VALUES: {{...}}\"\n"
            "-- Prints counts, names and md5s, never an id. One SELECT, one row. Writes nothing.\n"
            f"WITH\nwant(k, w) AS (VALUES\n{want}),\n"
            'term(k, ok) AS (VALUES\n' + ',\n'.join(f"    ({sql_lit(k)}, {e})" for k, e in terms) + '),\n'
            + GOT_OPEN + got + GOT_CLOSE +
            "  SELECT w.k || ' is ' || coalesce(g.g, 'missing') || ', expected ' || w.w FROM want w LEFT JOIN got g ON g.k = w.k WHERE w.k IS NOT NULL AND g.g IS DISTINCT FROM w.w\n"
            "  UNION ALL\n"
            "  SELECT g.k || ' is ' || coalesce(g.g, '-') || ', expected absent' FROM got g WHERE NOT EXISTS (SELECT 1 FROM want w WHERE w.k = g.k)\n"
            "  UNION ALL\n"
            "  SELECT t.k FROM term t WHERE t.ok IS NOT TRUE),\n"
            f"rep(v) AS (SELECT jsonb_build_object(\n{report(applied)}))\n" + TAIL.replace('{L}', label))


def reads():
    out = {PREREAD: raising_read(
        PREREAD, f"-- BACKLOG-4292; release list entry {SEQ[PREREAD]}: read before apply-{V1}.sql; read-only.\n"
        f"-- Guards: the ledger ends at {PREV} with {ROWS_BEFORE} rows; no decision object exists; the status CHECK admits waiting_for_user; the\n"
        "-- internal_roles counts the owner was told (the first apply copies that list and then locks it); no old write lock on the item table.\n"
        f"-- The bodies {V3} pins are written by {V1} and {V2}; the generator checks that, no read can yet.\n", 'PREREAD 4292', {}, PRE_TERMS, False)}
    for i, v in enumerate(VERSIONS):
        out[POSTCHECK[v]] = raising_read(
            POSTCHECK[v], f"-- BACKLOG-4292; release list entry {SEQ[POSTCHECK[v]]}: read right after apply-{v}.sql, before the next one; read-only.\n"
            f"-- Guards: every decision object is as the migrations up to {v} make it, and there is no other: {len(state(v))} facts (functions, tables,\n"
            "-- columns, constraint counts, policies, triggers, indexes, sequences); the ledger; the owner list; the older tracker objects untouched.\n",
            f'POSTCHECK 4292{TAG[v].upper()}', state(v), check_terms(v), True)
        pins = sorted(re.findall(r"to_regprocedure\('public\.([^']+)'\)\) IS DISTINCT FROM '([0-9a-f]{32})'", rt(ROLLBACK[v])))
        s = state(v)
        assert all(s[f'function {f}'].startswith(h + ' ') for f, h in pins), v
        out[RB_PREREAD[v]] = raising_read(
            RB_PREREAD[v], f"-- BACKLOG-4292; NOT an entry of RELEASE-LIST.txt; read-only. Read before rollback-{v}.sql in the draft rollback lists.\n"
            f"-- Guards: {v} is the newest migration; every decision object is as it left it; no decision, comment, event or hold row exists.\n",
            f'ROLLBACK PREREAD 4292{TAG[v].upper()}', s, rb_terms(v), True)
    out[POSTREAD] = raising_read(
        POSTREAD, f"-- BACKLOG-4292; release list entry {SEQ[POSTREAD]}: read after apply-{V4}.sql and its post-check; read-only.\n"
        f"-- Guards: the ledger ends at {V4} with {ROWS_BEFORE + 4} rows; each migration's ledger row and one function only it writes carry the same\n"
        "-- transaction id; the owner list; the older tracker objects untouched. Decision rows are reported only: agents may add them.\n",
        'POSTREAD 4292', {}, POST_TERMS, True)
    return out


def marker_read_text():
    rows = ''.join(f"    ('apply {v}', 'pre4292' || '{TAG[v]}', '{v}'),\n" for v in VERSIONS)
    rows += ',\n'.join(f"    ('rollback {v}', '-- rollback-' || '{v}.sql (generated', '{v}')" for v in VERSIONS)
    t = g75.marker_read_text().replace('gen_4275.py', 'gen_4292.py').replace('marker-read-4275.sql', 'marker-read-4292.sql').replace('BACKLOG-4275', 'BACKLOG-4292')
    a, b = t.index('  FROM (VALUES\n') + len('  FROM (VALUES\n'), t.index(') m(entry, marker, version)')
    return t[:a] + rows + t[b:]


def sql_files():
    import harness_4292card as H
    H.bind(sys.modules[__name__])
    out = {**reads(), MARKER_READ: marker_read_text()}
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


def block_text(fb=rd):
    return (f"{HEAD_START}{LAST} (BACKLOG-4292 {V1}, 110000, 120000, 130000): owner decisions, sitting 2, on a new arm. See README.md in this folder.\n"
            f"# Made by {REL}/gen_4292.py write-list; entries 001-{FIRST - 1} are pinned by md5; its check recomputes md5 and bytes.\n"
            + ''.join(line(FIRST + i, k, p, fb) + '\n' for i, (k, p, _) in enumerate(ENTRIES)))


def draft_rows(v):
    out = []
    for x in reversed(VERSIONS[:VERSIONS.index(v) + 1]):
        out += [('read', RB_PREREAD[x]), ('apply', ROLLBACK[x])]
    return out + [('read', PREREAD)]


def draft_text(v, base, fb=rd):
    at = SEQ[APPLY[v]]
    kept = [l for l in block_text(fb).split('\n') if l.startswith('#') or (l and int(l.split('|')[0]) <= at)]
    rows = [line(at + 1 + i, k, p, fb) for i, (k, p) in enumerate(draft_rows(v))]
    return (f"# {os.path.basename(DRAFT[v])} (generated by {REL}/gen_4292.py; do not hand-edit). DRAFT: NOT a release list, never armed,\n"
            "# never referenced by RELEASE-LIST.txt. Used only on the coordinator's go, when the newest applied migration is\n"
            f"# {v}: then it is copied over RELEASE-LIST.txt on a branch, committed, and armed from that commit.\n"
            f"# Entries 001-{at} are RELEASE-LIST.txt's, unchanged; from {at + 1} each rollback after its read, newest first; the last is\n"
            f"# the pre-read of entry {SEQ[PREREAD]} again (the state before the first apply is back).\n"
            + base + '\n'.join(kept) + '\n' + '\n'.join(rows) + '\n')


# ------------------------------------------------------------------------------------------------ README section
def readme_section(base, fb=rd):
    rows = '\n'.join(f'| {FIRST + i} | {k} | `{p}` | `{md5(fb(p))}` | {r} |' for i, (k, p, r) in enumerate(ENTRIES))
    ap = [SEQ[APPLY[v]] for v in VERSIONS]
    pc = [SEQ[POSTCHECK[v]] for v in VERSIONS]
    rbs = '\n'.join(f'- `{ROLLBACK[v]}` (md5 `{ROLLBACK_PIN[v]}`), read first: `{os.path.basename(RB_PREREAD[v])}`; stop point after {v}: `{os.path.basename(DRAFT[v])}`' for v in reversed(VERSIONS))
    aps, pcs = ', '.join(map(str, ap)), ', '.join(map(str, pc))
    return f"""{BEGIN_LINE}
## Entries {FIRST}-{LAST}: BACKLOG-4292, migrations {', '.join(VERSIONS)}

Sitting 2, on a new arm, after entry {FIRST - 1} is done. Production starts at ledger {PREV}, {ROWS_BEFORE} rows. `RELEASE-LIST.txt` through entry
{LAST} has md5 `{md5(base + block_text(fb))}`.

**Result: run on production on 2026-12-25, all {len(ENTRIES)} entries ok** (pm_comments row af8c4f38). The ledger ended at {V4}, {ROWS_BEFORE + 4} rows.

| entry | kind | file | md5 | role |
|---|---|---|---|---|
{rows}

### Preconditions

- **P1.** Armed from a pushed commit; the before-note states its SHA and the list md5; entries 001-{FIRST - 1} are unchanged.
- **P2.** Each migration file has the md5 of the copy applied on the hosted test database: {', '.join(f'{v} `{MIGRATION_MD5[v]}`' for v in VERSIONS)}. The
  apply files differ from the ones sent there by the marker at the end of line 1 only.
- **P3.** The applies come before the admin portal code that calls these functions is deployed to production. Nothing in production calls them earlier.
- **P4.** The internal accounts are the ones the owner was told about: the first apply copies that list and then locks it. The pre-read refuses
  when the counts differ. Then stop and ask him; an account added later needs a new migration.
- **P5.** Agents pause tracker writes during the sitting: entry {ap[0]} makes writes to `pm_backlog_items` wait.

**Not proven on production:** the real owner path, an answer given through the admin portal session. No read of this card exercises it.

### Locks

| entry | locks, until the apply commits |
|---|---|
| {ap[0]} | SHARE ROW EXCLUSIVE on `pm_backlog_items` (two foreign keys to it): writes to it wait, reads and new comments do not |
| {ap[1]} | none on an existing table |
| {ap[2]} | ACCESS EXCLUSIVE on three of the new tables, empty at that time |
| {ap[3]} | none on an existing table |

`lock_timeout` is 3 s for each lock: a lock not free in that time fails the apply and nothing is applied. On the hosted test database the four
applies took 1.40 s, 1.09 s, 1.12 s and 0.97 s at most, network included. **Expected on production for each: 1 to 3 s.** Each apply makes the API reload its schema.

Production runs PostgreSQL 17.6 (read from the answers of entries 449 and 453 to 465), the hosted test database 17.11: the same major version. No time
or lock figure here depends on the difference.

### What each read guards

- **{SEQ[PREREAD]}** guards the ledger end and row count; that no decision object and no 20261222 version exists; the status CHECK of `pm_backlog_items`; the
  internal account counts; the role `authenticator`; no transaction older than 10 seconds with a write lock on `pm_backlog_items`.
- **{pcs}** judge themselves against values worked out from the migrations' text (`model_4292.py`). They also guard the ledger, that one transaction
  wrote the ledger row and the migration's function, the owner list (its count, {OWNERS} rows, not who is on it) and that no older function, trigger or
  CHECK of the tracker was written since the first apply.
  - **Compared.** Functions, found by name, so a missing, changed or extra one refuses: argument types, body, owner, security mode, volatility, settings,
    EXECUTE for `anon`, `authenticated`, `service_role` and PUBLIC. The five tables: row security, privileges of the three API roles, column names,
    types, order and NOT NULL, the number of constraints by kind and whether they are validated. Policies: name, command, roles. Triggers: name,
    function, ALWAYS state. Indexes: name, valid. The two sequences: no API role.
  - **Not compared.** Column defaults, identity kind, CHECK text, foreign key target and ON DELETE, policy USING text, trigger timing and events, index
    columns, argument defaults, return type, table owner, the seed query. An extra table, view or sequence is not seen after the first apply: only
    {SEQ[PREREAD]} looks for those by name. An ok means the statements of the apply ran: its bytes are pinned and it is one transaction.
- **{SEQ[POSTREAD]}** guards the ledger, one transaction for each migration, the owner list and the older tracker objects.
- **{LAST}** is the file of entry {g75.LAST} again. The decision objects are outside what it covers; it shows that this card changed nothing that it does cover.
- Reported only: row counts of the decision tables, the older tracker functions (count and md5 of the list) and triggers (name, function, md5), locks.
  Compare `older_tracker_functions` and `tracker_triggers` of {SEQ[POSTREAD]} with {SEQ[PREREAD]}: they must be equal, and `trg_sync_item_number_seq` must be among them.

The kit's `final-check-4292*.sql` files are not listed: they return facts for a script to judge, and the sender records any answer as ok.

### Stop conditions

| entry | stops on | then |
|---|---|---|
| {SEQ[PREREAD]} | 22P02 `PREREAD 4292 REFUSED: ...`; or any other error | nothing was applied; report. When the internal_roles term is named: ask the owner |
| {aps} | P0001 (`4292 pre-check ...`, `4292: the owner list is empty`, `POST-CHECK <version> FAILED: ...`) or any other SQLSTATE | rolled back, that migration is not applied; report |
| {aps} | 55P03 or 40P01 | rolled back; the arm is kept. Do not run `next`: report. One re-send only on the coordinator's go, after `state` and `resolve <entry> --read <state answer>` |
| {aps} | result unknown | the lost-answer procedure below |
| {aps} | ok, but `elapsed_ms` is above {APPLY_STOP_S * 1000} (see below) | send nothing further, even on ok; delete `{ARM}`; report the time. The migration is applied: no rollback without a go |
| {pcs} | 22P02 `POSTCHECK 4292D<n> REFUSED: ...`; or any other error | stop; ask the coordinator before any rollback |
| {SEQ[POSTREAD]} | 22P02 `POSTREAD 4292 REFUSED: ...`; or any other error | stop; report the terms and values |
| {SEQ[POSTREAD]} | **ok, but `tracker_triggers` or `older_tracker_functions` is not equal to {SEQ[PREREAD]}'s** | send nothing further, even on ok; delete `{ARM}`; report both. The raising term does not see a dropped trigger |
| {LAST} | 22P02 `POSTCHECK final-4275f3 FAILED: ...`; or any other error | stop; report; no rollback |

- The operator reads every answer before the next `next`. No red is reinterpreted during the sitting.
- `elapsed_ms` is only in `~/Library/Logs/keepr-prod-apply/release-4272/<entry>.<attempt>.result`; the sender does not print it. After an ok the arm stays:
  when the time is above the limit, delete the arm file (`{ARM}`), so that no later `next` can send.
- The one `report_only` line expected at {LAST}, as at {g75.LAST}, is the service_role grants of `submission_checklist_items`
  (`../backlog-4263-prod/README.md`, F-12b). It comes back as `ok`.
- Somebody replacing an older tracker function during the sitting makes the next check refuse; that is a stop like any other.
- A stop between two applies leaves a working state: nothing in production calls the functions yet. A decision must not be created before entry {ap[3]} is done.

### Lost answer on an apply

1. Never re-send it. Do not run `next`; the sender has deleted the arm.
2. `marker-read-4292.sql`, read-only, outside the sender, at least one minute after the send. `ledger_row` true: applied. `ledger_row` false and
   `running` 0: not applied. `running` above 0: not finished; read again later.
3. Report. On the coordinator's go: a new arm, one `state`, then `resolve <entry> applied --read <state answer>` when the ledger row is present.
   `resolve <entry> not-applied` followed by `next` sends the apply again: only on a separate go.

### Lost answer on a rollback

The reverse of an apply: `ledger_row` **false** and `running` 0 means the rollback **was applied**; `ledger_row` true and `running` 0 means it was
not. `running` above 0: not finished; read again later. Never re-send it. Report.

### Rollback (not list entries)

Newest first, only on the coordinator's go:

{rbs}

Each draft list keeps the entries up to that stop point, then sends each rollback after its read, then the pre-read again. It is copied over
`RELEASE-LIST.txt` on a branch, committed and armed from there; it is never armed as it is.

**The rollback closes with the first decision.** {V3}'s refuses once any event row exists and {V1}'s once any decision or hold exists, and rows of
these tables cannot be deleted. From then on the way is a new migration. {V4}'s and {V3}'s also refuse when a body is not theirs. None of the four
looks at later versions of other items; none of those uses these objects. {V1}'s takes ACCESS EXCLUSIVE on `pm_backlog_items`.

### Rehearsal

`harness-4292-card-rehearsal.sql` is one rolled-back call for the hosted test database, never production. Its order, its expected answer and what it
cannot show are in its header; `gen_4292.py judge <saved answer>` reads the answer.

Result: sent once on 2026-12-25 at commit f9fdca906, file md5 `{REHEARSAL_RUN_MD5}`, judged `rehearsal: OK`; 1,703.4 ms in all, locks held at most
1,547.1 ms (pm_comments row 4c77a7d7). The file here is the one that was sent: the check refuses when it moves.
{END_LINE}
"""


def readme_merge(text, section):
    a, b = text.find(BEGIN_LINE), text.find(END_LINE)
    return text.rstrip('\n') + '\n\n' + section if a < 0 else text[:a] + section + text[b + len(END_LINE) + 1:]


# ------------------------------------------------------------------------------------------------ checks
def no_marker(v, b):
    nl = b.index(b'\n')
    suffix = f' marker: pre4292{TAG[v]}'.encode()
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
            bad.append(f'{APPLY[v]}: line 1 has no marker pre4292{TAG[v]}')
        elif (md5(b), md5(plain)) != APPLY_PIN[v]:
            bad.append(f'{APPLY[v]}: md5 {md5(b)}, without the marker {md5(plain)}, is not the pinned pair')
        if md5(fb(ROLLBACK[v])) != ROLLBACK_PIN[v]:
            bad.append(f'{ROLLBACK[v]}: md5 {md5(fb(ROLLBACK[v]))} is not the pinned {ROLLBACK_PIN[v]}')
    return bad


def list_problems(list_text, fb=rd):
    bad = []
    base, blk, _ = split_list(list_text)
    if md5(base) != BASE_MD5:
        bad.append(f'RELEASE-LIST.txt: entries 001-{FIRST - 1} are not byte for byte the list of BACKLOG-4275')
    if not blk:
        return bad + [f'RELEASE-LIST.txt: no {FIRST}-{LAST} block']
    if blk != block_text(fb):
        bad.append(f'RELEASE-LIST.txt: entries {FIRST}-{LAST} differ from what gen_4292.py makes')
    return bad + [f'RELEASE-LIST.txt: {p} must never be listed' for p in NEVER if f'|{p}|' in list_text]


def raise_problems(files):
    """every read of the card ends in the cast that raises: a read that returned its findings as a row would be logged ok"""
    bad = []
    for p, label in [(PREREAD, 'PREREAD 4292'), (POSTREAD, 'POSTREAD 4292')] + [(POSTCHECK[v], f'POSTCHECK 4292{TAG[v].upper()}') for v in VERSIONS] + [
            (RB_PREREAD[v], f'ROLLBACK PREREAD 4292{TAG[v].upper()}') for v in VERSIONS]:
        # written out here, not taken from TAIL, so that a change of the generator's text is noticed too
        end = files[p][files[p].rindex('\nSELECT CASE WHEN'):]
        if not (end.startswith("\nSELECT CASE WHEN NOT EXISTS (SELECT 1 FROM bad) THEN 'ok'\n            ELSE ('" + label + " REFUSED: ' || (SELECT string_agg(b.d, ' | ' ORDER BY b.d) FROM bad b)")
                and end.count('::integer::text END AS answer,\n') == 1 and end.count('\n') == 4 and end.endswith(';\n')):
            bad.append(f'{p}: does not end in the SELECT that raises when a finding exists')
    return bad


def term_problems(files):
    """the terms each read must have, by name, written out here: a term dropped from a list above is noticed"""
    led = lambda end, n: [f'ledger ends at {end}', f'ledger has {n} rows']
    tx = {V1: 'pm_decision_options_ok', V2: 'pm_reopen_decision', V3: 'pm_decision_check_rev', V4: 'pm_decision_viewer_is_owner'}
    tx = {v: f'one transaction wrote the ledger row of {v} and {f}' for v, f in tx.items()}
    own, old = 'the owner list has 2 rows', 'no older function, trigger or CHECK of the tracker was written since the first apply'
    want = {PREREAD: led('20261221115000', 378) + ['no 20261222 version in the ledger', 'no decision function exists', 'no decision table or sequence exists', 'role authenticator exists',
                                                   'every status CHECK of pm_backlog_items admits waiting_for_user',
                                                   'internal_roles is as the owner was told: 2 rows, 2 people, 1 role, 2 who can open Projects, 0 without a role',
                                                   'no transaction older than 10 seconds holds a write lock on pm_backlog_items'],
            POSTREAD: led(V4, 382) + list(tx.values()) + [own, old]}
    for i, v in enumerate(VERSIONS):
        want[POSTCHECK[v]] = led(v, 379 + i) + [tx[v], own, old]
        want[RB_PREREAD[v]] = [f'ledger ends at {v}', 'no decision, comment, event or hold row exists']
    bad = []
    for p, w in want.items():
        t = files[p]
        got = re.findall(r"^    \('((?:[^']|'')*)', ", t[t.index('term(k, ok) AS (VALUES\n'):t.index(GOT_OPEN)], re.M)
        if got != w:
            bad.append(f'{p}: its terms are not the ones it must have: {sorted(set(got) ^ set(w))}')
    return bad


def static_problems():
    r = reads()                                # judged before the rehearsal call is made from them
    bad = raise_problems(r) + term_problems(r)
    if bad:
        return bad
    files = sql_files()
    for p, t in files.items():
        if not os.path.exists(os.path.join(REPO, p)) or rt(p) != t:
            bad.append(f'{p} differs from what gen_4292.py writes')
    if md5(rd(REHEARSAL)) != REHEARSAL_RUN_MD5:
        bad.append(f'{REHEARSAL}: not the file that was sent and judged; the README states its result')
    base = split_list(rt(LIST_PATH))[0]
    for v in VERSIONS:
        if not os.path.exists(os.path.join(REPO, DRAFT[v])) or rt(DRAFT[v]) != draft_text(v, base):
            bad.append(f'{DRAFT[v]} differs from what gen_4292.py writes')
    readme = rt(README_PATH)
    a, b = readme.find(BEGIN_LINE), readme.find(END_LINE)
    if a < 0 or readme[a:b + len(END_LINE) + 1] != readme_section(base):
        bad.append('README.md: the gen_4292 section differs from what gen_4292.py makes')
    # the six bodies 20261222120000 pins are what the two migrations before it write; none is written outside this card
    pins = re.findall(r"to_regprocedure\('public\.([^']+)'\)\);\n  IF v IS DISTINCT FROM '([0-9a-f]{32})'", rt(g76.mig_path(V3)))
    before = state(V2)
    if len(pins) != 6 or any(not before[f'function {f}'].startswith(h + ' ') for f, h in pins):
        bad.append(f'{V3}: its pre-check pins are not the six bodies the migrations before it write')
    # the kit's own lists agree with the model (functions, who may execute, triggers)
    kit = rt(f'{KIT}/gen.py')
    names = dict((f, set(re.findall(r"'(\w+)'", g))) for f, g in re.findall(r"\('(pm_[a-z_]+\([^']*\))', \[([^\]]*)\]\)", kit[kit.index('FUNCS_1 = '):kit.index('FUNCS = ')]))
    got = {k[9:]: set() if w.endswith('execute: none') else set(w.split('execute: ')[1].split(',')) for k, w in before.items() if k.startswith('function ')}
    if names != got:
        bad.append("the model's functions and grants are not the kit's FUNCS_1 and FUNCS_2")
    counts = [sum(k.startswith('function ') for k in state(v)) for v in VERSIONS]
    if counts != [16, 30, 36, 37]:
        bad.append(f'functions after each migration: {counts}, recorded on the test database: 16, 30, 36, 37')
    closing = rt(CLOSING)
    if 'pm_decision' in closing or f'-- State after every lane migration through {PREV} ' not in closing or SEQ[CLOSING] != LAST or g75.ENTRIES[-1][1] != CLOSING:
        bad.append(f'{CLOSING}: not the last cumulative post-check, or it names a decision object')
    return bad


def check():
    bad = pin_problems()                       # first: the files below are made from the pinned ones
    bad = bad or static_problems() + list_problems(rt(LIST_PATH))
    print('\n'.join(bad) if bad else f'BACKLOG-4292 card: entries {FIRST}-{LAST}, the reads, the rehearsal call, the four draft lists and the README section match; list md5 {md5(rd(LIST_PATH))}')
    return 1 if bad else 0


put = g75.put


def write(with_list=False):
    base, _, tail = split_list(rt(LIST_PATH))
    bad = pin_problems() + ([] if md5(base) == BASE_MD5 else [f'entries 001-{FIRST - 1} are not the list of BACKLOG-4275'])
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
    """the guard part of a raising read, as SQLite text; what the read finds in the catalogue is the planted table t_got"""
    a, b = sql.index(GOT_OPEN), sql.index(GOT_CLOSE)
    guard = sql[sql.index('WITH\n'):a] + 'got(k, g) AS (SELECT k, g FROM t_got' + sql[b:sql.index(',\nrep(v) AS (')]
    parts = re.split(r"('(?:[^']|'')*')", guard)
    for i in range(0, len(parts), 2):
        t = re.sub(r'\b(?:pg_catalog|public|supabase_migrations)\.', '', parts[i])
        t = re.sub(r'::\w+', '', t)
        parts[i] = re.sub(r'extract\(epoch FROM \(now\(\) - a\.xact_start\)\)', 'a.age_s', t)
    return ''.join(parts) + '\nSELECT d FROM bad ORDER BY d'


SCHEMA = {'schema_migrations': 'version, xmin', 'pg_proc': 'oid, proname, pronamespace, prosrc, xmin', 'pg_class': 'oid, relname, relnamespace', 'pg_roles': 'rolname',
          'pg_constraint': 'oid, conrelid, contype, xmin', 'pg_trigger': 'tgrelid, tgfoid, tgisinternal, xmin', 'internal_roles': 'user_id, role_id', 'admin_role_permissions': 'role_id, permission_id',
          'admin_permissions': 'id, key', 'pm_decisions': 'id', 'pm_decision_comments': 'id', 'pm_decision_events': 'id', 'pm_decision_item_holds': 'id', 'pm_decision_owners': 'user_id',
          'pg_locks': 'pid, relation, mode, granted', 'pg_stat_activity': 'pid, age_s', 't_got': 'k, g'}


def run_guard(sql, st):
    db = sqlite3.connect(':memory:')
    for name, n, f in (('to_regclass', 1, lambda x: x), ('to_regprocedure', 1, lambda x: x), ('strpos', 2, lambda a, b: None if a is None or b is None else a.find(b) + 1),
                       ('left', 2, lambda a, n: a[:n]), ('pg_get_constraintdef', 1, lambda x: x), ('age', 1, lambda x: None if x is None else 1000 - x), ('pg_backend_pid', 0, lambda: 1)):
        db.create_function(name, n, f)
    for t, cols in SCHEMA.items():
        db.execute(f'CREATE TABLE {t} ({cols})')
        rows = st.get(t, [])
        if rows:
            db.executemany(f'INSERT INTO {t} VALUES ({",".join("?" * len(rows[0]))})', rows)
    return [r[0] for r in db.execute(re.sub(r'\bleft\(', '"left"(', to_sqlite(sql)))]


def planted():
    """clean model states: before the card, and after each migration"""
    ledger = [(f'2025{i:010d}', 10) for i in range(ROWS_BEFORE - 1)] + [(PREV, 400)]
    pre = {'schema_migrations': ledger, 'pg_roles': [('authenticator',)], 'internal_roles': [('a', 1), ('b', 1)], 'admin_role_permissions': [(1, 7), (1, 8)], 'admin_permissions': [(7, 'pm.view'), (8, 'x')],
           'pg_proc': [('f_sync', 'sync_item_number_seq', 'public', 'x', 20), ('f_list', 'pm_list_items', 'public', 'FROM pm_backlog_items', 30)],
           'pg_trigger': [('public.pm_backlog_items', 'f_sync', 0, 20), ('public.pm_backlog_items', 'ri', 1, 501)],
           'pg_constraint': [("CHECK (status IN ('open', 'waiting_for_user'))", 'public.pm_backlog_items', 'c', 20), ('CHECK (priority)', 'public.pm_backlog_items', 'c', 20)], 'pg_stat_activity': [(2, 0)]}
    out = {None: pre}
    for i, v in enumerate(VERSIONS):
        out[v] = dict(pre, schema_migrations=ledger + [(x, 500 + 10 * j) for j, x in enumerate(VERSIONS[:i + 1])], t_got=sorted(state(v).items()), pm_decision_owners=[('a',), ('b',)],
                      pg_proc=pre['pg_proc'] + [(WITNESS[x], g76.fname(WITNESS[x]), 'public', 'pm_backlog_items', 500 + 10 * j) for j, x in enumerate(VERSIONS[:i + 1])])
    return out


def guard_cases():
    st = planted()
    pre, P = st[None], rt(PREREAD)
    add = lambda s, t, *rows: dict(s, **{t: s.get(t, []) + list(rows)})
    cut = lambda s, t, n=1: dict(s, **{t: s[t][n:]})
    roles = 'internal_roles is as'
    # (name, sql, state, the only refusal expected ('' = accepted))
    cs = [('pre-read: before the card', P, pre, ''), ('pre-read: a later ledger end', P, dict(pre, schema_migrations=cut(pre, 'schema_migrations')['schema_migrations'] + [('20261229100000', 500)]), f'ledger ends at {PREV}'),
          ('pre-read: one ledger row too few', P, cut(pre, 'schema_migrations'), f'ledger has {ROWS_BEFORE} rows'),
          ('pre-read: an RPC exists', P, add(pre, 'pg_proc', ('q', 'pm_list_decisions', 'public', 'x', 1)), NO_FN[0]), ('pre-read: a helper exists', P, add(pre, 'pg_proc', ('q', 'pm_decision_x', 'public', 'x', 1)), NO_FN[0]),
          ('pre-read: a table exists', P, add(pre, 'pg_class', ('t', 'pm_decisions', 'public')), NO_REL[0]), ('pre-read: no authenticator', P, dict(pre, pg_roles=[('anon',)]), AUTHENTICATOR[0]),
          ('pre-read: a status CHECK without waiting_for_user', P, add(pre, 'pg_constraint', ("CHECK (status <> 'x')", 'public.pm_backlog_items', 'c', 20)), STATUS_CHECK[0]),
          ('pre-read: such a CHECK on another table', P, add(pre, 'pg_constraint', ("CHECK (status <> 'x')", 'public.other', 'c', 20)), ''),
          ('pre-read: a third internal account', P, add(pre, 'internal_roles', ('c', 1)), roles), ('pre-read: one account with two rows', P, dict(pre, internal_roles=[('a', 1), ('a', 1)]), roles),
          ('pre-read: a second role', P, dict(add(pre, 'admin_role_permissions', (2, 7)), internal_roles=[('a', 1), ('b', 2)]), roles), ('pre-read: a role that cannot open Projects', P, dict(pre, admin_role_permissions=[(1, 8)]), roles),
          ('pre-read: an account without a role', P, dict(pre, internal_roles=[('a', 1), ('b', None)]), roles),
          ('pre-read: an old write lock', P, dict(pre, pg_locks=[(7, 'public.pm_backlog_items', 'RowExclusiveLock', 1)], pg_stat_activity=[(7, 60)]), ITEM_LOCK[0]),
          ('pre-read: a short write lock', P, dict(pre, pg_locks=[(7, 'public.pm_backlog_items', 'RowExclusiveLock', 1)], pg_stat_activity=[(7, 1)]), ''),
          ('pre-read: an old read lock', P, dict(pre, pg_locks=[(7, 'public.pm_backlog_items', 'AccessShareLock', 1)], pg_stat_activity=[(7, 60)]), '')]
    two = dict(pre, schema_migrations=cut(pre, 'schema_migrations')['schema_migrations'][:-1] + [('20261222100000', 1), (PREV, 400)])
    cs.append(('pre-read: a 20261222 version in the ledger', P, two, (NO_LED[0], f'ledger ends at {PREV}')))
    for i, v in enumerate(VERSIONS):
        s, Q, n = st[v], rt(POSTCHECK[v]), f'post-check {TAG[v]}'
        led = lambda f: dict(s, schema_migrations=[(a, f(a, x)) for a, x in s['schema_migrations']])
        facts = s['t_got']
        cs += [(f'{n}: as the migrations leave it', Q, s, ''), (f'{n}: a later version', Q, dict(s, schema_migrations=cut(s, 'schema_migrations')['schema_migrations'] + [('20270101100000', 900)]), f'ledger ends at {v}'),
               (f'{n}: one ledger row too few', Q, cut(s, 'schema_migrations'), f'ledger has {ROWS_BEFORE + 1 + i} rows'),
               (f'{n}: an owner too many', Q, add(s, 'pm_decision_owners', ('c',)), OWNER_ROWS[0]), (f'{n}: an extra object', Q, add(s, 't_got', ('function pm_decision_extra()', 'x')), 'function pm_decision_extra() is x, expected absent'),
               (f'{n}: an older function written since', Q, add(s, 'pg_proc', ('f9', 'pm_get_item', 'public', 'pm_backlog_items', 505)), UNTOUCHED[0]),
               (f'{n}: an older trigger function written since', Q, dict(s, pg_proc=[(a, b, c, d, 505 if a == 'f_sync' else x) for a, b, c, d, x in s['pg_proc']]), UNTOUCHED[0]),
               (f'{n}: an older trigger written since', Q, add(s, 'pg_trigger', ('public.pm_events', 'f', 0, 505)), UNTOUCHED[0]),
               (f'{n}: an older CHECK written since', Q, add(s, 'pg_constraint', ('CHECK (x)', 'public.pm_backlog_items', 'c', 505)), UNTOUCHED[0]),
               (f'{n}: decision rows exist', Q, add(s, 'pm_decisions', ('d',)), '')]
        if i:
            cs.append((f'{n}: its ledger row written again', Q, led(lambda a, x: 900 if a == v else x), same_tx(v)[0]))
        cs.append((f'{n}: its witness missing', Q, dict(s, pg_proc=[r for r in s['pg_proc'] if r[0] != WITNESS[v]]), same_tx(v)[0]))
        for k, w in facts:                      # every fact: changed, and missing
            cs += [(f'{n}: {k} changed', Q, dict(s, t_got=[(a, b + 'x' if a == k else b) for a, b in facts]), f'{k} is {w}x, expected'), (f'{n}: {k} missing', Q, dict(s, t_got=[r for r in facts if r[0] != k]), f'{k} is missing')]
        R, m = rt(RB_PREREAD[v]), f'rollback read {TAG[v]}'
        cs += [(f'{m}: nothing in the way', R, s, ''), (f'{m}: a later version', R, add(s, 'schema_migrations', ('20270101100000', 900)), f'ledger ends at {v}'),
               (f'{m}: an object changed', R, dict(s, t_got=[(facts[0][0], 'x')] + facts[1:]), f'{facts[0][0]} is x')]
        cs += [(f'{m}: a row in {t}', R, add(s, t, ('r',)), NO_ROWS[0]) for t in M.TABLES[:4]]
    s, Q = st[V4], rt(POSTREAD)
    cs += [('post-read: after the card', Q, dict(s, t_got=[]), ''), ('post-read: a later version', Q, dict(s, t_got=[], schema_migrations=cut(s, 'schema_migrations')['schema_migrations'] + [('20270101100000', 900)]), f'ledger ends at {V4}'),
           ('post-read: one ledger row too few', Q, dict(cut(s, 'schema_migrations'), t_got=[]), f'ledger has {ROWS_BEFORE + 4} rows'), ('post-read: an owner missing', Q, dict(cut(s, 'pm_decision_owners'), t_got=[]), OWNER_ROWS[0]),
           ('post-read: an older function written since', Q, dict(add(s, 'pg_proc', ('f9', 'pm_get_item', 'public', 'pm_backlog_items', 505)), t_got=[]), UNTOUCHED[0])]
    cs += [(f'post-read: the witness of {v} missing', Q, dict(s, t_got=[], pg_proc=[r for r in s['pg_proc'] if r[0] != WITNESS[v]]), same_tx(v)[0]) for v in VERSIONS]
    return cs


def selftest(green_ok=False):
    import harness_4292card as H
    H.bind(sys.modules[__name__])
    base = split_list(rt(LIST_PATH))[0]
    blk = block_text()
    ls = blk.split('\n')
    files = sql_files()
    flip = lambda path: (lambda p: rd(p)[:900] + b'~' + rd(p)[901:] if p == path else rd(p))
    unmark = lambda p: rd(p).replace(b' marker: pre4292d2\n', b'\n', 1) if p == APPLY[V2] else rd(p)
    returns = {p: t.replace(')::integer::text END AS answer', ')::text END AS answer') if p == POSTCHECK[V2] else t for p, t in files.items()}
    noguard = {p: t.replace(f"    ({sql_lit(ROLE_COUNTS[0])}, {ROLE_COUNTS[1]}),\n", '') if p == PREREAD else t for p, t in files.items()}
    assert unmark(APPLY[V2]) != rd(APPLY[V2]) and returns != files and noguard != files
    cases = [('list: as made', lambda: list_problems(base + blk), ''), ('list: two applies swapped', lambda: list_problems(base + '\n'.join(ls[:3] + [ls[5], ls[4], ls[3]] + ls[6:])), f'entries {FIRST}-{LAST} differ'),
             (f'list: an entry of this card before {FIRST}', lambda: list_problems(base.replace(f'{FIRST - 1}|', ls[3].replace(f'{FIRST + 1}|', f'{FIRST - 1}|') + f'\n{FIRST}|') + blk), f'001-{FIRST - 1}'),
             ('list: the block missing', lambda: list_problems(base), f'no {FIRST}-{LAST} block'), ('list: a rollback listed', lambda: list_problems(base + blk + line(LAST + 1, 'apply', ROLLBACK[V4]) + '\n'), 'must never be listed'),
             ('list: one byte of an apply changed after the list was made', lambda: list_problems(base + blk, flip(APPLY[V1])), f'entries {FIRST}-{LAST} differ'),
             ('list: a later block with its own header', lambda: list_problems(base + blk + f'# Entries {LAST + 1}-{LAST + 1} (x): another block.\n{LAST + 1}|read|x.sql|' + '0' * 32 + '|1\n'), ''),
             ('pins: as written', pin_problems, ''), ('pins: a marker missing', lambda: pin_problems(unmark), 'line 1 has no marker'),
             ('reads: as made', lambda: raise_problems(files) + term_problems(files), ''), ('reads: a post-check that returns its findings as a row', lambda: raise_problems(returns), 'does not end in the SELECT that raises'),
             ('reads: the internal_roles term deleted from the pre-read', lambda: term_problems(noguard), 'its terms are not the ones it must have')]
    cases += [(f'one byte changed: {p}', (lambda q: lambda: pin_problems(flip(q)))(p), 'is not the pinned') for p in (*APPLY.values(), *ROLLBACK.values())]
    guards = guard_cases()
    exact = {n for n, *_ in guards}
    cases += [(n, (lambda s, x: lambda: run_guard(s, x))(sql, st), want) for n, sql, st, want in guards]
    wrong = 0
    for i, (name, f, need) in enumerate(cases):
        if green_ok and i == 1:
            need = ''                 # negative control: a refused case declared acceptable must make the selftest fail
        got = f()
        needs = need if isinstance(need, tuple) else (need,)
        good = not got if not need else (len(got) == len(needs) and all(any(g.startswith(x) for g in got) for x in needs) if name in exact else any(need in g for g in got))
        wrong += not good
        if not good or name not in exact:
            print('ok   ' if good else 'WRONG', name, '->', 'refused: ' + ' | '.join(got)[:170] if got else 'accepted')
    n = 0                             # every term is needed: with its own line made true, the cases that only it refuses are accepted
    for path, terms in ((PREREAD, PRE_TERMS), (POSTREAD, POST_TERMS), *((POSTCHECK[v], check_terms(v)) for v in VERSIONS), *((RB_PREREAD[v], rb_terms(v)) for v in VERSIONS)):
        text = rt(path)
        for k, e in terms:
            row = f"    ({sql_lit(k)}, {e})"
            assert text.count(row) == 1, k
            mutant = text.replace(row, f"    ({sql_lit(k)}, 1)")
            mine = [st for _, sql, st, want in guards if sql == text and isinstance(want, str) and want and k.startswith(want)]
            if k == NO_LED[0]:        # implied by the ledger end whenever it refuses; kept so the refusal names it
                mine = [dict(st, schema_migrations=st['schema_migrations']) for _, sql, st, want in guards if isinstance(want, tuple)]
                if any(NO_LED[0] in run_guard(mutant, st) for st in mine):
                    wrong += 1
            elif not mine or any(run_guard(mutant, st) for st in mine):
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
        import harness_4292card as H
        H.bind(sys.modules[__name__])
        bad = H.judge(open(argv[2], encoding='utf-8').read())
        print('\n'.join(bad) if bad else 'rehearsal: OK (every step as expected, every mutation red where named)')
        return 1 if bad else 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
