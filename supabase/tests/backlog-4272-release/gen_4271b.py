#!/usr/bin/env python3
"""BACKLOG-4271 production release list, sitting B at 500 links a chunk (rulings cd235973, a5cd8ac1). No database access.

Writes:
  RELEASE-LIST.txt         the sitting B block (entries 096 .. the last state read of sitting B), between the base
                           (entries 001-095 and their comments, byte-identical to the lists before it: md5 pinned) and the
                           sitting C block, which gen_4276.py writes after it (run gen_4276.py write afterwards)
  size-read-4271.sql       the size read (kind read): database bytes, cloud_message_links live and dead tuples, heap and
                           per-index bytes, last (auto)vacuum; raises nothing
  chunk-read-4271-500.sql  the arm read for this list (never listed): chunks_needed_500, the quiet columns, the running
                           chunk and final requests
  README.md                the sitting B section, between its gen_4271b begin / end lines
  ../backlog-4271-chunk/DRAFT-ROLLBACK-LIST-130000.txt   the draft rollback list for 20261220130000 (never listed or armed)

  python3 -I gen_4271b.py [write | check | selftest [--control-green-ok]]
"""
import hashlib
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4272-release'
SW = 'supabase/tests/backlog-4271-sw'
PROD = 'supabase/tests/backlog-4263-prod'
LIST_PATH = f'{REL}/RELEASE-LIST.txt'
README_PATH = f'{REL}/README.md'
SIZE_READ = f'{REL}/size-read-4271.sql'
CHUNK_READ = f'{REL}/chunk-read-4271-500.sql'
STATE = f'{REL}/state-read-4271.sql'
VACUUM_READ = f'{REL}/vacuum-read-4271.sql'
ANALYZE = f'{REL}/analyze-after-20261220130000.sql'
DRAFT_RB = 'supabase/tests/backlog-4271-chunk/DRAFT-ROLLBACK-LIST-130000.txt'
RB_130000 = f'{SW}/rollback-20261220130000.sql'
RB_130000_PIN = ('401e46b8a2a676de887299a4e47f56dd', 11452)

md5 = lambda b: hashlib.md5(b if isinstance(b, bytes) else b.encode('utf-8')).hexdigest()


def rdb(p):
    return open(os.path.join(REPO, p), 'rb').read()


def rd(p):
    return rdb(p).decode('utf-8')


# the base: entries 001-095 and their comment lines, byte-identical in develop's list (2,500 B list) and the 1,250 fallback
# list (origin/chore/BACKLOG-4271-prod-release-list-b-fallback1250 98d4e56bd, list md5 8b35748836a0bf8229d14ddf4f06db4e)
BASE_MD5 = '782258f644c460cf8d72741c75519eb6'
B_HEAD = '# Entries 096-'
# entry 096 as listed in both earlier lists (sent, ok)
LINE_096 = '096|read|supabase/tests/backlog-4272-release/state-read-4271.sql|6ccad97ed57e1bfb67c0deb9fd4e086a|9476'
# entry 097: the request the sender logged ok at 097 (attempt 2, fallback list): the sender's `next` skips an entry only
# when an ok attempt's intent has the listed path AND file md5, so 097 must list exactly this file
DONE_097 = (f'{SW}/chunk-1250.sql', 'cd94e595b51088a8c6830fe75527423d', 3450)
CHUNK = f'{SW}/chunk-500-pre.sql'
CHUNK_N = 500
NULL_AT_STOP = 152277        # sort_key_null on production after 097.2 (ruling 6abe7811)
CHUNKS_NEEDED = -(-NULL_AT_STOP // CHUNK_N)    # 305
CHUNK_ENTRIES = 310          # 305 needed + 5: the arm rule allows chunks_needed_500 <= 308
SIZE_EVERY = 50              # a size read before the first chunk sent and after every 50 chunk entries
STOP_BYTES = 1500000000      # ruling 41fea2a0: a disk guard (Free plan: 2 GB disk, read-only at 95%); was 460000000 (a5cd8ac1)
CLOSING = [('apply', f'{SW}/final-20261220120000.sql'), ('read', f'{PROD}/postcheck-20261220120000.sql'), ('read', STATE),
           ('read', f'{PROD}/postcheck-final-4271sw.sql'), ('read', VACUUM_READ), ('apply', f'{SW}/apply-20261220130000.sql'),
           ('read', f'{PROD}/postcheck-20261220130000.sql'), ('apply', ANALYZE), ('read', f'{SW}/reader-plan-read-4271.sql'),
           ('read', f'{PROD}/postcheck-final-x3.sql'), ('read', STATE)]


def entries():
    """[(kind, path)] of sitting B from entry 096"""
    out = [('read', STATE), ('apply', DONE_097[0])]
    for i in range(CHUNK_ENTRIES):
        if i % SIZE_EVERY == 0:
            out.append(('read', SIZE_READ))
        out.append(('apply', CHUNK))
    return out + CLOSING


FIRST = 96
assert CHUNKS_NEEDED <= CHUNK_ENTRIES - 2


def seq_of(role):
    es = entries()
    if role == 'size':
        return [FIRST + i for i, e in enumerate(es) if e[1] == SIZE_READ]
    if role == 'chunk':
        return [FIRST + i for i, e in enumerate(es) if e[1] == CHUNK]
    if role == 'final':
        return FIRST + es.index(CLOSING[0])
    if role == 'x3':
        return FIRST + es.index(CLOSING[5])
    if role == 'last':
        return FIRST + len(es) - 1
    raise KeyError(role)


DEAD_STOP = 61500            # ruling b301a27c: n_dead_tup over this (twice the default autovacuum trigger) = stop
SIZE_KEYS = ('db_bytes', 'n_live_tup', 'n_dead_tup', 'n_tup_upd', 'n_tup_hot_upd', 'heap_bytes', 'total_bytes', 'index_bytes',
             'last_vacuum', 'last_autovacuum', 'autovacuum_count', 'last_autoanalyze')
SIZE_COLS = """s.n_live_tup, s.n_dead_tup, s.n_tup_upd, s.n_tup_hot_upd, s.last_vacuum, s.last_autovacuum, s.autovacuum_count, s.last_autoanalyze,
       pg_catalog.pg_relation_size(s.relid) AS heap_bytes, pg_catalog.pg_total_relation_size(s.relid) AS total_bytes,
       (SELECT jsonb_object_agg(c.relname::text, pg_catalog.pg_relation_size(i.indexrelid))
          FROM pg_catalog.pg_index i JOIN pg_catalog.pg_class c ON c.oid = i.indexrelid
         WHERE i.indrelid = s.relid) AS index_bytes
  FROM pg_catalog.pg_stat_user_tables s
 WHERE s.relid = pg_catalog.to_regclass('public.cloud_message_links');
"""
SIZE_ROW = f"""SELECT now() AS now, pg_catalog.pg_database_size(current_database()) AS db_bytes,
       pg_catalog.pg_database_size(current_database()) > {STOP_BYTES} AS over_stop_line,
       coalesce((SELECT d.n_dead_tup FROM pg_catalog.pg_stat_user_tables d WHERE d.relid = pg_catalog.to_regclass('public.cloud_message_links')), 0) > {DEAD_STOP} AS over_dead_line,
       {SIZE_COLS}"""
SIZE_STOP_BLOCK = f"""DO $size4271stop$
DECLARE x_db bigint := pg_catalog.pg_database_size(current_database()); x_dead bigint; x_v jsonb;
BEGIN
  SELECT jsonb_build_object('db_bytes', x_db, 'n_live_tup', s.n_live_tup, 'n_dead_tup', s.n_dead_tup, 'n_tup_upd', s.n_tup_upd,
           'n_tup_hot_upd', s.n_tup_hot_upd, 'heap_bytes', pg_catalog.pg_relation_size(s.relid),
           'total_bytes', pg_catalog.pg_total_relation_size(s.relid),
           'index_bytes', (SELECT jsonb_object_agg(c.relname::text, pg_catalog.pg_relation_size(i.indexrelid))
                             FROM pg_catalog.pg_index i JOIN pg_catalog.pg_class c ON c.oid = i.indexrelid WHERE i.indrelid = s.relid),
           'last_vacuum', s.last_vacuum, 'last_autovacuum', s.last_autovacuum, 'autovacuum_count', s.autovacuum_count,
           'last_autoanalyze', s.last_autoanalyze),
         s.n_dead_tup
    INTO x_v, x_dead
    FROM pg_catalog.pg_stat_user_tables s
   WHERE s.relid = pg_catalog.to_regclass('public.cloud_message_links');
  -- no statistics row (x_v NULL) or a NULL n_dead_tup: the dead-tuple term counts it as 0 and the answer says so; only the
  -- two terms below can raise
  x_v := coalesce(x_v, jsonb_build_object('db_bytes', x_db)) || jsonb_build_object('stats_row', x_v IS NOT NULL, 'n_dead_tup_null', x_dead IS NULL);
  IF x_db > {STOP_BYTES} OR coalesce(x_dead, 0) > {DEAD_STOP} THEN
    RAISE EXCEPTION 'SIZE READ 4271 STOP: database bytes over {STOP_BYTES} or n_dead_tup over {DEAD_STOP}: %', x_v::text;
  END IF;
END
$size4271stop$;
"""
SIZE_TEXT = f"""-- size-read-4271.sql  (BACKLOG-4272 release list, sitting B at 500; kind read; read-only)
-- Before the first chunk request sent and after every {SIZE_EVERY} chunk entries. RAISES (so the sender deletes the arm) when
-- the database holds more than {STOP_BYTES:,} bytes or cloud_message_links has more than {DEAD_STOP:,} dead tuples (twice the
-- default autovacuum trigger: autovacuum is not keeping up), rulings a5cd8ac1 and b301a27c. The error text carries every
-- value. A missing statistics row or a NULL n_dead_tup counts as 0 for the dead-tuple term and is reported. Nothing else
-- raises. Otherwise one row: the same values. Writes nothing. The same row without the raise: chunk-read-4271-size.sql.
{SIZE_STOP_BLOCK}
{SIZE_ROW}"""

TWIN_PATH = f'{REL}/chunk-read-4271-size.sql'
TWIN_TEXT = f"""-- chunk-read-4271-size.sql  (BACKLOG-4272 release list, sitting B at 500; NOT a list entry; read-only)
-- The size read's row without its raise, sent outside the sender: before the arm, and after a size read raised (resume only
-- on the coordinator's word, when last_autovacuum has advanced and over_stop_line and over_dead_line are both false).
-- One SELECT, one row. Writes nothing; never raises.
{SIZE_ROW}"""

CHUNK_READ_TEXT = f"""-- chunk-read-4271-500.sql  (BACKLOG-4272 release list, sitting B at 500; NOT a list entry; read-only)
-- Sent outside the sender, as a read-only query, each time fresh: immediately before the arm, after any stop during the
-- chunk requests, and before resolving a chunk entry.
-- Arm only if: quiet (links_last and msgs_last more than 10 minutes before now; api_active, idle_tx, waiting all 0);
-- null_without_message = 0; null_message_key = 0; chunks_needed_500 <= {CHUNK_ENTRIES - 2} ({CHUNK_ENTRIES} chunk entries less 2).
-- chunk_running / final_running: backends other than this one, not idle, whose query text holds the chunk or final
-- marker (on line 1 of those files). Resolve or re-send only while both are 0.
-- One SELECT, one row. Writes nothing.
SELECT now() AS now,
       pg_catalog.pg_database_size(current_database()) AS db_bytes,
       (SELECT count(*) FROM public.cloud_message_links) AS links,
       (SELECT count(*) FROM public.cloud_message_links l WHERE l.sort_at IS NULL) AS sort_key_null,
       (SELECT count(*) FROM public.cloud_message_links l
         WHERE l.sort_at IS NULL AND NOT EXISTS (SELECT 1 FROM public.cloud_messages m WHERE m.id = l.cloud_message_id)) AS null_without_message,
       (SELECT count(*) FROM public.cloud_message_links l JOIN public.cloud_messages m ON m.id = l.cloud_message_id
         WHERE l.sort_at IS NULL AND coalesce(m.sent_at, m.received_at, m.created_at) IS NULL) AS null_message_key,
       (SELECT ceil(count(*) / {CHUNK_N}.0)::int FROM public.cloud_message_links l WHERE l.sort_at IS NULL) AS chunks_needed_500,
       (SELECT count(*) FROM pg_stat_activity a
         WHERE a.pid <> pg_backend_pid() AND a.state <> 'idle' AND a.query LIKE '%' || 'chunk' || '4271bpre' || '%') AS chunk_running,
       (SELECT count(*) FROM pg_stat_activity a
         WHERE a.pid <> pg_backend_pid() AND a.state <> 'idle' AND a.query LIKE '%' || 'final' || '4271sk' || '%') AS final_running,
       (SELECT max(l.updated_at) FROM public.cloud_message_links l) AS links_last,
       (SELECT max(m.updated_at) FROM public.cloud_messages m) AS msgs_last,
       (SELECT count(*) FROM pg_stat_activity a WHERE a.usename = 'authenticator' AND a.state = 'active') AS api_active,
       (SELECT count(*) FROM pg_stat_activity a WHERE a.state LIKE 'idle in transaction%') AS idle_tx,
       (SELECT count(*) FROM pg_locks k WHERE NOT k.granted) AS waiting;
"""

OWN_FILES = {SIZE_READ: SIZE_TEXT, CHUNK_READ: CHUNK_READ_TEXT, TWIN_PATH: TWIN_TEXT}


def file_bytes(p, override=None):
    if override and p in override:
        return override[p].encode('utf-8')
    return rdb(p)


def line(n, k, p, override=None):
    b = file_bytes(p, override)
    return f'{n:03d}|{k}|{p}|{md5(b)}|{len(b)}'


def block_text(override=None):
    es = entries()
    last = FIRST + len(es) - 1
    head = (f"# Entries {FIRST:03d}-{last:03d} (BACKLOG-4271 20261220120000 as {CHUNK_ENTRIES} chunk requests of {CHUNK_N} with the count "
            f"before t0, size reads before the first and after every {SIZE_EVERY}, and a final request, then a vacuum read, 20261220130000, "
            "the ANALYZE and the reader-plan read): sitting B at 500, on a new arm. See README.md in this folder.\n"
            f"# 096 and 097 are the entries already ok in the earlier sitting-B lists (097: the 1,250 request logged ok as 097.2); the "
            "sender skips them.\n"
            f"# Made by {REL}/gen_4271b.py write; its check recomputes md5 and bytes.\n")
    return head + '\n'.join(line(FIRST + i, k, p, override) for i, (k, p) in enumerate(es)) + '\n'


def split(text):
    """(base, b block, c block)"""
    i = text.find('\n' + B_HEAD)
    assert i >= 0, 'no sitting B header'
    j = text.find('\n# Entries ', i + 1)
    while j >= 0 and 'sitting C' not in text[j:text.find('\n', j + 1)]:
        j = text.find('\n# Entries ', j + 1)
    return text[:i + 1], text[i + 1:j + 1] if j >= 0 else text[i + 1:], text[j + 1:] if j >= 0 else ''


def draft_rollback(list_text):
    """entries through the 130000 apply unchanged, then a state read, the 130000 rollback, a state read"""
    out, x3 = [], seq_of('x3')
    for ln in list_text.split('\n'):
        if ln and not ln.startswith('#') and int(ln.split('|')[0]) > x3:
            break
        out.append(ln)
    rows = [line(x3 + 1, 'read', STATE), line(x3 + 2, 'apply', RB_130000), line(x3 + 3, 'read', STATE)]
    head = (f"# DRAFT-ROLLBACK-LIST-130000.txt (generated by {REL}/gen_4271b.py; do not hand-edit). DRAFT: NOT a release list, never\n"
            f"# armed, never referenced by RELEASE-LIST.txt. Used only on the coordinator's read of a red 130000 post-check: then it is\n"
            f"# copied over RELEASE-LIST.txt on a branch, committed, and armed from that commit on the coordinator's read. Entries\n"
            f"# 001-{x3:03d} are RELEASE-LIST.txt's, unchanged; {x3 + 1:03d} state read, {x3 + 2:03d} the 130000 rollback, {x3 + 3:03d} state read.\n")
    return head + '\n'.join(out) + '\n' + '\n'.join(rows) + '\n'


# ------------------------------------------------------------------------------------------------ README section
# the rehearsal of the earlier (2,500) list, unchanged from the README before this section was generated
REHEARSAL = "### Test-database rehearsal (written, not sent; each send needs the coordinator's go)\n\nThe same bytes are sent to the test database: each `SW/rehearsal/send-*.sql` file is the request body with the prefix\nalready applied. Order: 0, 3, 1, 2a with 2b, 4, 3b, 5. 5 only after 3b has passed.\n\n| file | proves | does not prove | expected answer | expected time |\n|---|---|---|---|---|\n| `send-0-pre-read.sql` | the test database state the others rely on | anything about a send | one row: `sort_at_not_null` true, `sort_key_null` 0, `writer_at_20261220110000` true, `ledger_20261220120000` true, `track_activity_query_size` | under 1 s |\n| `send-3-one-transaction.sql` | one request is one transaction (SET LOCAL holds; `now()` is the request start) | anything about the chunk | `lt` = `3s`, `gap_ms` >= 200 | about 0.2 s |\n| `send-1-chunk-2500-noop.sql` | the chunk request on PostgreSQL 17: pre-check on a real catalog, the returned row, `update_ms` and `in_db_ms` against wall time | timing at production size, the updated counter with real NULL keys, the short-chunk term | `chunk` = `updated` 0, `null_after` 0, `limit` 2500 | under 1 s |\n| `send-2a-marked-sleep.sql` + `send-2b-marker-read.sql` (2b while 2a runs) | where a line-1 marker sits in `pg_stat_activity.query` for a request sent this way | the value on production (compare `track_activity_query_size`) | 2b: `marker_pos` about 43, `query_len` = the body length, `track_activity_query_size` | 2a 20 s; 2b under 1 s |\n| `send-4-stop0.sql` | the stop path and its message (limit 0 ms) | timing; the short-chunk term | P0001 `CHUNK 20261220120000 STOPPED, rolled back: ...` | under 1 s |\n| `send-3b-one-transaction.sql` | one request is one transaction: the `SET LOCAL` still holds on the last statement and `now()` is the request start, 0.2 s before `clock_timestamp()` | anything about the chunk | `lt` = `3s` AND `gap_ms` >= 200 | about 0.2 s |\n| `send-5-final-envelope.sql` | the final request's checks run and its ledger INSERT is accepted | the red path (no NULL keys to plant) | P0001 `REHEARSAL-ANSWER {...}`, `ledger_row` true | under 1 s |\n\n`send-3b` can fail. If each statement ran in its own transaction, the `SET LOCAL` would have ended with the first\nstatement, so `lt` would not be `3s` (the session default), and `now()` would be that last statement's own start, so\n`gap_ms` would be near 0 (the sleep is in an earlier statement). Either term failing stops the sequence before `send-5`.\n`send-3` was sent first and answered `lt` `3s`, `gap_ms` 0; its gap term, `statement_timestamp() - now()`, is 0 by\nconstruction inside one query message, so it could not fail and is superseded by `send-3b` (its `lt` term still counts).\n\n`send-1` writes nothing because the test database's `sort_at` is NOT NULL (20261220130000 is applied there), so no\nNULL key can exist; `send-0` shows it before `send-1` is sent. `send-4` and `send-5` refuse unless the database is\nthe test database.\n\n"
R_BEGIN = '<!-- gen_4271b begin: generated by supabase/tests/backlog-4272-release/gen_4271b.py; do not hand-edit -->'
R_END = '<!-- gen_4271b end -->'
GROWTH = ("Measured on the test database's 90,000-link copies (BACKLOG-4271 chunk kit, call k3: ten 500-link chunks, fillfactor\n"
          "100, the current statement; cc-k3.sql, answers of 2026-12-24): per 500-link chunk the heap grew 20 pages (163,840 B), the\n"
          "indexes about 6 pages (pkey 2.2, uq 1.5, deal 1.9, owner 0.5, removed 0), about 26 pages (about 214 kB) in all, with about\n"
          "383 kB of WAL, 25-30 pages dirtied, 0% HOT and 6.0-6.1 WAL records a row. At 305 chunks that is about 65 MB before any\n"
          "space is reused, plus the 130000 index. The copy's rows are about production's width (26.0 links a page against 25.5).\n"
          "Reuse: in the rolled-back order (call d1) the space a rolled-back 2,500 chunk wrote was NOT reused by the chunks after it\n"
          "in the same transaction: each 1,250 chunk still grew the heap 50 pages, as in k2. That space is reusable only after a\n"
          "vacuum records it as free. The mechanism of reuse after autovacuum is UNTRACED: no call measured it; it is PostgreSQL's\n"
          "documented behavior (vacuum marks dead tuples' space free for new rows; files do not shrink), not observed here.\n"
          "\nWhat to expect on production (estimates; reuse UNTRACED):\n"
          "- Autovacuum should trigger at about 30,516 dead tuples (50 + 0.2 x 152,328). From 7,564 before the first 500 chunk that\n"
          "  is around chunk 46, before the size read at 149. Whether it runs then, and how much space it returns, is UNTRACED.\n"
          "- If it never runs, the read at 200 sees about 57,564 dead tuples and the read at 251 about 82,564: it raises on the\n"
          "  dead-tuple term there.\n"
          "- Database size at the end of the fill, 130000 index included (its part, about 9-12 MB, is an estimate): about 492-495 MB\n"
          "  with no reuse, about 450-455 MB with reuse after each autovacuum. Both are far under the bytes term.\n"
          "\nWhat the size read's two terms guard:\n"
          f"- **Database bytes over {STOP_BYTES:,}: the disk.** The Free plan has a fixed 2 GB disk; at 95% disk usage Supabase puts\n"
          "  the database into read-only mode, and a full disk stops PostgreSQL (Supabase docs, \"Understanding Database and Disk\n"
          "  Size\"). The write-ahead log (WAL) uses the same disk, grows during heavy writes, and can pass the default\n"
          "  `max_wal_size` of 1 GB. This term reads database bytes only: it does not see WAL, so it is not proof of free disk.\n"
          f"- **Dead tuples over {DEAD_STOP:,}: bloat.** Autovacuum is not keeping up with the fill.\n"
          "- **Neither term protects the organization's 500 MB database-size quota.** That is a billing quota summed over the\n"
          "  organization's projects and averaged over the billing period; it does not trigger read-only mode. Production plus the\n"
          "  test project already exceed it before this sitting. That is the owner's plan decision, not a stop rule here.\n")


def readme_section():
    es = entries()
    sz, ch = seq_of('size'), seq_of('chunk')
    fin = seq_of('final')
    rows = ['| 096 | read | `state-read-4271.sql`: state read opening sitting B (already ok; skipped) |',
            f'| 097 | apply | `SW/chunk-1250.sql` md5 `{DONE_097[1]}`: the 1,250 request already ok (097.2); skipped by `next` |']
    k = 0
    while k < len(ch):
        a, b = ch[k], ch[min(k + SIZE_EVERY, len(ch)) - 1]
        rows.append(f'| {a - 1:03d} | read | `size-read-4271.sql`: size read (stop line {STOP_BYTES:,} bytes) |')
        rows.append(f'| {a:03d}-{b:03d} | apply | `SW/chunk-500-pre.sql` x{b - a + 1} |')
        k += SIZE_EVERY
    names = ['`SW/final-20261220120000.sql` (the final request): pre-check, post-check (no NULL, no mismatch), ledger row',
             '`../backlog-4263-prod/postcheck-20261220120000.sql`: post-check of 20261220120000', '`state-read-4271.sql`: read-back of the fill',
             '`../backlog-4263-prod/postcheck-final-4271sw.sql`: final, state through 20261220120000',
             '`vacuum-read-4271.sql`: dead and live rows, vacuum and analyze times (information only)',
             '`SW/apply-20261220130000.sql` (the 130000 apply: NOT NULL, index and reader)',
             '`../backlog-4263-prod/postcheck-20261220130000.sql`: post-check of the 130000 apply',
             '`analyze-after-20261220130000.sql`: `ANALYZE public.cloud_message_links;`',
             '`SW/reader-plan-read-4271.sql`: raises unless the reader uses `cloud_message_links_deal_sort_idx`',
             '`../backlog-4263-prod/postcheck-final-x3.sql`: final, state through 20261220130000', '`state-read-4271.sql`: state read after the last apply']
    for i, ((kd, _), nm) in enumerate(zip(CLOSING, names)):
        rows.append(f'| {fin + i:03d} | {kd} | {nm} |')
    return f"""{R_BEGIN}
## Entries 096-{seq_of('last'):03d}: sitting B at 500 links a chunk (20261220120000 as chunk requests and a final request, then 20261220130000, an ANALYZE and a reader-plan read)

On a new arm, at a quiet moment inside the window the coordinator names. `SW` = `../backlog-4271-sw`. Rulings cd235973
and a5cd8ac1 (BACKLOG-4271). Entries 001-096 are byte-identical to the earlier lists (the 2,500 list and the 1,250
fallback list, 98d4e56bd); 001-097 are already ok.

| entry | kind | file |
|---|---|---|
""" + '\n'.join(rows) + f"""

Size reads: {', '.join(f'{s:03d}' for s in sz)}. Chunk entries: {CHUNK_ENTRIES} ({CHUNKS_NEEDED} needed for {NULL_AT_STOP:,} NULL keys at
500, plus {CHUNK_ENTRIES - CHUNKS_NEEDED}). `SW/apply-20261220120000.sql` (the whole fill in one statement) is not listed.

### What the sender does at 097 and 098

- **097** is `SW/chunk-1250.sql` at its md5 `{DONE_097[1]}`: the sender's log holds an ok attempt (097.2) whose
  intent has this path and md5, so `next` counts 097 done and never sends it. Any other file listed at 097 would be
  sent once (harmless: every chunk request is NULL-only), so the list keeps the one that is done.
- **098** is the first size read. The log holds 098.1, a refused 1,250 chunk from an arm that no longer exists. Results are
  keyed by entry number, not by file: under the new arm that refusal is older than the arm, so `next` sends 098 as
  attempt 098.2 (the size read). No `resolve` is needed.

### Why 500 links, and the count before t0

Production (sitting B, statistics only, ruling cd235973): the chunk UPDATE was not read-cold (11 reads against 131,162
hits), about 6 WAL records a row (non-HOT), 4,295 full-page images in 5,000 rows; the full NULL count cost about 0.7 s a
chunk inside the 3,000 ms window. The three UPDATE statements took about 685, 1,390 and 2,464 ms (pg_stat_statements:
mean 1,513, sum 4,539); the 1,390 is the committed 1,250 chunk (097.2: 2,101.9 ms less its 690.7 ms count), the pairing of
the other two with the 2,500 and the second 1,250 request is not known. Scaled by rows, a 500 chunk's UPDATE is at most
about 1.0 s (2,464 / 1,250 x 500) for the early chunks. Late chunks cost more (estimate, UNTRACED): the UPDATE picks its
500 NULL rows by a scan from the first heap page, so each chunk first reads the pages earlier chunks already filled; on the
copies the buffer hits rose about 20 a 500 chunk. At production's count rate (0.1158 ms a page) the last chunks may pay up
to about 0.7 s more inside the window, until a vacuum clears the filled pages. Expect `update_ms` to climb through the
sitting; the 3,000 ms bound still stops a chunk that runs over. Every request
now counts the NULL keys BEFORE t0 and before its UPDATE, when it holds no row lock; `null_after` = `null_before` -
`updated`; the 3,000 ms bound still times from just before the UPDATE to the end of the request.

keepr-test timings do not transfer to production: the test copies ran the UPDATE about 25-35 times faster per row (the
committed 1,250 chunk: about 1.11 ms a row from pg_stat_statements, against 0.033-0.042 ms on the copy) and the count
14-21 times faster per heap page (0.1158 ms against 0.0056-0.0081). Only ratios between chunk sizes and between
statement shapes carry over.

### Growth per chunk and reuse of space

{GROWTH}
### The chunk requests

Every chunk request is the same file: NULL-only, so a re-send, or a send after the last NULL is gone, changes nothing.
Each one refuses unless 20261220110000 is applied, counts the NULL keys and notes the time, runs the UPDATE as its own
statement, and then raises, rolling the whole request back, when more than 3,000 ms have passed since just before the
UPDATE or when it updated fewer than 500 links while NULL keys remain (`null_before` - `updated` > 0). Otherwise it answers
one row: `chunk` = `updated`, `null_before`, `null_after`, `update_ms`, `in_db_ms`, `limit`. A chunk after the last NULL
is gone answers `updated` 0 and `null_after` 0: expected, not a stop.

**Arm only if** `chunk-read-4271-500.sql` (sent outside the sender immediately before the arm) shows: quiet (as below);
`null_without_message` = 0; `null_message_key` = 0; `chunks_needed_500` <= {CHUNK_ENTRIES - 2} ({CHUNK_ENTRIES} entries less 2); and
`chunk-read-4271-size.sql` shows `over_stop_line` and `over_dead_line` both false. Otherwise do not arm; the coordinator
decides.

Send no chunk request at minutes :20-:30 of any hour, nor between 03:30 and 04:40 UTC. A run of about {len(es) - 2}
requests crosses those windows: the operator pauses (runs no `next`) and resumes after the window. Nothing in the list
changes for a pause: the arm stays (it expires at its own time, 12 h at most: re-arm on the same list if it does),
and `next` continues with the first entry without an ok result.

After every chunk `next`, before the next one, the operator reads both the answer (`update_ms`, `in_db_ms`, `updated`,
`null_before`, `null_after`) and the result (`elapsed_ms`). After every size read that answers: `db_bytes`, `n_dead_tup`,
`last_autovacuum`.

### Stop rules for the chunk requests

- **A size read that raises: stop and report.** It raises (`P0001 SIZE READ 4271 STOP: ...`, every value in the error
  text) when the database holds more than {STOP_BYTES:,} bytes (the disk guard) or `cloud_message_links` has more than
  {DEAD_STOP:,} dead tuples (the bloat guard: twice the default autovacuum trigger of about 30,755). The sender records it as
  refused and deletes the arm itself. A missing statistics row or a NULL `n_dead_tup` counts as 0 for the dead-tuple
  term and is reported (`stats_row`, `n_dead_tup_null`); nothing else raises. Which term raised decides what comes next:
  - **Dead tuples only:** it can clear by itself once autovacuum runs. Resume only on the coordinator's word, after a fresh
    `chunk-read-4271-size.sql` (outside the sender; the same values, never raises) shows `last_autovacuum` later than in
    the raise and `over_stop_line` and `over_dead_line` both false.
  - **Database bytes (alone or with dead tuples):** it cannot clear by waiting. Vacuum makes space reusable but does not
    normally shrink the files. Do not wait for autovacuum: it needs the coordinator's ruling.
- **Resuming after a raise at entry N:** a new arm on the same list, then `next`. The sender sends entry N again as
  attempt N.2: its refusal is older than the new arm, so it does not block (keepr-prod-apply.js: a non-ok last result
  blocks only when its time is at or after the arm's creation; test T10). That second size read raises again if either
  condition still holds. There is no separate pause rule.
- A chunk that raises (over 3,000 ms since just before its UPDATE, or short with NULLs left) is refused and rolled
  back; the sender deletes the arm. Stop. Send `chunk-read-4271-500.sql` and report. Resume only on the coordinator's word.
- A chunk whose `elapsed_ms` is over 6,000 with an ok result: stop, delete the arm by hand, send
  `chunk-read-4271-500.sql`, report. Same resume rule.
- Any other refusal: stop and report; the arm is already deleted.
- A stop leaves the fill part-done: the keys set so far stay, no ledger row is written. Nothing reads them before
  20261220130000; the rollback files below still apply.

### No known result on a chunk request

1. Do not run `next`; the arm is already deleted.
2. Send `chunk-read-4271-500.sql` until `chunk_running` = 0 (the marker `chunk4271bpre500` is on line 1 of the file).
3. Compare its `sort_key_null` with the reference: the previous chunk entry's `null_after` (a size read between them
   changes nothing), or, for the first chunk of an arm, the `sort_key_null` of the chunk read taken before that arm.
   Lower by exactly min(500, reference) means the chunk committed: `resolve <seq> applied`. Equal means it rolled back:
   `resolve <seq> not-applied`. Anything else (a concurrent writer): report and wait. At 0 NULLs both read equal:
   `not-applied`.
4. On the coordinator's go: new arm, `state`, then the `resolve` from step 3 with `--read` on that state answer, then
   `next`. After `not-applied` the sender sends the entry again.

A size read with no known result is a read: `resolve <seq> not-applied` after a state read, then `next` sends it again.
A refusal with 55P03 or 40P01 (lock or deadlock) is a separate case: the sender keeps the arm for one re-send of that
entry after a state read and `resolve <seq> --read <state answer>`.

The final request follows the sitting A rule: send `marker-read-4271.sql` until its `running` count is 0, then read
the ledger for 20261220120000; the final request refuses a second send once committed, on its own ledger row.

### Preconditions for sitting B

- **B1.** Chunk size 500 with the count before t0 (ruling a5cd8ac1). The 130000 apply's lock window was measured on a
  90,000-link copy (328.6 ms and 271.4 ms), not at production size; the figure at production size is an estimate.
- **B2.** Sitting A finished with an ok 095; 096 and 097 are ok.
- **B3.** The quiet gate passes immediately before the first chunk sent ({ch[0]:03d}) and again immediately before the 130000
  apply ({seq_of('x3'):03d}).
- The vacuum read before the 130000 apply is information only: it is not a gate.
- The draft rollback list for 20261220130000 is `../backlog-4271-chunk/DRAFT-ROLLBACK-LIST-130000.txt` (written by this
  generator; never listed, never armed): entries through the 130000 apply unchanged, then a state read,
  `SW/rollback-20261220130000.sql` (md5 `{RB_130000_PIN[0]}`, {RB_130000_PIN[1]:,} bytes) and a state read.

### The quiet gate before the first chunk and before the 130000 apply

The gate is `quiet-read-4271.sql` (or the same columns in `chunk-read-4271-500.sql`), a read-only query sent outside the
sender immediately before the `next` that sends {ch[0]:03d}, and again immediately before the `next` that sends the 130000
apply. Not before every chunk. Every time, fresh.

Quiet means all of: the last write to `cloud_message_links` and to `cloud_messages` is more than 10 minutes old; no active
API session (`api_active` = 0); no session idle in a transaction (`idle_tx` = 0); no waiting lock (`waiting` = 0). Not
quiet: do not send. Wait and read again, or delete the arm.

### The ANALYZE file

`analyze-after-20261220130000.sql` is kind `apply`: it writes planner statistics. It writes no ledger row and changes no
definition. The last state read reports `last_analyze`.

### The reader-plan read

In its own request after the 130000 apply committed and after the ANALYZE. Red (the plan does not use
`cloud_message_links_deal_sort_idx`, or the index is not valid): hold and read; no rollback; report.

### Stop rules after the chunk requests

- **A red POST-CHECK (the 120000 or the 130000 post-check): stop.** No rollback until the coordinator has read the
  answer. For the 130000 post-check, the draft rollback list for 20261220130000 is the path, on the coordinator's read.
- **A red FINAL (final-4271sw, final-x3) or a red reader-plan read: hold and read.** No rollback; report it.
- **A red final request** (a NULL or a mismatch left, or the pre-check): nothing applied; stop; report.
- Rollback order for sitting B (each in its own list PR): `SW/rollback-20261220130000.sql`, then
  `SW/rollback-20261220110000.sql` (also removes 20261220120000), then the sitting A order above. Keys filled by the
  chunks stay until `rollback-20261220110000.sql` drops the column; nothing else needs undoing.

### No known result on the 130000 apply or the ANALYZE

The rule of sitting A applies: send `marker-read-4271.sql` until the entry's `running` count is 0 (markers
`pre4271x3`, `analyze4271x3`, each on line 1). The 130000 apply refuses a second send once committed, on its own ledger
row. The ANALYZE writes no ledger row and is repeatable: `resolve <seq> applied` if `last_analyze` of
`cloud_message_links` is later than its intent time, otherwise `resolve <seq> not-applied` and `next`.

### Never listed (sitting B)

- `quiet-read-4271.sql`, `chunk-read-4271.sql`, `chunk-read-4271-500.sql`, `chunk-read-4271-size.sql` and
  `marker-read-4271.sql`: sent outside the sender. The test fails if any is listed.
- `SW/apply-20261220120000.sql`, `SW/chunk-2500.sql` (no longer listed), `SW/rehearsal/*`, the harness, timing, probe and
  two-session files, the rollbacks and `readback-after-rollback-*`.

{REHEARSAL}
`chunk-500-pre.sql` itself has not been sent to any database: the rehearsal above sent the 2,500 request, and the chunk
kit (`../backlog-4271-chunk`, call x1) measured the count-before-t0 shape on a copy, not this file's bytes.

{R_END}
"""


def readme_with(text):
    if R_BEGIN in text:
        a, b = text.index(R_BEGIN), text.index(R_END) + len(R_END) + 1
        return text[:a] + readme_section() + text[b:]
    a = text.index('## Entries 096-')
    b = text.index('<!-- gen_4276 begin')
    return text[:a] + readme_section() + '\n' + text[b:]


# ------------------------------------------------------------------------------------------------ checks
def list_problems(text, override=None):
    bad = []
    base, blk, c = split(text)
    if md5(base) != BASE_MD5:
        bad.append(f'the base (entries 001-095 and their comments) md5 {md5(base)} is not {BASE_MD5}')
    if blk != block_text(override):
        bad.append('the sitting B block differs from what gen_4271b.py writes')
    lines = [ln for ln in blk.split('\n') if ln and not ln.startswith('#')]
    if not lines or lines[0] != LINE_096:
        bad.append('entry 096 is not the line of the earlier lists')
    if len(lines) < 2 or lines[1].split('|')[2:5] != [DONE_097[0], DONE_097[1], str(DONE_097[2])]:
        bad.append('entry 097 is not chunk-1250.sql at the md5 the sender logged ok')
    es = [ln.split('|') for ln in lines]
    chunks = [int(e[0]) for e in es if e[2] == CHUNK]
    sizes = [int(e[0]) for e in es if e[2] == SIZE_READ]
    if len(chunks) != CHUNK_ENTRIES or CHUNKS_NEEDED > len(chunks) - 2:
        bad.append(f'{len(chunks)} chunk entries; the arm rule needs at least {CHUNKS_NEEDED + 2}')
    want_sizes = [chunks[i] - 1 for i in range(0, len(chunks), SIZE_EVERY)] if chunks else []
    if sizes != want_sizes or any(e[1] != 'read' for e in es if e[2] == SIZE_READ):
        bad.append(f'size reads at {sizes}, not before the first chunk and after every {SIZE_EVERY} chunk entries ({want_sizes})')
    seqs = [int(e[0]) for e in es]
    if seqs != list(range(FIRST, FIRST + len(seqs))):
        bad.append('sitting B entries are not numbered in order')
    if [(e[1], e[2]) for e in es[-len(CLOSING):]] != CLOSING:
        bad.append('the closing entries are not final, post-check, state, final-4271sw, vacuum, 130000, post-check, ANALYZE, reader-plan, final-x3, state')
    for e in es:
        b = file_bytes(e[2], override)
        if e[3] != md5(b) or e[4] != str(len(b)):
            bad.append(f'{e[0]}: md5 or bytes of {e[2]} are not the file\'s')
    return bad


def chunk_problems(text):
    """the chunk-500-pre rules (the release-list test checks the same from the git blob)"""
    bad = []
    upd = ("UPDATE public.cloud_message_links l SET sort_at = coalesce(m.sent_at, m.received_at, m.created_at)\n"
           "  FROM public.cloud_messages m\n WHERE m.id = l.cloud_message_id\n"
           f"   AND l.id IN (SELECT id FROM public.cloud_message_links WHERE sort_at IS NULL LIMIT {CHUNK_N})\n   AND l.sort_at IS NULL;\n")
    if text.count('\n\n' + upd + '\n') != 1:
        bad.append('the UPDATE is not the ruled statement at LIMIT 500, as its own paragraph')
    cnt = 'SELECT count(*) INTO n_before FROM public.cloud_message_links l WHERE l.sort_at IS NULL;'
    t0 = "set_config('keepr4271.chunk_t0', pg_catalog.clock_timestamp()::text, true)"
    u = text.find(upd)
    if text.count(cnt) != 1 or not (0 <= text.find(cnt) < text.find(t0) < u) or re.search(r'count\(\*\)', text[u:]):
        bad.append('the NULL count is not once, before t0 and before the UPDATE, with none after it')
    if f"  IF ms_upd > 3000 OR (n_upd < {CHUNK_N} AND n_null > 0) THEN" not in text or '  n_null := n_before - n_upd;\n' not in text:
        bad.append('the 3,000 ms bound or the short-chunk term on null_before - updated is not as ruled')
    l1 = text.split('\n', 1)[0]
    if not l1.endswith(' marker: chunk4271bpre500'):
        bad.append('the marker chunk4271bpre500 is not at the end of line 1')
    return bad


def size_problems(text):
    """the size read raises on exactly the two ruled terms, reports every value in the error, and raises nothing else"""
    bad = []
    body = '\n'.join(ln for ln in text.split('\n') if not ln.lstrip().startswith('--'))
    if f"  IF x_db > {STOP_BYTES} OR coalesce(x_dead, 0) > {DEAD_STOP} THEN\n" not in body:
        bad.append(f'the raise is not on database bytes > {STOP_BYTES} OR coalesce(n_dead_tup, 0) > {DEAD_STOP}')
    raises = re.findall(r'(?i)\bRAISE\b[^;]*;', body)
    if len(raises) != 1 or not raises[0].endswith(": %', x_v::text;") or 'EXCEPTION' not in raises[0]:
        bad.append('not exactly one RAISE EXCEPTION, carrying x_v')
    for k in SIZE_KEYS:
        if f"'{k}', " not in body.split('INTO x_v, x_dead')[0]:
            bad.append(f'the raise does not report {k}')
    if 'x_v := coalesce(x_v, ' not in body or "'n_dead_tup_null', x_dead IS NULL" not in body:
        bad.append('a missing statistics row or NULL n_dead_tup is not handled as 0 and reported')
    if not body.rstrip().endswith("WHERE s.relid = pg_catalog.to_regclass('public.cloud_message_links');") or 'AS over_dead_line' not in body:
        bad.append('the answer row is not the last statement')
    return bad


def files(list_text=None):
    lt = list_text if list_text is not None else rd(LIST_PATH)
    base, _, c = split(lt)
    new_list = base + block_text(OWN_FILES) + c
    return {SIZE_READ: SIZE_TEXT, CHUNK_READ: CHUNK_READ_TEXT, TWIN_PATH: TWIN_TEXT, LIST_PATH: new_list,
            README_PATH: readme_with(rd(README_PATH)), DRAFT_RB: draft_rollback(new_list)}


def check():
    bad = []
    out = files()
    for p, t in out.items():
        if not os.path.isfile(os.path.join(REPO, p)) or rd(p) != t:
            bad.append(f'{p}: differs from what gen_4271b.py writes')
    bad += list_problems(rd(LIST_PATH))
    bad += chunk_problems(rd(CHUNK))
    bad += size_problems(rd(SIZE_READ))
    if re.search(r'(?i)\bRAISE\s+(EXCEPTION|NOTICE|WARNING|LOG|INFO)\b', '\n'.join(l for l in rd(TWIN_PATH).split('\n') if not l.startswith('--'))):
        bad.append('the twin read can raise')
    rb = rdb(RB_130000)
    if (md5(rb), len(rb)) != RB_130000_PIN:
        bad.append(f'{RB_130000} is not at md5 {RB_130000_PIN[0]}')
    if DRAFT_RB in rd(LIST_PATH) or 'DRAFT-ROLLBACK' in rd(LIST_PATH):
        bad.append('the release list names the draft rollback list')
    if bad:
        print('CHECK FAILED:\n  ' + '\n  '.join(bad))
        return 1
    print(f'check OK: sitting B {FIRST:03d}-{seq_of("last"):03d}, {CHUNK_ENTRIES} chunk entries, size reads {seq_of("size")}')
    return 0


def selftest(green_ok=False):
    lt = files()[LIST_PATH]
    chunk = rd(CHUNK)
    ls = lt.split('\n')
    i_size = next(i for i, ln in enumerate(ls) if ln.split('|')[2:3] == [SIZE_READ] and ln.startswith('149|'))
    i_c = [i for i, ln in enumerate(ls) if ln.split('|')[2:3] == [CHUNK]]

    def drop(i):
        return '\n'.join(ls[:i] + ls[i + 1:])

    def swap(i, j):
        x = list(ls)
        x[i], x[j] = x[j], x[i]
        return '\n'.join(x)

    cases = [
        ('the generated list', lambda: list_problems(lt, OWN_FILES), False),
        ('a size read dropped', lambda: list_problems(drop(i_size), OWN_FILES), True),
        ('a chunk entry dropped', lambda: list_problems(drop(i_c[-1]), OWN_FILES), True),
        ('097 listed as chunk-500-pre', lambda: list_problems(lt.replace(f'097|apply|{DONE_097[0]}|{DONE_097[1]}|{DONE_097[2]}', line(97, 'apply', CHUNK)), OWN_FILES), True),
        ('a base line changed', lambda: list_problems(lt.replace('001|read|', '001|apply|', 1), OWN_FILES), True),
        ('a chunk md5 wrong', lambda: list_problems(lt.replace(ls[i_c[3]], ls[i_c[3]].replace(ls[i_c[3]].split('|')[3], '0' * 32)), OWN_FILES), True),
        ('a size read swapped with a chunk', lambda: list_problems(swap(i_size, i_size + 1), OWN_FILES), True),
        ('the generated chunk file', lambda: chunk_problems(chunk), False),
        ('the count after the UPDATE', lambda: chunk_problems(chunk.replace('  n_null := n_before - n_upd;\n',
            '  SELECT count(*) INTO n_null FROM public.cloud_message_links l WHERE l.sort_at IS NULL;\n')), True),
        ('the limit changed', lambda: chunk_problems(chunk.replace('LIMIT 500)', 'LIMIT 501)')), True),
        ('the bound changed', lambda: chunk_problems(chunk.replace('ms_upd > 3000', 'ms_upd > 6000')), True),
        ('the marker off line 1', lambda: chunk_problems('-- x\n' + chunk), True),
        ('the generated size read', lambda: size_problems(SIZE_TEXT), False),
        ('the size term removed', lambda: size_problems(SIZE_TEXT.replace(f'x_db > {STOP_BYTES} OR ', '')), True),
        ('the dead-tuple term removed', lambda: size_problems(SIZE_TEXT.replace(f' OR coalesce(x_dead, 0) > {DEAD_STOP}', '')), True),
        ('the raise without its values', lambda: size_problems(SIZE_TEXT.replace(": %', x_v::text;", "', x_v::text;")), True),
        ('a value dropped from the raise', lambda: size_problems(SIZE_TEXT.replace("'last_autovacuum', s.last_autovacuum, ", '')), True),
        ('NULL n_dead_tup raising', lambda: size_problems(SIZE_TEXT.replace('coalesce(x_dead, 0) >', 'x_dead >')), True),
    ]
    wrong = 0
    for k, (name, f, want_red) in enumerate(cases):
        if green_ok and k == 1:
            want_red = False          # negative control: a refused case declared acceptable must make the selftest fail
        red = bool(f())
        if red != want_red:
            wrong += 1
            print(f'WRONG {name}: red {red}, want {want_red}')
    print(f'selftest: {"OK" if not wrong else f"{wrong} WRONG"} ({len(cases)} cases)')
    return 1 if wrong else 0


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'write'
    if cmd == 'write':
        out = files()
        for p, t in out.items():
            os.makedirs(os.path.dirname(os.path.join(REPO, p)), exist_ok=True)
            with open(os.path.join(REPO, p), 'w', encoding='utf-8', newline='') as f:
                f.write(t)
            print(f'written {p} {md5(t)}')
        return 0
    if cmd == 'check':
        return check()
    if cmd == 'selftest':
        return selftest(green_ok=len(argv) > 2 and argv[2] == '--control-green-ok')
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
