"""BACKLOG-4294 phase 2: the text of migration 20270108100000 (a move keeps the messages), its rollback and its read-only
post-check. Imported by gen.py, which writes and checks the files.

The three replaced functions are built from the bodies their last migrations wrote (md5-asserted here) by named edits that
must match exactly once; a mutation of a reader is the same list of edits with one or more left out.
"""
import functools
import hashlib
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4294-p2'
V = '20270108100000'
RANGE_END = '20270108190000'
PREV = '20270102100000'          # the newest version applied when this was written; versions between it and V are other blocks
NAME = 'backlog_4294_move_keeps_messages'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
TAG = '/*BODY:4294-p2*/\n'

md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
lit = lambda s: "'" + s.replace("'", "''") + "'"


def edit(text, old, new, what):
    n = text.count(old)
    if n != 1:
        raise SystemExit(f'{what}: the anchor matches {n} times, not once: STOP')
    return text.replace(old, new)


def dollar(stmt):
    return re.search(r'\bAS (\$\w*\$)', stmt).group(1)


def prosrc(stmt):
    d = dollar(stmt)
    a = stmt.index(d) + len(d)
    return stmt[a:stmt.index(d, a)]


LIST, GET, SCRUB = '_mcp_r_list_deal_messages', '_mcp_r_get_message', 'cloud_blob_erase_scrub'
REPLACED = [LIST, GET, SCRUB]
SIG = {LIST: 'public._mcp_r_list_deal_messages(uuid,text,boolean,integer,timestamptz,uuid,boolean)',
       GET: 'public._mcp_r_get_message(uuid,integer,boolean)',
       SCRUB: 'public.cloud_blob_erase_scrub(uuid,uuid,boolean,integer)'}
OWNER = {LIST: 'mcp_reader', GET: 'mcp_reader', SCRUB: 'postgres'}
VOL = {LIST: 's', GET: 's', SCRUB: 'v'}
# the only grant beside the owner's (grant history: 20261221100000:314-315, :465-466; 20261203100000:1118-1119)
GRANTEE = {LIST: 'postgres', GET: 'postgres', SCRUB: 'service_role'}
OLD_FILE = {LIST: '20261221100000_backlog_4275_files_gate.sql', GET: '20261221100000_backlog_4275_files_gate.sql',
            SCRUB: '20261203100000_backlog_4271_message_layout.sql'}
OLD_MD5 = {LIST: '36065e57b3f93b6ec34372cc09ebf766', GET: '1e8c464d936c49fd88cdeba720f87aa2', SCRUB: 'dac1af69659425e8412967b82c59e423'}


@functools.lru_cache(maxsize=None)
def last_statement(fn, before=V):
    """the last CREATE of public.<fn> in any migration before `before`, with the REVOKE and GRANT lines after it"""
    head = f'CREATE OR REPLACE FUNCTION public.{fn}('
    files = [f for f in sorted(os.listdir(os.path.join(REPO, 'supabase', 'migrations')))
             if re.match(r'\d{14}_', f) and f[:14] < before and head in rd('supabase/migrations/' + f)]
    text = rd('supabase/migrations/' + files[-1])
    i = text.rindex(head)
    d = dollar(text[i:])
    j = text.index(d + ';\n', text.index(d, i) + len(d)) + len(d) + 2
    for line in text[j:].split('\n'):
        if not re.match(r'(REVOKE|GRANT) .*FUNCTION public\.' + fn + r'\(', line):
            break
        j += len(line) + 1
    return files[-1], text[i:j]


OLD = {}
for _fn in REPLACED:
    _f, OLD[_fn] = last_statement(_fn)
    if (_f, md5(prosrc(OLD[_fn]))) != (OLD_FILE[_fn], OLD_MD5[_fn]):
        raise SystemExit(f'{_fn}: last written by {_f} with body {md5(prosrc(OLD[_fn]))}: STOP, re-read and re-pin')
    if [l.split(' ')[0] for l in OLD[_fn].split('\n') if re.match(r'(REVOKE|GRANT) ', l)] != ['REVOKE', 'GRANT']:
        raise SystemExit(f'{_fn}: not one REVOKE and one GRANT after its body: STOP')

# ------------------------------------------------------------------------------------------------ the readers
_HIDE_VARS = ("  v_hide := (v_st -> 'switches' -> 'one_computer') = to_jsonb(true);                            /*HIDE:switch*/\n"
              "  v_active := CASE WHEN v_hide AND jsonb_typeof(v_st -> 'active_install_id') = 'string' THEN (v_st ->> 'active_install_id')::uuid END;\n")
ABOUT_OLD = ("messages_hidden true: the deal was saved from a computer that is not the person''s Keepr Cloud computer (or no computer is chosen yet),"
             " and its emails and texts are not shown.")
ABOUT_NEW = "The same message can appear under two copies of a deal saved from two computers; do not count it twice."
# name -> (old, new); the five filters are LIST deal, LIST message, GET deal, GET message and the flag they set
EDITS = {
    LIST: [
        ('tag', '/*BODY:4275-f1*/\n', TAG),
        ('declare', "  v_hide   boolean;\n  v_active uuid;\n  v_inst   uuid;\n  v_hidden boolean;\n", ''),
        ('vars', _HIDE_VARS, ''),
        ('deal', "  SELECT d.source_install_id INTO v_inst FROM public.cloud_deals d\n", "  PERFORM 1 FROM public.cloud_deals d\n"),
        ('hidden', "  v_hidden := v_hide AND v_inst IS DISTINCT FROM v_active;                                     /*HIDE:inactive:list*/\n", ''),
        ('row_deal', "         AND v_hidden IS NOT TRUE /*HIDE:lm_rows*/\n", ''),
        ('row_message', "         AND (v_hide IS NOT TRUE OR x.source_install_id IS NOT DISTINCT FROM v_active) /*HIDE:lm_msg_install*/\n", ''),
        ('about', ABOUT_OLD, ABOUT_NEW),
        ('flag', "      'messages_hidden', v_hidden,\n", "      'messages_hidden', false,   /*HIDE:never; the key stays*/\n"),
    ],
    GET: [
        ('tag', '/*BODY:4275-f1*/\n', TAG),
        ('declare', "  v_hide   boolean;\n  v_active uuid;\n", ''),
        ('vars', _HIDE_VARS, ''),
        ('row_deal', "             AND (v_hide IS NOT TRUE OR d.source_install_id IS NOT DISTINCT FROM v_active) /*HIDE:inactive:get*/\n", ''),
        # the last line of the subquery: what closes it moves up
        ('row_message', "\n             AND (v_hide IS NOT TRUE OR x.source_install_id IS NOT DISTINCT FROM v_active) /*HIDE:gm_msg_install*/) v;", ") v;"),
    ],
}


def reader(fn, skip=()):
    """the reader's statement with every edit but those named in skip"""
    names = [n for n, _, _ in EDITS[fn]]
    assert set(skip) <= set(names), (fn, skip)
    s = OLD[fn]
    for name, old, new in EDITS[fn]:
        if name not in skip:
            s = edit(s, old, new, f'{fn} {name}')
    return s


# ------------------------------------------------------------------------------------------------ the scrub
_old_scrub = OLD[SCRUB]
SCRUB_HEAD = _old_scrub[:_old_scrub.index('$f$\n') + 4]
SCRUB_TAIL = _old_scrub[_old_scrub.rindex('END $f$;\n'):]
SCRUB_CALLER = ("  IF auth.role() IS DISTINCT FROM 'service_role' THEN\n"
                "    RAISE EXCEPTION 'service_role only' USING ERRCODE = '42501';\n  END IF;\n")
SCRUB_ARGS = ("  IF p_owner IS NULL OR p_dry_run IS NULL OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 1000 THEN\n"
              "    RAISE EXCEPTION 'scrub parameter outside its allowed range' USING ERRCODE = '22023';\n  END IF;\n")
SCRUB_ANSWER = "  RETURN jsonb_build_object('state', 'not_applicable', 'scrubbed', 0, 'more', false);\n"
assert all(_old_scrub.count(x) == 1 for x in (SCRUB_CALLER, SCRUB_ARGS, SCRUB_ANSWER.replace('  RETURN', '    RETURN')))
NEW = {LIST: reader(LIST), GET: reader(GET),
       SCRUB: (SCRUB_HEAD + TAG + "BEGIN\n" + SCRUB_CALLER + SCRUB_ARGS
               + "  -- which computer saved a row is no reason to remove it: no table is read or written here, whatever the switches say\n"
               + SCRUB_ANSWER + SCRUB_TAIL)}
NEW_MD5 = {fn: md5(prosrc(NEW[fn])) for fn in REPLACED}

# every function of schema public that names the active computer after this migration (derived: names_active() in gen.py)
NAMES_ACTIVE = ['_cloud_files_upload_open', '_cloud_install_inactive', 'cloud_blob_erase_claim', 'cloud_claim_install',
                'get_my_cloud_autosave_state', 'set_my_cloud_autosave', 'set_my_cloud_files', 'set_my_cloud_message_scope']

# ------------------------------------------------------------------------------------------------ the migration
META_KEYS = ("jsonb_build_object('md5', md5(p.prosrc), 'owner', pg_catalog.pg_get_userbyid(p.proowner)::text, 'secdef', p.prosecdef,"
             " 'vol', p.provolatile::text, 'config', to_jsonb(p.proconfig), 'acl', to_jsonb(p.proacl::text[]))")
facts = lambda sig: f"(SELECT {META_KEYS} FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(sig)}))"
proc = lambda fn: f"pg_catalog.to_regprocedure({lit(SIG[fn])})"
ledger = lambda op, v: f"SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version {op} '{v}'"


def function_pins(pins):
    """the PL/pgSQL that checks each replaced function against pins and keeps its facts in meta"""
    out = ''
    for fn in REPLACED:
        out += (f"  f := {facts(SIG[fn])};\n"
                f"  IF (f ->> 'md5' = '{pins[fn]}' AND f ->> 'owner' = '{OWNER[fn]}' AND f -> 'secdef' = 'true'::jsonb AND f ->> 'vol' = '{VOL[fn]}'\n"
                "      AND f -> 'config' = to_jsonb(ARRAY['search_path=\"\"'])) IS NOT TRUE THEN\n"
                f"    bad := bad || ('{SIG[fn]} is ' || coalesce(f::text, 'missing') || ', expected body {pins[fn]}, owner {OWNER[fn]}');\n"
                "  END IF;\n"
                f"  meta := meta || jsonb_build_object('{fn}', f);\n")
    return out


HEADER = f"""-- ============================================================================
-- Migration {V}: moving Keepr Cloud to another computer keeps the messages (BACKLOG-4294 phase 2)
-- (generated by {REL}/gen.py; do not hand-edit)
--
-- Replaced (same signature, owner, volatility, settings, grants; no DROP):
--   _mcp_r_list_deal_messages, _mcp_r_get_message (owner mcp_reader): the emails and texts of a deal are answered whichever
--     of the person's computers saved them. Every owner, removal, review and entitlement condition is unchanged.
--     messages_hidden stays in the list answer and is always false. In the list's about text one sentence is replaced.
--   cloud_blob_erase_scrub (owner postgres): keeps its caller and argument checks, then always answers
--     state not_applicable, scrubbed 0, more false. It reads and writes no table.
-- Unchanged: which computer may save (every refusal of a computer that is not the active one), cloud_blob_erase_claim (it
--   still lists people; each listed person is one call that does nothing), the removal of rows that were removed for
--   another reason, turning Keepr Cloud off.
-- No table, column, switch, policy or data change; no new function.
-- Locks until commit: the pg_proc rows of the three functions, the pg_namespace row of schema public (CREATE is granted to
--   mcp_reader and revoked again). No table-level lock. lock_timeout 3s first. A call in progress finishes on the body it started.
-- Pre-check: {PREV} in the ledger, no version from {V} on; the three functions at their pinned bodies, owners and
--   settings; no erase run that has already scrubbed rows. Post-check: the new bodies; owner, mode, settings and grants as
--   read before; EXECUTE per role; no reader names the active computer.
-- Rollback: {REL}/rollback-{V}.sql
-- ============================================================================

SET LOCAL lock_timeout = '3s';
"""
PRE_SCRUBBED = ("  IF EXISTS (SELECT 1 FROM public.cloud_blob_erase_runs r WHERE r.mode = 'live' AND (r.counts ->> 'rows_scrubbed')::numeric > 0) THEN   /*PRE:scrubbed*/\n"
                "    bad := bad || 'an erase run has already scrubbed rows: find out whose before applying this'::text;\n  END IF;\n")
PRE = (f"""DO $pre4294p2$
DECLARE bad text[] := '{{}}'; meta jsonb := '{{}}'; f jsonb;
BEGIN
  IF NOT EXISTS ({ledger('=', PREV)}) THEN
    bad := bad || 'ledger {PREV} missing'::text;
  END IF;
  IF EXISTS ({ledger('>=', V)}) THEN
    bad := bad || 'ledger {V} or a later version already present'::text;
  END IF;
""" + function_pins(OLD_MD5) + PRE_SCRUBBED + f"""  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'MIGRATION {V} REFUSED, nothing changed: %', bad;
  END IF;
  PERFORM set_config('keepr.m{V}_pre', meta::text, true);
END
$pre4294p2$;
""")

API = ('public', 'anon', 'authenticated', 'service_role')
NAMES_SQL = ("(SELECT coalesce(array_agg(p.proname::text ORDER BY p.proname::text COLLATE \"C\"), ARRAY[]::text[]) FROM pg_catalog.pg_proc p"
             " WHERE p.pronamespace = 'public'::regnamespace AND p.prosrc ~ 'active_install_id')")


def exact_grants(fn):
    """the grants beside the owner's are exactly EXECUTE to its one caller; a NULL acl counts as its built-in default"""
    return (f"(SELECT coalesce(array_agg(g.x ORDER BY g.x COLLATE \"C\"), ARRAY[]::text[]) FROM (SELECT (CASE WHEN a.grantee = 0 THEN 'PUBLIC'"
            " ELSE pg_catalog.pg_get_userbyid(a.grantee)::text END) || ':' || a.privilege_type AS x FROM pg_catalog.pg_proc o"
            " CROSS JOIN LATERAL pg_catalog.aclexplode(coalesce(o.proacl, pg_catalog.acldefault('f', o.proowner))) a"
            f" WHERE o.oid = {proc(fn)} AND a.grantee <> o.proowner) g) = ARRAY['{GRANTEE[fn]}:EXECUTE']::text[]")


def state_rows(pins=NEW_MD5):
    """(name, boolean SQL): the state the migration leaves, read by its own post-check and by the post-check file"""
    rows = []
    for fn in REPLACED:
        rows.append((f'{fn} body', f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = {proc(fn)}) IS NOT DISTINCT FROM '{pins[fn]}'"))
        rows.append((f'{fn} owner mode config', f"(SELECT p.prosecdef AND p.provolatile = '{VOL[fn]}' AND pg_catalog.pg_get_userbyid(p.proowner) = '{OWNER[fn]}'"
                     f" AND p.proconfig = ARRAY['search_path=\"\"'] FROM pg_catalog.pg_proc p WHERE p.oid = {proc(fn)}) IS TRUE"))
        for role in API:
            rows.append((f'{fn} execute {role}', f"has_function_privilege('{role}', {proc(fn)}::oid, 'EXECUTE') = {'true' if GRANTEE[fn] == role else 'false'}"))
        rows.append((f'{fn} exact grants', exact_grants(fn)))
    for fn in (LIST, GET):
        rows.append((f'{fn} passes _mcp_reader_ok', f"public._mcp_reader_ok({lit(SIG[fn])}::regprocedure) IS TRUE"))
    rows.append(('mcp_reader cannot create in schema public', "NOT has_schema_privilege('mcp_reader', 'public', 'CREATE')"))
    return rows


# in the migration: the property only. The exact list is in the post-check file and in the calls (a line of a migration that
# lists the message-level setter would trip the step-3 release gate, electron/__tests__/step3RpcNoCaller-4274.test.ts)
NO_READER_ROW = ('no message reader and not the erase step names the active computer', "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace"
                 " AND p.proname::text ~ '^(_mcp_|mcp_|web_|cloud_blob_erase_scrub$)' AND p.prosrc ~ 'active_install_id')")
NAMES_ROW = ('functions naming the active computer', f"{NAMES_SQL} = ARRAY[{', '.join(lit(x) for x in NAMES_ACTIVE)}]::text[]")


def checks_do(tag, what, rows, declare=''):
    return (f"DO ${tag}$\nDECLARE bad text[];{declare}\nBEGIN\n"
            "  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n"
            + ',\n'.join(f"    ({lit(k)}, {v})" for k, v in rows)
            + "\n  ) c(k, ok)\n   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n"
            f"    RAISE EXCEPTION '{what} FAILED: %', bad;\n  END IF;\nEND\n${tag}$;\n")


KEPT = [(f'{fn} owner, mode, config, grants as before', f"({facts(SIG[fn])} - 'md5') = (pre -> '{fn}') - 'md5'") for fn in REPLACED]
POST = checks_do('post4294p2', f'POST-CHECK {V}', state_rows() + [NO_READER_ROW] + KEPT,
                 f" pre jsonb := nullif(current_setting('keepr.m{V}_pre', true), '')::jsonb;")
rule = lambda t: '-- ' + '=' * 76 + f' {t}\n'
AS_READER = "GRANT CREATE ON SCHEMA public TO mcp_reader;\nSET ROLE mcp_reader;\n"
END_READER = "RESET ROLE;\nREVOKE CREATE ON SCHEMA public FROM mcp_reader;\n"


def replace_all(stmts):
    return (rule('the message readers (owner mcp_reader)') + AS_READER + stmts[LIST] + '\n' + stmts[GET] + END_READER + '\n'
            + rule('the erase job\'s per-person step (service_role only)') + stmts[SCRUB] + '\n')


def migration(pre=PRE):
    return HEADER + '\n' + pre + '\n' + replace_all(NEW) + rule('post-check') + POST


MIGRATION = migration()
MIG_MD5 = md5(MIGRATION)

APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen.py; do not hand-edit) marker: pre4294p2\n"
         f"-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n"
         "-- Re-run: the pre-check refuses (the ledger row is present and the bodies are the new ones).\n\n"
         + MIGRATION + "\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
         f"VALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

# ------------------------------------------------------------------------------------------------ rollback
RB_LIVE = ("  IF EXISTS (SELECT 1 FROM public.cloud_blob_erase_runs r WHERE r.mode = 'live') THEN                /*RB:live*/\n"
           "    bad := bad || 'the erase job has run live: the earlier body would remove messages at its next run'::text;\n  END IF;\n")
RB_PRE = (f"""DO $pre4294p2rb$
DECLARE bad text[] := '{{}}'; meta jsonb := '{{}}'; f jsonb;
BEGIN
  IF EXISTS ({ledger('>', V)}) THEN
    bad := bad || ('a later version is in the ledger, roll it back first: ' || (SELECT min(m.version) FROM supabase_migrations.schema_migrations m WHERE m.version > '{V}'));
  END IF;
""" + function_pins(NEW_MD5) + RB_LIVE + f"""  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;
  END IF;
  PERFORM set_config('keepr.rb{V}_pre', meta::text, true);
END
$pre4294p2rb$;
""")
RB_LOCK = "LOCK TABLE public.cloud_blob_erase_runs IN SHARE MODE;\n"
RB_STATE = state_rows(OLD_MD5) + KEPT + [('no ledger row', f"NOT EXISTS ({ledger('=', V)})")]


def rollback(pre=RB_PRE):
    return (f"-- rollback-{V}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
            f"-- Undoes {MIG}: the three functions get their earlier bodies back and the\n"
            "-- ledger row goes. After it, messages saved from a computer that is not the active one are not answered again.\n"
            "-- Refused (nothing changes): a live run of the erase job is on record (such rows are kept 30 days; setting the job to a\n"
            "-- dry run does not remove them), a later version in the ledger, a function not at this migration's body.\n"
            "-- FIRST STEP, before sending this file: read the erase job's mode; it must be a dry run. This file sees only runs on\n"
            "-- record: with the job already set live and no live run yet, it would pass, and the next run would remove messages.\n"
            "-- The erase job must stay a dry run after this rollback.\n"
            "-- Lock: SHARE on cloud_blob_erase_runs until commit, so that no run starts between the check and the commit.\n"
            "SET LOCAL lock_timeout = '3s';\n" + RB_LOCK + pre + '\n' + replace_all(OLD)
            + f"DELETE FROM supabase_migrations.schema_migrations WHERE version = '{V}';\n\n"
            + checks_do('post4294p2rb', f'POST-CHECK ROLLBACK {V}', RB_STATE, f" pre jsonb := nullif(current_setting('keepr.rb{V}_pre', true), '')::jsonb;"))


ROLLBACK = rollback()

# ------------------------------------------------------------------------------------------------ read-only post-check
PC_ROWS = state_rows() + [NAMES_ROW, (f'ledger {V} present', f"EXISTS ({ledger('=', V)})")]
POSTCHECK = (f"-- postcheck-{V}.sql (generated by {REL}/gen.py; do not hand-edit). Read-only; run after apply-{V}.sql commits.\n"
             "-- One row. Pass: all_ok = true and failed = {}. An error instead of a row is a failure too.\n"
             "SELECT bool_and(c.ok IS TRUE) AS all_ok,\n  count(*) AS checks,\n"
             "  coalesce(array_agg(c.k ORDER BY c.k) FILTER (WHERE c.ok IS NOT TRUE), ARRAY[]::text[]) AS failed\n"
             "FROM (VALUES\n" + ',\n'.join(f"    ({lit(k)}, {v})" for k, v in PC_ROWS) + "\n) c(k, ok);\n")

FILES = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK, f'{REL}/postcheck-{V}.sql': POSTCHECK}


def statements(sql):
    """the top-level statements, comment lines between them dropped: a dollar-quoted one runs to its closing tag and ';'"""
    out, cur, end = [], [], None
    for line in sql.split('\n'):
        if not cur and (line.startswith('--') or not line.strip()):
            continue
        cur.append(line)
        if end is None:
            m = re.search(r'(?:^DO|\bAS) (\$\w*\$)\s*$', line)
            if m:
                end = m.group(1) + ';'
                continue
            if re.sub(r'\s*/\*[^*]*\*/\s*$', '', line).rstrip().endswith(';'):
                out.append('\n'.join(cur))
                cur = []
        elif line.rstrip().endswith(end):
            out.append('\n'.join(cur))
            cur, end = [], None
    assert not cur, ('unterminated statement', cur[:2])
    return out
