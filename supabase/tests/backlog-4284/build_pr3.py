"""BACKLOG-4284 PR-3 (portal): the one rolled-back capture call, harness-4284p-capture.sql.

Imported by build_pr2.py (build.py write / check cover it, with the keyed-statement and pre-send rules of the PR-2
calls). Like every PR-2 call it is ONE transaction that ends in RAISE EXCEPTION: it applies migrations 20261217100000
and 20261217110000 as committed, makes the PR-2 fixtures (no large templates) plus two templates of its own, and calls
the three anon wrappers the portal calls (mcp_template_access, mcp_list_checklist_templates, mcp_attach_template) the
way the portal calls them (pg_temp.tool: role anon, portal secret, token digest). Each answer is returned verbatim under
its own key, ids as they come. Valid only on a database where neither migration is applied (fail closed otherwise).

Each part runs in its own subtransaction that undoes itself, so every part starts from the same fixtures; a part that
raises records its step name, SQLSTATE and message and the call goes on. The answer is built in a guarded block and
the last statement raises a plain text variable.

The portal fixture file broker-portal/__tests__/mcp/fixtures/checklist-templates-4284.json is written from the saved
answer by:  python3 -I supabase/tests/backlog-4284/build_pr3.py fixtures <saved answer file>
broker-portal/__tests__/mcp/fixtures/checklist-attach-4284-capture7.json is written from PR-2's saved capture answer by:
            python3 -I supabase/tests/backlog-4284/build_pr3.py fixtures-pr2 <answer-capture-7.txt>
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
FIXTURE_OUT = 'broker-portal/__tests__/mcp/fixtures/checklist-templates-4284.json'
# the attach answers already saved from PR-2's capture call (harness-4284w-capture.sql, answer-capture-7.txt, migration md5s
# as merged): d1.attach and d1b.attach, both status added with 3 items
FIXTURE_PR2_OUT = 'broker-portal/__tests__/mcp/fixtures/checklist-attach-4284-capture7.json'
TAG = 'PORTAL-CAPTURE-ANSWER'

HEAD_NOTE = """-- portal capture (BACKLOG-4284 PR-3): the answers of mcp_template_access, mcp_list_checklist_templates and
-- mcp_attach_template, verbatim, one key per shape the portal parses; ids are this call's
"""

# Two templates of this call (direct inserts with the columns and the session_replication_role setting of the PR-2
# large-template fixture, FIXTURES_HEAVY in build_pr2.py, which ran on the test project on 2026-12-16):
#   T_p201  201 short items: list items_omitted by count, attach too_large (checklist_template_items_title_check:
#           'Step <n>' is 1..300 characters after btrim)
#   T_pmb   60 items of 300 four-byte characters (about 72,000 bytes of item titles): attach and list items_omitted by
#           bytes (title_check counts characters: 300)
FIXTURES_P = r"""DO $fxp$
BEGIN
  PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY['T_p201', 'T_pmb']) x;
  SET LOCAL session_replication_role = replica;
  INSERT INTO public.checklist_templates (id, organization_id, name, sort_order, owner_user_id) VALUES
    (pg_temp.f('T_p201'), pg_temp.f('O'), 'KT4284p over the cap', 11, NULL),
    (pg_temp.f('T_pmb'), pg_temp.f('O'), 'KT4284p multibyte', 15, NULL);
  INSERT INTO public.checklist_template_items (template_id, title, is_required, sort_order)
  SELECT pg_temp.f('T_p201'), 'Step ' || g, g % 3 = 0, g FROM generate_series(1, 201) g;
  INSERT INTO public.checklist_template_items (template_id, title, is_required, sort_order)
  SELECT pg_temp.f('T_pmb'), repeat(chr(128512), 300), false, g FROM generate_series(1, 60) g;
  SET LOCAL session_replication_role = origin;
  PERFORM pg_temp.fx_check('T_p201 and T_pmb', (SELECT count(*) FROM public.checklist_template_items WHERE template_id IN (pg_temp.f('T_p201'), pg_temp.f('T_pmb'))) = 261, NULL);
END
$fxp$;
"""

PARTS_SQL = r"""-- one part: q run in its own subtransaction that undoes itself; its value, or its error (step, SQLSTATE, message)
CREATE FUNCTION pg_temp.cp_part(cp_name text, cp_q text) RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE cp_r jsonb; cp_st text; cp_msg text; cp_det text; cp_res jsonb;
BEGIN
  BEGIN
    EXECUTE cp_q INTO cp_r;
    cp_res := jsonb_build_object('answer', cp_r);
    RAISE EXCEPTION 'undo-part';
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS cp_st = RETURNED_SQLSTATE, cp_msg = MESSAGE_TEXT, cp_det = PG_EXCEPTION_DETAIL;
    IF cp_msg <> 'undo-part' THEN
      cp_res := jsonb_build_object('error', jsonb_build_object('step', cp_name, 'sqlstate', cp_st, 'message', left(cp_msg, 500), 'detail', left(cp_det, 500)));
    END IF;
  END;
  RETURN jsonb_build_object(cp_name, cp_res);
END $h$;
-- the three include_items pages, each from the next_cursor of the one before
CREATE FUNCTION pg_temp.cp_pages() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE cp_p1 jsonb; cp_p2 jsonb; cp_p3 jsonb;
BEGIN
  cp_p1 := pg_temp.lst('KA3', true, NULL);
  cp_p2 := pg_temp.lst('KA3', true, cp_p1 -> 'result' -> 'page' ->> 'next_cursor');
  cp_p3 := pg_temp.lst('KA3', true, cp_p2 -> 'result' -> 'page' ->> 'next_cursor');
  RETURN jsonb_build_object('p1', cp_p1, 'p2', cp_p2, 'p3', cp_p3);
END $h$;
-- a second attach of the same template without request_id
CREATE FUNCTION pg_temp.cp_exists() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE cp_a jsonb; cp_b jsonb;
BEGIN
  cp_a := pg_temp.att('KA3', 'dD', 'T_brok', NULL);
  cp_b := pg_temp.att('KA3', 'dD', 'T_brok', NULL);
  RETURN jsonb_build_object('first', cp_a, 'second', cp_b);
END $h$;
-- attach with a request_id, the desktop removes the checklist (push remove), the same request again
CREATE FUNCTION pg_temp.cp_replay_removed() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE cp_a jsonb; cp_c jsonb; cp_b jsonb;
BEGIN
  cp_a := pg_temp.att('KA3', 'dD', 'T_brok', 'req-p3-replay');
  cp_c := pg_temp.push('A', 'IA', jsonb_build_array(jsonb_build_object('op_id', gen_random_uuid(), 'kind', 'remove', 'entity', 'checklist',
            'id', cp_a -> 'result' -> 'checklist' ->> 'checklist_id', 'deal_id', pg_temp.s('dD'))));
  cp_b := pg_temp.att('KA3', 'dD', 'T_brok', 'req-p3-replay');
  RETURN jsonb_build_object('first', cp_a, 'remove_push', cp_c, 'replay', cp_b);
END $h$;
-- one_computer on and another computer the account's active one (as check C6b of the PR-2 calls)
CREATE FUNCTION pg_temp.cp_inactive() RETURNS jsonb LANGUAGE plpgsql AS $h$
DECLARE cp_c jsonb;
BEGIN
  UPDATE public.cloud_release_switches SET one_computer = true WHERE id;
  PERFORM pg_temp.put('IZ', gen_random_uuid());
  cp_c := pg_temp.as_user('A', format('SELECT public.cloud_claim_install(%L::uuid, %L::uuid, true)', pg_temp.s('A'), pg_temp.s('IZ')));
  RETURN jsonb_build_object('claim', cp_c, 'attach', pg_temp.att('KA3', 'dD', 'T_brok', NULL));
END $h$;
-- the 20-a-day attach counter full (as check C11c)
CREATE FUNCTION pg_temp.cp_rate() RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  INSERT INTO public.mcp_rate_counters (bucket, window_start, count) VALUES ('attach_tpl_user:' || pg_temp.s('A'), public._mcp_window(interval '1 day'), 20);
  RETURN pg_temp.att('KA3', 'dD', 'T_brok', NULL);
END $h$;
-- the write switch off (as check C6c): access, list and attach of a todo connection
CREATE FUNCTION pg_temp.cp_write_off() RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  UPDATE public.mcp_write_settings SET writes_enabled = false WHERE id;
  RETURN jsonb_build_object('access', pg_temp.access('KA3'), 'list', pg_temp.lst('KA3', false, NULL), 'attach', pg_temp.att('KA3', 'dD', 'T_brok', NULL));
END $h$;
-- a todo connection of B, a member of O without Keepr Cloud (B has no deal: the attach of A's deal answers not_found)
CREATE FUNCTION pg_temp.cp_unentitled() RETURNS jsonb LANGUAGE plpgsql AS $h$
BEGIN
  PERFORM pg_temp.conn('KB3', 'B', 'mcp:todos', 3);
  RETURN jsonb_build_object('access', pg_temp.access('KB3'), 'list', pg_temp.lst('KB3', false, NULL), 'attach', pg_temp.att('KB3', 'dD', 'T_brok', NULL));
END $h$;
"""

# (key, query): the order is the order of the answer
PARTS = [
    ('access_todos_v3', "SELECT pg_temp.access('KA3')"),
    ('access_todos_v2', "SELECT pg_temp.access('KA2')"),
    ('access_read_v3', "SELECT pg_temp.access('KR3')"),
    ('access_unknown_token', "SELECT pg_temp.access('KZ_unknown')"),
    ('list_no_items', "SELECT pg_temp.lst('KA3', false, NULL)"),
    ('list_items_pages', "SELECT pg_temp.cp_pages()"),
    ('list_feature_off', "SELECT pg_temp.lst('KF3', false, NULL)"),
    ('list_read_scope', "SELECT pg_temp.lst('KR3', false, NULL)"),
    ('list_todos_v2', "SELECT pg_temp.lst('KA2', false, NULL)"),
    ('list_bad_cursor', "SELECT pg_temp.lst('KA3', false, '1|not-a-uuid')"),
    ('attach_added', "SELECT pg_temp.att('KA3', 'dD', 'T_brok', 'req-p3-added')"),
    ('attach_exists', "SELECT pg_temp.cp_exists()"),
    ('attach_replay_removed', "SELECT pg_temp.cp_replay_removed()"),
    ('attach_locked', "SELECT pg_temp.att('KA3', 'dL', 'T_brok', NULL)"),
    ('attach_is_removed', "SELECT pg_temp.att('KA3', 'dR', 'T_brok', NULL)"),
    ('attach_items_omitted', "SELECT pg_temp.att('KA3', 'dD', 'T_pmb', NULL)"),
    ('attach_not_found', "SELECT pg_temp.att('KA3', 'dD', 'T_bown', NULL)"),
    ('attach_too_large', "SELECT pg_temp.att('KA3', 'dD', 'T_p201', NULL)"),
    ('attach_todos_v2', "SELECT pg_temp.att('KA2', 'dD', 'T_brok', NULL)"),
    ('attach_bad_id', "SELECT pg_temp.att('KA3', 'dD', 'not-a-uuid', NULL)"),
    ('attach_empty_template', "SELECT pg_temp.att('KA3', 'dD', 'T_0', NULL)"),
    ('attach_read_scope', "SELECT pg_temp.att('KR3', 'dD', 'T_brok', NULL)"),
    ('attach_inactive_computer', "SELECT pg_temp.cp_inactive()"),
    ('attach_rate_limited', "SELECT pg_temp.cp_rate()"),
    ('write_switch_off', "SELECT pg_temp.cp_write_off()"),
    ('unentitled_member', "SELECT pg_temp.cp_unentitled()"),
]

# Not captured here: attach not_entitled. The attach of an unentitled person reaches the core's entitlement check only on
# that person's own deal; making one needs Keepr Cloud on (cloud_upsert_deal), and turning it off afterwards
# (set_my_cloud_autosave false) deletes the person's deals and disconnects every AI app (20261209100000:325-358), which
# writes tables outside the PR-2 calls' list. The list tool's not_entitled is captured (unentitled_member).
# what each part must answer for the fixture file to be written (a refusal where a frame was expected is not a fixture)
def _st(a):
    return (a or {}).get('result', {}).get('status')
def _err(a):
    return (a or {}).get('error')
def _cl(a):
    return ((a or {}).get('result') or {}).get('checklist') or {}
def _pg(a):
    return ((a or {}).get('result') or {}).get('page') or {}
EXPECT = {
    'access_todos_v3': lambda a: a == {'ok': True, 'templates': True},
    'access_todos_v2': lambda a: a == {'ok': True, 'templates': False},
    'access_read_v3': lambda a: a == {'ok': True, 'templates': False},
    'access_unknown_token': lambda a: a == {'ok': False, 'error': 'not_connected'},
    'list_no_items': lambda a: a.get('ok') is True and _pg(a).get('next_cursor') is None and all('items' not in t and 'items_omitted' not in t for t in a['result']['templates']),
    'list_items_pages': lambda a: (_pg(a['p1']).get('next_cursor') and _pg(a['p2']).get('next_cursor') and _pg(a['p3']).get('next_cursor') is None
                                   and [t.get('items_omitted') for t in a['p2']['result']['templates']] == [True]
                                   and any(t.get('items_omitted') for t in a['p3']['result']['templates'])
                                   and any(t.get('items') == [] for t in a['p3']['result']['templates'])),
    'list_feature_off': lambda a: a.get('ok') is True and a['result']['organization'] is None and a['result']['templates'] == [],
    'list_read_scope': lambda a: _err(a) == 'read_only',
    'list_todos_v2': lambda a: _err(a) == 'reconnect_needed',
    'list_bad_cursor': lambda a: _err(a) == 'invalid_input',
    'attach_added': lambda a: _st(a) == 'added' and _cl(a).get('removed') is False,
    'attach_exists': lambda a: _st(a['second']) == 'exists' and _cl(a['second']).get('checklist_id') == _cl(a['first']).get('checklist_id'),
    'attach_replay_removed': lambda a: _st(a['replay']) == 'added' and _cl(a['replay']).get('removed') is True,
    'attach_locked': lambda a: _st(a) == 'locked' and a['result']['checklist'] is None,
    'attach_is_removed': lambda a: _st(a) == 'is_removed' and a['result']['checklist'] is None,
    'attach_items_omitted': lambda a: _st(a) == 'added' and _cl(a).get('items_omitted') is True and 'items' not in _cl(a),
    'attach_not_found': lambda a: _err(a) == 'not_found',
    'attach_too_large': lambda a: _err(a) == 'too_large',
    'attach_todos_v2': lambda a: _err(a) == 'reconnect_needed',
    'attach_bad_id': lambda a: _err(a) == 'invalid_input',
    'attach_empty_template': lambda a: _err(a) == 'invalid_input',
    'attach_read_scope': lambda a: _err(a) == 'read_only',
    'attach_inactive_computer': lambda a: _err(a['attach']) == 'computer_not_active',
    'attach_rate_limited': lambda a: _err(a) == 'rate_limited',
    'write_switch_off': lambda a: a['access'] == {'ok': True, 'templates': False} and _err(a['list']) == 'read_only' and _err(a['attach']) == 'read_only',
    'unentitled_member': lambda a: _err(a['list']) == 'not_entitled' and _err(a['attach']) == 'not_found',
}
assert set(EXPECT) == {k for k, _ in PARTS}
DROP = [('attach_replay_removed', 'remove_push'), ('attach_inactive_computer', 'claim')]


def lit(s):
    return "'" + s.replace("'", "''") + "'"


def capture_sql(mig1_md5, mig2_md5):
    calls = ''.join(f"    cp_out := cp_out || pg_temp.cp_part({lit(k)}, {lit(q)});\n" for k, q in PARTS)
    return (PARTS_SQL + "DO $pcap$\nDECLARE cp_out jsonb := '{}'; cp_ans text;\nBEGIN\n  BEGIN\n" + calls
            + f"    cp_ans := jsonb_build_object('migration_md5', {lit(mig1_md5)}, 'write_side_md5', {lit(mig2_md5)}, 'parts', cp_out)::text;\n"
            + "  EXCEPTION WHEN OTHERS THEN\n    cp_ans := 'BUILD-ERROR ' || SQLSTATE || ' ' || left(SQLERRM, 500);\n  END;\n"
            + f"  RAISE EXCEPTION '{TAG} %', cp_ans;\nEND\n$pcap$;\n")


def capture_call(head, body_common, mig1_md5, mig2_md5):
    return head + HEAD_NOTE + body_common + FIXTURES_P + capture_sql(mig1_md5, mig2_md5)


# ---------------------------------------------------------------------------------------------- fixture writer
UUID_RE = r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'


def _write(text, out):
    ids = []
    for u in re.findall(UUID_RE, text):
        if u not in ids:
            ids.append(u)
    for n, u in enumerate(ids, 1):
        text = text.replace(u, f'<id:{n}>')
    open(os.path.join(REPO, out), 'w', encoding='utf-8').write(text + '\n')
    print('wrote', out, len(ids), 'ids')


def fixtures_pr2(path):
    s = open(path, encoding='utf-8').read()
    msg = json.JSONDecoder().raw_decode(s)[0]['message']
    i = msg.index('CAPTURE-ANSWER ') + len('CAPTURE-ANSWER ')
    ans = json.loads(msg[i:msg.index('\nCONTEXT', i)])
    want = {'migration_md5': '1fa6cae9f6aac211f1f64fe14a83695b', 'write_side_md5': '96e2b0d3fd2e31b0911d85c67ebbeafb'}
    if {k: ans.get(k) for k in want} != want:
        raise SystemExit(f'not an answer at the merged migrations: {[ans.get(k) for k in want]}')
    text = json.dumps({'source': os.path.basename(path), **want,
                       'answers': {'d1_attach': ans['capture']['d1']['attach'], 'd1b_attach': ans['capture']['d1b']['attach']}},
                      indent=1, sort_keys=True, ensure_ascii=False)
    _write(text, FIXTURE_PR2_OUT)


def read_answer(path):
    s = open(path, encoding='utf-8').read()
    j = json.JSONDecoder().raw_decode(s)[0]
    msg = j['message']
    i = msg.index(TAG + ' ') + len(TAG) + 1
    return json.loads(msg[i:msg.index('\nCONTEXT', i)])


def fixtures(path):
    ans = read_answer(path)
    bad = {k: v['error'] for k, v in ans['parts'].items() if 'error' in v}
    if bad:
        raise SystemExit(f'parts with errors, no fixture written: {bad}')
    if set(ans['parts']) != set(EXPECT):
        raise SystemExit(f'parts differ from this file: {sorted(set(ans["parts"]) ^ set(EXPECT))}')
    unexpected = []
    for k, ok in EXPECT.items():
        try:
            good = bool(ok(ans['parts'][k]['answer']))
        except Exception as e:  # noqa: BLE001  (a missing key is a wrong answer)
            good = False
        if not good:
            unexpected.append(k)
    if unexpected:
        raise SystemExit(f'parts that did not answer as expected, no fixture written: {unexpected}')
    answers = {k: v['answer'] for k, v in ans['parts'].items()}
    # not parsed by the portal and not written to the fixture: the desktop push answer (it carries this call's clock
    # stamps) and the install claim answer; each part keeps the answers of the tools the portal calls
    for part, key in DROP:
        del answers[part][key]
    text = json.dumps({'source': os.path.basename(path), 'migration_md5': ans['migration_md5'], 'write_side_md5': ans['write_side_md5'],
                       'left_out': [f'{p}.{k}' for p, k in DROP], 'answers': answers}, indent=1, sort_keys=True, ensure_ascii=False)
    if re.search(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}', text):
        raise SystemExit('a timestamp is left in the fixture text')
    _write(text, FIXTURE_OUT)


if __name__ == '__main__':
    if sys.argv[1:2] == ['fixtures'] and len(sys.argv) == 3:
        fixtures(sys.argv[2])
    elif sys.argv[1:2] == ['fixtures-pr2'] and len(sys.argv) == 3:
        fixtures_pr2(sys.argv[2])
    else:
        print(__doc__)
        sys.exit(2)
