"""BACKLOG-4272 K4 (C-D1b): the desktop recorded pass, generated into desktop-pass/ by gen.py (loaded like races.py).

The desktop's own requests (desktop-pass/script.json, written by
electron/services/cloudSync/__tests__/cloudSyncMessagesLayout-4271.test.ts in capture mode and pinned there by its parity
test) are sent, in the desktop's order, through the real functions in ONE rolled-back call on the dry-run database:

  p1, p1b   through the pre-M1 functions (the layout before 20261203100000; their body md5s asserted first)
  convert   M1 EXECUTEd inside the call: the committed migration text (dp-real.sql) or the declared mutant copy
            m1_mig_cc3m2 (dp-newids.sql: links given new ids, the conversion's own check neutered so it applies); the md5
            of the executed text is read back inside the call, before the first post-conversion request
  p2a..p2c  through the functions M1 installs

then RAISE K4_RESULT {...}: every answer, the deal ids, and the stage's own verdict units. `gen.py desktop-record <out>
<mode> <file>` turns one answer into the recording the jest suite replays (every server uuid mapped to an all-zero-style
placeholder; only allow-listed keys and value shapes kept).
"""
import hashlib
import json
import os
import re

DIR = 'desktop-pass'
SCRIPT = f'{DIR}/script.json'
MARKER = 'K4_RESULT'
TAG = 'dp4271m1'
# file -> (mode, the UCOPY copy its conversion EXECUTEs, the md5 that copy must have, the verdict it must give)
FILES = {
    f'{DIR}/dp-real.sql': ('real', 'm1_migration', 'cb0f50bfbfe039e5cf83dd42c561fc77', 'PASS'),
    f'{DIR}/dp-newids.sql': ('newids', 'm1_mig_cc3m2', 'f20e56aac3166466e9f9bfbfcb5f53ca', 'CAUGHT'),
}
RECORDINGS = {'real': f'{DIR}/recorded-real.json', 'newids': f'{DIR}/recorded-newids.json'}
# the units the stage judges itself by (each PASS on the real conversion); the ones the new-ids mutant must turn red
UNITS = ['U1_list_after_conversion_keeps_ids_and_hashes', 'U2_resend_keeps_link_ids_new_rows_get_new_ids',
         'U3_tombstone_of_converted_link_removes_it', 'U4_next_listing_complete_no_duplicates',
         'U5_one_message_per_owner_links_separate']
CATCHERS = {'newids': ['U1_list_after_conversion_keeps_ids_and_hashes', 'U2_resend_keeps_link_ids_new_rows_get_new_ids',
                       'U3_tombstone_of_converted_link_removes_it']}
PHASES_PRE = ['p1', 'p1b']
PHASES_POST = ['p2a', 'p2b', 'p2c']

README = """## The desktop recorded pass (K4, C-D1b; `desktop.py`)

Generated into `desktop-pass/` from `desktop-pass/script.json`: the desktop's own message requests, written by
`electron/services/cloudSync/__tests__/cloudSyncMessagesLayout-4271.test.ts` in capture mode (`K4_CAPTURE=1`) and pinned
by its parity test. Each stage file is ONE call on the dry-run database, on the PRE-M1 layout, that ends in its RAISE
`K4_RESULT`: the requests of passes p1 and p1b through the pre-M1 functions, M1 EXECUTEd inside the call (md5 read back
first), the requests of passes p2a, p2b and p2c through the new functions, then every answer and the stage's own units.

| File | Class | Conversion copy (md5) | Required verdict |
|---|---|---|---|
""" + ''.join(f"| `{f}` | rolled_back | `{c}` ({m}) | {v} |\n" for f, (_mode, c, m, v) in FILES.items()) + """
Units: """ + ', '.join(f'`{u}`' for u in UNITS) + """. PASS = all PASS; CAUGHT = each of
""" + ', '.join(f'`{u}`' for u in CATCHERS['newids']) + """ red under the new-ids copy.

`gen.py desktop-record <out> <mode> <recording.json>` turns one answer into `desktop-pass/recorded-<mode>.json` (every server
uuid mapped to `00000000-0000-0000-0d40-<n>` by first appearance; only allow-listed keys and value shapes kept; the md5s of
the stage text and script recorded). `gen.py check` is red when a recording was taken from another stage text or script, or
does not read its required verdict. The jest suite replays `recorded-real.json` (green) and `recorded-newids.json` (caught).
"""


UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
FIXTURE_UUID = '00000000-0000-0000-'
PLACEHOLDER = '00000000-0000-0000-0d40-{:012d}'
# The repo's pre-push PII scan reports every uuid-shaped literal that is not nil and not waived on its line. JSON cannot
# carry the waiver, so the committed JSON files (script.json, recorded-*.json) hold the all-zero-style ids encoded as
# zid:<group 4>:<last 12>; every reader decodes them (this module, the jest suite). The stage files carry the waiver.
ZID_ENC = re.compile(r'(?<![0-9a-f])0{8}-0{4}-0{4}-([0-9a-f]{4})-([0-9]{12})(?![0-9a-f])')
ZID_DEC = re.compile(r'zid:([0-9a-f]{4}):([0-9]{12})')
WAIVER = '   -- pii-allow-uuid: invented all-zero-style fixture ids and placeholders, no live row'


def zid_encode(text):
    return ZID_ENC.sub(r'zid:\1:\2', text)


def zid_decode(text):
    return ZID_DEC.sub(r'00000000-0000-0000-\1-\2', text)


def waive(text):
    """the waiver appended to every line holding a non-nil uuid (each such line is checked to be outside any multi-line
    literal: its dollar-quote tags are balanced on the line)"""
    out = []
    for line in text.split('\n'):
        if any(u != '00000000-0000-0000-0000-000000000000' for u in UUID.findall(line)):
            for tag in ('$rows$', '$deal$', '$uc$', '$hk$'):
                assert line.count(tag) % 2 == 0, line[:120]
            line += WAIVER
        out.append(line)
    return '\n'.join(out)
PARTIAL = re.compile(r'(?<![0-9a-f-])(?!0{8}-0{4}-0{4}-)[0-9a-f]{8}-[0-9a-f-]{0,27}(?![0-9a-f-])')


def md5(t):
    return hashlib.md5(t.encode('utf-8')).hexdigest()


def q(tag, text):
    """text as a dollar-quoted literal (the tag must not occur in it)"""
    d = f'${tag}$'
    assert d not in text, tag
    return f'{d}{text}{d}'


def owner_setup(FX):
    """the fixture's owner, organization, plan, add-on, Keepr Cloud on and the switch row (messages_upload on inside the
    call): FX.FIXTURE's own text up to its first deal"""
    cut = FX.FIXTURE.index("    PERFORM pg_temp.deal(")
    return FX.FIXTURE[:cut]


def _call(phase, c, i):
    """PL/pgSQL for one scripted request; appends {phase, fn, ..., answer} to calls"""
    if c['fn'] == 'cloud_upsert_messages':
        rows = json.dumps(c['p_rows'], ensure_ascii=False, separators=(',', ':'))
        d = c['deal']
        return (f"  -- {phase} #{i}: cloud_upsert_messages on deal {d} ({len(c['p_rows'])} rows, the desktop's own payload)\n"
                f"  v_rows := {q('rows', rows)}::jsonb;\n"
                f"  ans := pg_temp.as_user('A', 'cloud_upsert_messages', '%L::uuid, %L::uuid, %L::uuid, %L::jsonb', pg_temp.s('A'), pg_temp.s('IA'), pg_temp.s('deal:{d}'), v_rows::text);\n"
                f"  calls := calls || jsonb_build_array(jsonb_build_object('phase', '{phase}', 'fn', 'cloud_upsert_messages', 'deal', '{d}', 'answer', ans));\n"
                f"  PERFORM pg_temp.put('{d}|' || (w ->> 'channel_kind') || '|' || (w ->> 'local_id'), (a ->> 'cloud_id')::uuid)\n"
                f"     FROM jsonb_array_elements(v_rows) w JOIN jsonb_array_elements(CASE WHEN jsonb_typeof(ans -> 'results') = 'array' THEN ans -> 'results' ELSE '[]' END) a\n"
                f"       ON a ->> 'local_id' = w ->> 'local_id' WHERE a ->> 'cloud_id' IS NOT NULL;\n"
                f"  PERFORM pg_temp.put('{phase}|' || (w ->> 'channel_kind') || '|{d}|' || (w ->> 'local_id'), (a ->> 'cloud_id')::uuid)\n"
                f"     FROM jsonb_array_elements(v_rows) w JOIN jsonb_array_elements(CASE WHEN jsonb_typeof(ans -> 'results') = 'array' THEN ans -> 'results' ELSE '[]' END) a\n"
                f"       ON a ->> 'local_id' = w ->> 'local_id' WHERE a ->> 'cloud_id' IS NOT NULL;\n")
    if c['fn'] == 'cloud_list_install_rows':
        assert c['p_kind'] == 'message' and c['p_after'] is None, c
        return (f"  -- {phase} #{i}: cloud_list_install_rows('message'), first page of {int(c['p_limit'])}\n"
                f"  ans := pg_temp.as_user('A', 'cloud_list_install_rows', '%L::uuid, %L::uuid, %L, %L::uuid, %L::integer', pg_temp.s('A'), pg_temp.s('IA'), 'message', NULL, '{int(c['p_limit'])}');\n"
                f"  calls := calls || jsonb_build_array(jsonb_build_object('phase', '{phase}', 'fn', 'cloud_list_install_rows', 'answer', ans));\n")
    if c['fn'] == 'cloud_tombstone':
        assert c['p_kind'] == 'message', c
        keys = [f"{d}|{k}|{lid}" for d, k, lid in c['refs']]
        for k in keys:
            assert "'" not in k and '$' not in k, k
        arr = ', '.join(f"pg_temp.f('{k}')" for k in keys)
        return (f"  -- {phase} #{i}: cloud_tombstone('message') of {len(keys)} stored id(s) (the ids the desktop holds)\n"
                f"  v_ids := ARRAY[{arr}];\n"
                f"  IF array_position(v_ids, NULL) IS NOT NULL THEN RAISE EXCEPTION 'K4 stage: a tombstone names a row with no id'; END IF;\n"
                f"  ans := pg_temp.tomb('A', 'IA', 'message', v_ids);\n"
                f"  calls := calls || jsonb_build_array(jsonb_build_object('phase', '{phase}', 'fn', 'cloud_tombstone', 'sent_ids', to_jsonb(v_ids), 'answer', ans));\n")
    raise ValueError(f'unknown scripted call {c["fn"]}')


def _ans(phase, fn, n=0):
    """SQL: the n-th recorded answer of fn in phase"""
    return f"(SELECT x -> 'answer' FROM jsonb_array_elements(calls) WITH ORDINALITY t(x, o) WHERE x ->> 'phase' = '{phase}' AND x ->> 'fn' = '{fn}' ORDER BY o OFFSET {n} LIMIT 1)"


def _proj(list_sql):
    """SQL: one listing's rows as a sorted text set cloud_id:cloud_deal_id:local_id:hash:removed"""
    return (f"(SELECT coalesce(string_agg(concat_ws(':', e ->> 'cloud_id', e ->> 'cloud_deal_id', e ->> 'channel_kind', e ->> 'local_id', e ->> 'content_hash', e ->> 'removed'), '|'"
            f" ORDER BY concat_ws(':', e ->> 'cloud_id', e ->> 'local_id', e ->> 'cloud_deal_id')), '') FROM jsonb_array_elements({list_sql} -> 'rows') e)")


def units_sql():
    """the stage's own verdict (each unit PASS / FAIL: <detail>); computed after the last request, from the answers and
    the new tables"""
    l1, l2a, l2c = _ans('p1', 'cloud_list_install_rows'), _ans('p2a', 'cloud_list_install_rows'), _ans('p2c', 'cloud_list_install_rows')
    t1b = _ans('p1b', 'cloud_tombstone')
    # the listing before the conversion with p1b's tombstoned ids read as removed (what the desktop recorded)
    exp2a = (f"(SELECT coalesce(string_agg(concat_ws(':', e ->> 'cloud_id', e ->> 'cloud_deal_id', e ->> 'channel_kind', e ->> 'local_id', e ->> 'content_hash',"
             f" CASE WHEN {t1b} -> 'results' @> jsonb_build_array(jsonb_build_object('cloud_id', e ->> 'cloud_id', 'status', 'removed')) THEN 'true' ELSE e ->> 'removed' END), '|'"
             f" ORDER BY concat_ws(':', e ->> 'cloud_id', e ->> 'local_id', e ->> 'cloud_deal_id')), '') FROM jsonb_array_elements({l1} -> 'rows') e)")
    p2b_results = ("(SELECT coalesce(jsonb_agg(a ORDER BY o, p), '[]') FROM jsonb_array_elements(calls) WITH ORDINALITY t(x, o),"
                   " jsonb_array_elements(x -> 'answer' -> 'results') WITH ORDINALITY u(a, p)"
                   " WHERE x ->> 'phase' = 'p2b' AND x ->> 'fn' = 'cloud_upsert_messages')")
    # every p2b upsert row: (deal, kind, local id) -> the id before the conversion (p1), the id answered now (p2b)
    pairs = ("(SELECT jsonb_agg(jsonb_build_object('k', s.k, 'before', (SELECT v::text FROM pg_temp.t_fx WHERE t_fx.k = 'p1|' || s.k),"
             " 'now', (SELECT v::text FROM pg_temp.t_fx WHERE t_fx.k = 'p2b|' || s.k)) ORDER BY s.k)"
             " FROM (SELECT substr(f.k, 5) AS k FROM pg_temp.t_fx f WHERE f.k LIKE 'p2b|%') s)")
    ids_p1 = "(SELECT coalesce(array_agg(v), '{}') FROM pg_temp.t_fx WHERE k LIKE 'p1|%')"
    u = {
        'U1_list_after_conversion_keeps_ids_and_hashes':
            (f"{l2a} ->> 'ok' = 'true' AND {l2a} -> 'next_after' = 'null'::jsonb AND {_proj(l2a)} = {exp2a} AND {_proj(l2a)} <> ''",
             f"'after ' || left({_proj(l2a)}, 400) || ' expected ' || left({exp2a}, 400)"),
        'U2_resend_keeps_link_ids_new_rows_get_new_ids':
            (f"NOT EXISTS (SELECT 1 FROM jsonb_array_elements({p2b_results}) a WHERE a ->> 'status' <> 'applied')"
             f" AND jsonb_array_length({p2b_results}) > 0"
             f" AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements({pairs}) p WHERE (p ->> 'before' IS NOT NULL AND p ->> 'now' IS DISTINCT FROM p ->> 'before')"
             f"                 OR (p ->> 'before' IS NULL AND (p ->> 'now')::uuid = ANY (({ids_p1})::uuid[])))",
             f"'statuses ' || (SELECT string_agg(a ->> 'status', ',') FROM jsonb_array_elements({p2b_results}) a) || ' ids ' || left({pairs}::text, 600)"),
        'U3_tombstone_of_converted_link_removes_it':
            (f"{_ans('p2b', 'cloud_tombstone')} -> 'results' -> 0 ->> 'status' = 'removed' AND jsonb_array_length({_ans('p2b', 'cloud_tombstone')} -> 'results') = 1",
             f"left({_ans('p2b', 'cloud_tombstone')}::text, 300)"),
        'U4_next_listing_complete_no_duplicates':
            (f"{l2c} ->> 'ok' = 'true' AND {l2c} -> 'next_after' = 'null'::jsonb"
             f" AND (SELECT count(*) = count(DISTINCT e ->> 'cloud_id') FROM jsonb_array_elements({l2c} -> 'rows') e)"
             f" AND (SELECT count(DISTINCT e ->> 'cloud_id') FROM jsonb_array_elements({l2c} -> 'rows') e)"
             f"     = (SELECT count(DISTINCT e ->> 'cloud_id') FROM jsonb_array_elements({l2a} -> 'rows') e) + (SELECT count(*) FROM jsonb_array_elements({pairs}) p WHERE p ->> 'before' IS NULL)"
             f" AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements({l2c} -> 'rows') e JOIN jsonb_array_elements({p2b_results}) a ON a ->> 'cloud_id' = e ->> 'cloud_id'"
             f"                 WHERE a ->> 'content_hash' IS DISTINCT FROM e ->> 'content_hash')",
             f"'rows ' || jsonb_array_length({l2c} -> 'rows') || ' before ' || jsonb_array_length({l2a} -> 'rows') || ' ' || left({_proj(l2c)}, 500)"),
        # the layout itself: each two-deal message is one message with two links; links written after the conversion
        # have ids other than their message's; every converted link's message id is one of its message's link ids
        'U5_one_message_per_owner_links_separate':
            ("(SELECT count(*) FROM public.cloud_message_links l WHERE l.owner_user_id = pg_temp.f('A'))"
             "   = (SELECT count(DISTINCT x) FROM pg_temp.t_fx f, LATERAL (SELECT f.v AS x) y WHERE f.k LIKE 'p1|%' OR f.k LIKE 'p2b|%')"
             " AND NOT EXISTS (SELECT 1 FROM public.cloud_message_links l WHERE l.owner_user_id = pg_temp.f('A')"
             "                 GROUP BY l.cloud_message_id HAVING count(DISTINCT l.cloud_deal_id) <> count(*))"
             " AND EXISTS (SELECT 1 FROM public.cloud_message_links l WHERE l.owner_user_id = pg_temp.f('A') AND l.id <> l.cloud_message_id"
             "             AND l.id IN (SELECT v FROM pg_temp.t_fx WHERE k LIKE 'p2b|%') AND l.id NOT IN (SELECT v FROM pg_temp.t_fx WHERE k LIKE 'p1|%'))"
             " AND (SELECT count(*) FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f('A'))"
             "   = (SELECT count(*) FROM (SELECT DISTINCT l.cloud_message_id FROM public.cloud_message_links l WHERE l.owner_user_id = pg_temp.f('A')) z)"
             " AND (SELECT count(*) FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f('A'))"
             "   < (SELECT count(*) FROM public.cloud_message_links l WHERE l.owner_user_id = pg_temp.f('A'))",
             "'links ' || (SELECT count(*) FROM public.cloud_message_links l WHERE l.owner_user_id = pg_temp.f('A'))"
             " || ' messages ' || (SELECT count(*) FROM public.cloud_messages m WHERE m.owner_user_id = pg_temp.f('A'))"
             " || ' ids answered ' || (SELECT count(DISTINCT v) FROM pg_temp.t_fx f WHERE f.k LIKE 'p1|%' OR f.k LIKE 'p2b|%')"),
    }
    assert list(u) == UNITS
    out = ''
    for k, (cond, detail) in u.items():
        out += f"  units := units || jsonb_build_object('{k}', pg_temp.pass({cond}, {detail}));\n"
    return out


def stage_text(KIT, FX, script, path):
    mode, copy, want_md5, _verdict = FILES[path]
    mig = KIT.ucopy_text(copy)
    if md5(mig) != want_md5:
        raise ValueError(f'{path}: copy {copy} has md5 {md5(mig)}, not {want_md5}')
    pins = ''.join(f"""  IF (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{sig}')) IS DISTINCT FROM '{m}' THEN
    RAISE EXCEPTION 'K4 stage refuses: producer % is not at body % (the pre-M1 layout)', '{sig}', '{m}';
  END IF;
""" for sig, m in sorted(FX.FIXTURE_PRODUCERS_PRE_M1.items()))
    deals = ''
    for d in script['deals']:
        dj = json.dumps(d['p_deal'], ensure_ascii=False, separators=(',', ':'))
        loc = d['local_id']
        assert "'" not in loc and '$' not in loc, loc
        deals += (f"  -- deal {loc}: the desktop's own cloud_upsert_deal row (its install id replaced by the fixture's)\n"
                  f"  ans := pg_temp.as_user('A', 'cloud_upsert_deal', '%L::uuid, %L::jsonb', pg_temp.s('A'),\n"
                  f"    jsonb_set({q('deal', dj)}::jsonb, '{{source_install_id}}', to_jsonb(pg_temp.s('IA')))::text);\n"
                  f"  IF ans -> 'results' -> 0 ->> 'status' IS DISTINCT FROM 'applied' THEN\n"
                  f"    RAISE EXCEPTION 'K4 stage: deal % not applied: %', '{loc}', left(ans::text, 300);\n"
                  f"  END IF;\n"
                  f"  PERFORM pg_temp.put('deal:{loc}', (ans -> 'results' -> 0 ->> 'cloud_id')::uuid);\n"
                  f"  deals := deals || jsonb_build_object('{loc}', ans -> 'results' -> 0 ->> 'cloud_id');\n")
    pre = ''.join(_call(p, c, i) for p in PHASES_PRE for i, c in enumerate(script['phases'][p], 1))
    post = ''.join(_call(p, c, i) for p in PHASES_POST for i, c in enumerate(script['phases'][p], 1))
    name = path.split('/')[-1]
    return waive(f"-- {name} (generated by {KIT.rel}/gen.py from {KIT.rel}/{SCRIPT}; do not hand-edit)\n"
            "-- DRY-RUN DATABASE ONLY. Rolled back: ends in its RAISE, so nothing persists. Sent through the runner on the PRE-M1 layout\n"
            f"-- (20261203100000 and 20261203110000 not applied). {KIT.readme_parts['header_id']} K4, C-D1b, call {mode}: the desktop's own requests\n"
            "-- (script.json) through the pre-M1 functions (p1, p1b); M1 EXECUTEd inside the call from the copy "
            f"{copy} (md5 {want_md5}, read back\n"
            "-- before the next request); the desktop's next requests through the new functions (p2a, p2b, p2c); then RAISE K4_RESULT\n"
            f"-- with every answer and the units. Read with: gen.py desktop-record <out> {mode} <recording.json>\n"
            "SET LOCAL lock_timeout = '3s';\n"
            "SET LOCAL statement_timeout = '3s';\n"
            + KIT.guard(True)
            + "SET LOCAL statement_timeout = '25s';\n"
            + f"""DO ${TAG}$
DECLARE ans jsonb; calls jsonb := '[]'; deals jsonb := '{{}}'; units jsonb := '{{}}'; v_rows jsonb; v_ids uuid[]; v_mig text; v_md5 text;
        t0 timestamptz := clock_timestamp(); t_conv int;
BEGIN
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version IN ('20261203100000', '20261203110000')) THEN
    RAISE EXCEPTION 'K4 stage refuses: 20261203100000 or 20261203110000 is applied (the stage runs on the pre-M1 layout)';
  END IF;
{KIT.helpers_region()}{pins}{owner_setup(FX)}{deals}{pre}  -- convert: M1 inside the call ({copy}); its md5 read back before the next request
  v_mig := {q('uc', mig)};
  v_md5 := md5(v_mig);
  IF v_md5 IS DISTINCT FROM '{want_md5}' THEN
    RAISE EXCEPTION 'K4 stage: the conversion text has md5 %, not {want_md5}', v_md5;
  END IF;
  t_conv := (extract(epoch FROM clock_timestamp() - t0) * 1000)::int;
  EXECUTE v_mig;
  t_conv := (extract(epoch FROM clock_timestamp() - t0) * 1000)::int - t_conv;
{post}{units_sql()}  RAISE EXCEPTION '{MARKER} %', jsonb_build_object('mode', '{mode}', 'migration_copy', '{copy}', 'migration_md5', v_md5, 'deals', deals,
    'calls', calls, 'units', units, 'ms', (extract(epoch FROM clock_timestamp() - t0) * 1000)::int, 'ms_conversion', t_conv);
END
${TAG}$;
""")


def build(KIT, FX, here):
    """{relative path: text} of the desktop-pass stage files; raises when script.json is missing"""
    script = json.loads(zid_decode(open(os.path.join(here, SCRIPT), encoding='utf-8').read()))
    return {f: stage_text(KIT, FX, script, f) for f in FILES}


# ---------------------------------------------------------------- the recording
ALLOWED_KEYS = {'mode', 'migration_copy', 'migration_md5', 'deals', 'calls', 'units', 'phase', 'fn', 'deal', 'sent_ids', 'answer',
                'ok', 'results', 'rows', 'next_after', 'local_id', 'cloud_id', 'cloud_deal_id', 'channel_kind', 'content_hash',
                'removed', 'version', 'status', 'body_truncated', 'error', 'reason', 'field'}
SAFE_VALUE = re.compile(r'^(?:[0-9a-f]{64}|[0-9a-f]{32}|0{8}-0{4}-0{4}-[0-9a-f]{4}-[0-9]{12}|(?:guid-|ext-)?0{8}-0{4}-0{4}-[0-9a-f]{4}-[0-9a-f]{12}'
                        r'|real|newids|m1_migration|m1_mig_cc3m2|p1|p1b|p2a|p2b|p2c|cloud_upsert_messages|cloud_tombstone|cloud_list_install_rows'
                        r'|email|text|applied|unchanged|removed|conflict|rejected|not_found|PASS|FAIL: .*)$', re.S)


def parse_raw(raw):
    """the K4_RESULT object out of one runner output (the kt-sql envelope: one JSON line, then the status line)"""
    lines = [x for x in raw.replace('\r\n', '\n').split('\n') if x.strip()]
    if not lines or lines[-1].strip() != 'kt-sql: HTTP 400':
        raise ValueError(f'not a rolled-back answer (status line {lines[-1] if lines else "none"!r}); HTTP 200 would mean the call COMMITTED')
    msg = json.loads(lines[0])['message']
    i = msg.find(MARKER + ' ')
    if i < 0:
        raise ValueError('no K4_RESULT in the answer: ' + msg[:400])
    obj, _end = json.JSONDecoder().raw_decode(msg, i + len(MARKER) + 1)
    return obj


def scrub(obj):
    """every server uuid -> a placeholder by first appearance (sorted-key serialisation); timings dropped; every key and
    string value checked against the allow-lists. Raises on anything else."""
    obj = {k: v for k, v in obj.items() if k not in ('ms', 'ms_conversion')}
    text = json.dumps(obj, sort_keys=True, ensure_ascii=False)
    found = []
    for u in UUID.findall(text):
        if not u.startswith(FIXTURE_UUID) and u not in found:
            found.append(u)
    fixture = set(u for u in UUID.findall(text) if u.startswith(FIXTURE_UUID))
    mp = {u: PLACEHOLDER.format(n) for n, u in enumerate(found, 1)}
    if set(mp.values()) & fixture:
        raise ValueError('a placeholder collides with a fixture id')
    out = UUID.sub(lambda m: mp.get(m.group(0), m.group(0)), text)
    res = json.loads(out)
    # a unit's FAIL detail is cut at a fixed length, which can cut a server uuid in two: such a fragment is not a whole
    # uuid, so it is not mapped above; it is replaced by <cut id>
    res['units'] = {k: PARTIAL.sub('<cut id>', v) for k, v in res.get('units', {}).items()}
    if len(set(UUID.findall(out))) != len(set(UUID.findall(text))):
        raise ValueError('the scrub merged two ids')

    def walk(v, path):
        if isinstance(v, dict):
            for k, x in v.items():
                if path[-1:] != ['deals'] and path[-1:] != ['units'] and k not in ALLOWED_KEYS:
                    raise ValueError(f'key {k!r} at {"/".join(path)} is not allow-listed')
                if path[-1:] == ['units'] and not re.match(r'^U\d_\w+$', k):
                    raise ValueError(f'unit key {k!r}')
                walk(x, path + [k])
        elif isinstance(v, list):
            for x in v:
                walk(x, path)
        elif isinstance(v, str) and not SAFE_VALUE.match(v):
            raise ValueError(f'value {v[:80]!r} at {"/".join(path)} is not allow-listed')
    walk(res, ['root'])
    for k in res['deals']:
        if not k.startswith(FIXTURE_UUID):
            raise ValueError(f'deal key {k!r}')
    return res, len(mp)


def record(raw, mode, files_md5):
    """the recording for mode: the scrubbed answer plus the md5s of the stage text and script it came from"""
    obj = parse_raw(raw)
    if obj.get('mode') != mode:
        raise ValueError(f"the answer is mode {obj.get('mode')!r}, not {mode!r}")
    res, n = scrub(obj)
    return {'source': files_md5, **res}, n


def verdict(rec):
    """PASS when every unit passes; CAUGHT when each declared catcher of the mode is red; else NOT OK"""
    units = rec['units']
    if set(units) != set(UNITS):
        return f'NOT OK: units {sorted(units)}'
    red = sorted(k for k, v in units.items() if v != 'PASS')
    if rec['mode'] == 'real':
        return 'PASS' if not red else f'NOT OK: red {red}'
    missed = [c for c in CATCHERS[rec['mode']] if c not in red]
    return 'CAUGHT ' + ','.join(red) if not missed else f'NOT OK: not caught by {missed}'


def problems(KIT, here, outs, rel):
    """the desktop-pass rules for gen.py check: the folder holds exactly the generated stage files, script.json and the
    recordings; each stage file has the rolled-back shape (one result RAISE, last; no transaction control), the dry-run
    guard and the two bounds; each recording names the md5 of the stage text and of the script it was recorded from, and
    reads its mode's verdict"""
    import importlib.util as _ilu
    spec = _ilu.spec_from_file_location('call_shape_k4', os.path.join(here, '..', 'backlog-4263-sync2-t', 'call_shape.py'))
    cs = _ilu.module_from_spec(spec)
    spec.loader.exec_module(cs)
    bad = []
    d = os.path.join(here, DIR)
    want = {f.split('/')[-1] for f in FILES} | {SCRIPT.split('/')[-1]} | {f.split('/')[-1] for f in RECORDINGS.values()}
    have = set(os.listdir(d)) if os.path.isdir(d) else set()
    if have - want:
        bad.append(f'desktop-pass: files not generated or recorded here: {sorted(have - want)}')
    for f in FILES:
        t = outs.get(f'{rel}/{f}')
        if t is None:
            bad.append(f'desktop-pass: {f} not generated')
            continue
        for x in cs.KINDS['rolled_back'](t):
            bad.append(f'desktop-pass: {f} (rolled_back): {x}')
        if KIT.guard(True) not in t or t.count('$guard') != 2 or KIT.REFUSE_HOSTED not in t:
            bad.append(f'desktop-pass: {f}: the dry-run guard is missing or altered')
        if "SET LOCAL statement_timeout = '25s';" not in t or t.count('statement_timeout') != 2:
            bad.append(f'desktop-pass: {f}: the two statement bounds are not exactly the kit\'s')
        if re.search(r'(?im)^\s*(COMMIT|ROLLBACK|BEGIN\s*;|SAVEPOINT)', t.split(f'${TAG}$', 1)[0]):
            bad.append(f'desktop-pass: {f}: transaction control before the stage block')
    sp = os.path.join(here, SCRIPT)
    smd5 = md5(open(sp, encoding='utf-8').read()) if os.path.exists(sp) else None
    for mode, f in RECORDINGS.items():
        p = os.path.join(here, f)
        if not os.path.exists(p):
            bad.append(f'desktop-pass: {f} not recorded yet')
            continue
        rec = json.loads(zid_decode(open(p, encoding='utf-8').read()))
        stage = [s for s, v in FILES.items() if v[0] == mode][0]
        src = rec.get('source', {})
        if src.get('stage_md5') != md5(outs.get(f'{rel}/{stage}', '')) or src.get('script_md5') != smd5:
            bad.append(f'desktop-pass: {f} was recorded from another stage text or script (re-send {stage} and record it again)')
        v = verdict(rec)
        if not v.startswith(FILES[stage][3]):
            bad.append(f'desktop-pass: {f} reads {v}, not {FILES[stage][3]}')
    return bad
