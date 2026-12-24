"""BACKLOG-4284: the committed hosted-test sitting kit (lane decision 117, Q2 and Q3).

Writes and checks:
  apply-20261217100000.sql, apply-20261217110000.sql, apply-20261217120000.sql
      each = the migration file byte for byte, then exactly one ledger INSERT (the 4271 apply-file shape). A version in
      MARKERS (not yet sent) has one line before the migration bytes, "-- marker: <token>\n", <token> a block tag of
      the migration; the others have no header lines.
  harness-4284-g2-cold.sql
      ONE rolled-back call for gate G2 on a database where 20261217100000 and 20261217110000 are COMMITTED. It refuses
      unless both ledger rows exist and the 16 function bodies equal the post-check md5s
      (backlog-4263-prod/postcheck-20261217100000.sql and -110000.sql, the `fn` rows). It makes its own fixtures, times
      the first attach of a 200-item template as postgres through public.mcp_attach_template, then one attach of a
      second 200-item template through the anon wrapper path under anon's 3 s limit, and ends in an unconditional
      outer RAISE carrying the answer ('G2-ANSWER {...}').

Usage (from the repo root):
  python3 -I supabase/tests/backlog-4284/build_sitting.py write
  python3 -I supabase/tests/backlog-4284/build_sitting.py check [--mig-dir DIR] [--apply-dir DIR]
      exits 1 when: an apply file's first len(migration) bytes do not have the migration file's md5; its tail is not the
      ledger INSERT of its own version and name; its md5 is not the pinned one; it differs from what write makes; the
      G2 file differs from what write makes, or breaks the pre-send rules (last statement an unconditional outer RAISE
      EXCEPTION, no COMMIT, session_replication_role only by SET LOCAL), the keyed-statement rule, or prints more than a
      variable in its final RAISE. --mig-dir / --apply-dir read copies (for mutation controls).
  python3 -I supabase/tests/backlog-4284/build_sitting.py judge <answer file>
      prints one verdict (this rule governs; the pass line in the G2 file's header comment predates it):
        FAIL (exit 1)              refused / no answer; run 1 or run 2 not an added attach of 200 written items;
                                   run 1 (cold, postgres) >= 3000 ms; run 2 (anon, at the cap) >= 3000 ms.
        CAP RE-OPENS (exit 3)      1500 < run 1 < 3000 ms (decision 110; PLAN-S1 section 6: cap needs cold time <= 1.5 s).
        SESSION NOT FRESH (exit 4) backend age at transaction start (run1_session_age_ms - run1_tx_start_to_step_ms) above
                                   5000 ms or absent: run 1 is not shown to be the first touch of a new backend.
        PASS (exit 0)              otherwise.
  python3 -I supabase/tests/backlog-4284/build_sitting.py footprint
      the G2 call's own-statement tables and named public functions against harness-4284w-time-cap-anon.sql (also in check).
  python3 -I supabase/tests/backlog-4284/build_sitting.py selftest [--control-green-ok]
      the check and the judge on planted inputs (with --control-green-ok one case expects the wrong verdict: exit 1).
"""
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
MIGDIR = os.path.join(REPO, 'supabase', 'migrations')
PROD = os.path.join(REPO, 'supabase', 'tests', 'backlog-4263-prod')
REL = 'supabase/tests/backlog-4284'
G2_FILE = 'harness-4284-g2-cold.sql'

# version -> migration file name (the ledger name is the file name without the version and the extension)
MIGRATIONS = {
    '20261217100000': '20261217100000_backlog_4284_templates_read_side.sql',
    '20261217110000': '20261217110000_backlog_4284_templates_write_side.sql',
    '20261217120000': '20261217120000_backlog_4284_templates_consent_gate.sql',
}
# whole apply-file md5s, as composed by the sitting prep and named in lane decision 117
PINNED = {
    '20261217100000': 'b2ed61b5be13696ac58ab01fc35a8ebb',
    '20261217110000': '10b4cc6f5462d2f9546fff73ec7bdf84',
    '20261217120000': '71707f038bbc3f8011187e0a91f58e2b',
}
MARKERS = {'20261217120000': 'pre4284c'}
md5 = lambda b: hashlib.md5(b).hexdigest()


def ledger_name(version):
    f = MIGRATIONS[version]
    return f[len(version) + 1:-len('.sql')]


def ledger_insert(version, name):
    return (f"\nINSERT INTO supabase_migrations.schema_migrations (version, name, statements)\n"
            f"VALUES ('{version}', '{name}', ARRAY[]::text[]);\n").encode('utf-8')


def read_bytes(path):
    with open(path, 'rb') as fh:
        return fh.read()


def marker_line(version):
    return f'-- marker: {MARKERS[version]}\n'.encode('utf-8') if version in MARKERS else b''


def apply_bytes(version, mig_dir=MIGDIR):
    return marker_line(version) + read_bytes(os.path.join(mig_dir, MIGRATIONS[version])) + ledger_insert(version, ledger_name(version))


def apply_problems(version, mig, whole):
    """problems of one apply file against its migration bytes"""
    bad = []
    head = marker_line(version)
    if whole[:len(head)] != head:
        bad.append(f'apply-{version}.sql: line 1 is not {head!r}')
    if version in MARKERS and f'${MARKERS[version]}$'.encode('utf-8') not in mig:
        bad.append(f'apply-{version}.sql: the marker {MARKERS[version]} is not a block tag of the migration')
    apply_ = whole[len(head):]
    n = len(mig)
    if md5(apply_[:n]) != md5(mig):
        bad.append(f'apply-{version}.sql: the first {n} bytes have md5 {md5(apply_[:n])}, the migration file {md5(mig)}')
    tail = apply_[n:]
    m = re.fullmatch(rb"\nINSERT INTO supabase_migrations\.schema_migrations \(version, name, statements\)\n"
                     rb"VALUES \('(\d{14})', '([a-z0-9_]+)', ARRAY\[\]::text\[\]\);\n", tail)
    if not m:
        bad.append(f'apply-{version}.sql: the bytes after the migration are not one ledger INSERT: {tail[:120]!r}')
    else:
        if m.group(1).decode() != version:
            bad.append(f'apply-{version}.sql: the ledger INSERT writes version {m.group(1).decode()}, not {version}')
        if m.group(2).decode() != ledger_name(version):
            bad.append(f'apply-{version}.sql: the ledger INSERT writes name {m.group(2).decode()}, not {ledger_name(version)}')
    if md5(whole) != PINNED[version]:
        bad.append(f'apply-{version}.sql: md5 {md5(whole)} is not the pinned {PINNED[version]}')
    return bad


# ---------------------------------------------------------------------------------------------- G2
def postcheck_bodies():
    """sig -> body md5 from the post-checks of 20261217100000 then 20261217110000 (the later one wins)"""
    out = {}
    for v in ('20261217100000', '20261217110000'):
        t = open(os.path.join(PROD, f'postcheck-{v}.sql'), encoding='utf-8', newline='').read()
        m = re.search(r"\nfn\(sig, md5,[^\n]*AS \(VALUES\n(.*?)\)\),\n[a-z_]+\(", t, re.S)
        assert m, ('no fn rows in the post-check', v)
        block = m.group(1)
        rows = re.findall(r"^\s*\('(public\.[^']+)', '([0-9a-f]{32})', '", block, re.M)
        assert len(rows) == block.count('\n') + 1, ('fn rows not all parsed', v, len(rows))
        out.update(dict(rows))
    return out


def g2_text():
    import build as b1
    import build_pr2 as b2
    bodies = postcheck_bodies()
    assert len(bodies) == 16, ('expected 16 function bodies from the two post-checks', len(bodies))
    vals = ',\n'.join(f"      ('{s}', '{h}')" for s, h in sorted(bodies.items()))
    mig1 = md5(read_bytes(os.path.join(MIGDIR, MIGRATIONS['20261217100000'])))
    mig2 = md5(read_bytes(os.path.join(MIGDIR, MIGRATIONS['20261217110000'])))
    head = f"""-- {G2_FILE} (generated by {REL}/build_sitting.py; do not hand-edit). One call. Ends in RAISE: the transaction rolls back, nothing persists.
-- A call that answers HTTP 200 COMMITTED: stop and report.
-- Gate G2 (lane decision 117, Q3 option B): valid only where migrations 20261217100000 (md5 {mig1}) and
-- 20261217110000 (md5 {mig2}) are COMMITTED; it refuses otherwise ('G2-REFUSED').
-- Send once, as the first call of a new session after at least 15 minutes with no call to this database.
-- Run 1: the first attach of the session, a 200-item template, as postgres through public.mcp_attach_template (no role
-- limit). Run 2: a second 200-item template through the anon wrapper path under anon's 3 s statement_timeout.
-- Pass (judge): run 2 answers added, writes its 200 items, under 3000 ms.
-- LIMITATION: the fixture rows are written by this call, so they sit in cache; the number measures session start and
-- relation / plan first touch, not disk reads. The deal holds 0 items at run 1 and 200 at run 2. Run 2 is the second
-- attach of the session. No attach, template or todo tool call runs before run 1. The fixture calls
-- (mcp_register_client, assign_member_addon, set_my_cloud_autosave, cloud_upsert_deal) run before it in the same
-- session; whether they share helper functions with the attach path is UNTRACED.
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '3s';
SET LOCAL idle_in_transaction_session_timeout = '60s';
-- refuse unless both migrations are committed and the bodies are the post-checks' bodies
DO $g2pre$
DECLARE bad text[] := '{{}}';
BEGIN
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261217100000') THEN
    bad := bad || 'ledger row 20261217100000 missing'::text;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '20261217110000') THEN
    bad := bad || 'ledger row 20261217110000 missing'::text;
  END IF;
  SELECT bad || coalesce(array_agg(e.sig || ' body md5 ' || coalesce(md5(p.prosrc), 'absent') || ', want ' || e.want ORDER BY e.sig), '{{}}')
    INTO bad
    FROM (VALUES
{vals}) e(sig, want)
    LEFT JOIN pg_catalog.pg_proc p ON p.oid = pg_catalog.to_regprocedure(e.sig)
   WHERE md5(p.prosrc) IS DISTINCT FROM e.want;
  IF cardinality(bad) > 0 THEN
    RAISE EXCEPTION 'G2-REFUSED %', array_to_string(bad, '; ');
  END IF;
END
$g2pre$;
CREATE TEMP TABLE t_stamp (k text PRIMARY KEY, v jsonb) ON COMMIT DROP;
CREATE TEMP TABLE t_time (k text PRIMARY KEY, v jsonb) ON COMMIT DROP;
"""
    fixtures = r"""-- fixtures (statements as in build.py FIXTURES and build_pr2.py FIXTURES2 / FIXTURES_HEAVY): one user A in one
-- brokerage O (team plan, checklists on), Keepr Cloud on, one write connection KA3 approved on version 3, one deal dD,
-- two 200-item templates T_a and T_b. No attach, template or todo tool is called here.
DO $g2fx$
DECLARE r jsonb;
BEGIN
  PERFORM pg_temp.put('RUN', gen_random_uuid());
  PERFORM pg_temp.put(x, gen_random_uuid()) FROM unnest(ARRAY['A', 'O', 'IA', 'T_a', 'T_b']) x;
  -- DIRECT (GoTrue and the billing flows write these): user, organization, member, plan, templates
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  VALUES (pg_temp.f('A'), 'fx4284g2-' || left(pg_temp.s('RUN'), 8) || '-a@example.test', 'authenticated', 'authenticated',
          '00000000-0000-0000-0000-000000000000', '{"provider":"email"}', '{}', now(), now());
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  VALUES (pg_temp.f('A'), 'fx4284g2-' || left(pg_temp.s('RUN'), 8) || '-a@example.test', 'email', pg_temp.s('A'), 'Fixture 4284 G2 A')
  ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug)
  VALUES (pg_temp.f('O'), 'Fixture 4284 G2 O', 'fx4284g2-o-' || left(pg_temp.s('RUN'), 12));
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (pg_temp.f('O'), (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1),
          '{"cloud_autosave_assignable":{"enabled":true},"transaction_checklists":{"enabled":true}}'::jsonb);
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status, created_at)
  VALUES (gen_random_uuid(), pg_temp.f('O'), pg_temp.f('A'), 'agent', 'active', now() - interval '20 days');
  INSERT INTO public.checklist_templates (id, organization_id, name, sort_order, owner_user_id) VALUES
    (pg_temp.f('T_a'), pg_temp.f('O'), 'KT4284 G2 two hundred a', 10, NULL),
    (pg_temp.f('T_b'), pg_temp.f('O'), 'KT4284 G2 two hundred b', 11, NULL);
  INSERT INTO public.checklist_template_items (template_id, title, is_required, sort_order)
  SELECT pg_temp.f(v.k), 'Step ' || g, g % 3 = 0, g FROM (VALUES ('T_a', 200), ('T_b', 200)) v(k, n), generate_series(1, v.n) g;
  SET LOCAL session_replication_role = origin;
  -- MCP settings (the portal secret for this call only) and the write switch
  UPDATE public.mcp_settings SET portal_secret_prev_sha256 = sha256(convert_to(pg_temp.secret(), 'UTF8')), enabled = true WHERE id;
  UPDATE public.mcp_write_settings SET writes_enabled = true WHERE id;
  PERFORM set_config('fx.secret', pg_temp.secret(), true);
  PERFORM set_config('fx.client', pg_temp.client(), true);
  PERFORM set_config('fx.ip', encode(sha256(convert_to('fx4284g2-client-ip', 'UTF8')), 'hex'), true);
  r := pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.mcp_register_client(current_setting(''fx.secret''), current_setting(''fx.client''), ''Fixture app'', ARRAY[''https://claude.ai/api/mcp/auth_callback''], decode(current_setting(''fx.ip''), ''hex''))', 'anon'));
  PERFORM pg_temp.fx_check('register client', r ->> 'ok' = 'true', r::text);
  -- Keepr Cloud for A: add-on assigned (service_role), Keepr Cloud on (as the user)
  PERFORM set_config('fx.O', pg_temp.s('O'), true);
  PERFORM set_config('fx.u', pg_temp.s('A'), true);
  r := pg_temp.j(pg_temp.call_as(NULL, 'SELECT public.assign_member_addon(current_setting(''fx.O'')::uuid, current_setting(''fx.u'')::uuid, ''cloud_autosave'', true, NULL::timestamptz)', 'service_role'));
  PERFORM pg_temp.fx_check('assign A:O', r ->> 'state' = 'assigned', r::text);
  r := pg_temp.as_user('A', format('SELECT public.set_my_cloud_autosave(%L::uuid, true, %s, NULL::uuid)', pg_temp.s('A'),
                       (SELECT public._cloud_autosave_current_notice_version())));
  PERFORM pg_temp.fx_check('enable A:O', r ->> 'success' = 'true', r::text);
  -- the write connection, approved on approval-page version 3
  PERFORM pg_temp.conn('KA3', 'A', 'mcp:todos', 3);
  -- one_computer off while the deal is made (as build_pr2.py FIXTURES2); the deal, from the desktop install IA
  UPDATE public.cloud_release_switches SET one_computer = false WHERE id;
  PERFORM pg_temp.deal('A', 'IA', 'dD', '{}');
END
$g2fx$;
"""
    run1 = r"""-- run 1: the FIRST attach of the session, T_a (200 items), as postgres (no role limit), through the tool function
DO $g2run1$
DECLARE r jsonb; t0 timestamptz; a_sec text := pg_temp.secret(); a_dg bytea := pg_temp.dg('KA3'); a_res text := pg_temp.res();
  a_deal text := pg_temp.s('dD'); a_tpl text := pg_temp.s('T_a');
BEGIN
  -- no read of the checklist tables before the timed call: the deal was made by this call, so it holds 0 items
  INSERT INTO pg_temp.t_stamp VALUES ('run1_tx_start_to_step_ms', to_jsonb(round(extract(epoch FROM clock_timestamp() - now()) * 1000))),
    ('run1_session_age_ms', to_jsonb(round(extract(epoch FROM clock_timestamp() - (SELECT a.backend_start FROM pg_catalog.pg_stat_activity a WHERE a.pid = pg_backend_pid())) * 1000)));
  t0 := clock_timestamp();
  r := public.mcp_attach_template(a_sec, a_dg, a_res, a_deal, a_tpl, NULL);
  INSERT INTO pg_temp.t_time VALUES ('run1', jsonb_build_object('path', 'postgres: public.mcp_attach_template, first attach of the session',
    'wall_ms', round(extract(epoch FROM clock_timestamp() - t0) * 1000),
    'ok', r ->> 'ok', 'error', r ->> 'error', 'status', r -> 'result' ->> 'status', 'items_total', r -> 'result' -> 'checklist' -> 'items_total',
    'items_before', 0, 'items_after', (SELECT count(*) FROM public.cloud_deal_checklist_items t WHERE t.cloud_deal_id = pg_temp.f('dD')),
    'bytes', octet_length(r::text), 'log', pg_temp.last_log('KA3')));
END
$g2run1$;
"""
    run2 = r"""-- run 2: T_b (200 items, the cap) through the anon wrapper path: pg_temp.att -> pg_temp.tool -> pg_temp.call_as(NULL, ..., 'anon')
CREATE FUNCTION pg_temp.g2_anon() RETURNS void LANGUAGE plpgsql AS $h$
DECLARE r jsonb; t0 timestamptz := clock_timestamp(); n0 bigint;
BEGIN
  n0 := (SELECT count(*) FROM public.cloud_deal_checklist_items t WHERE t.cloud_deal_id = pg_temp.f('dD'));
  INSERT INTO pg_temp.t_stamp VALUES ('run2_tx_start_to_step_ms', to_jsonb(round(extract(epoch FROM clock_timestamp() - now()) * 1000))),
    ('run2_session_age_ms', to_jsonb(round(extract(epoch FROM clock_timestamp() - (SELECT a.backend_start FROM pg_catalog.pg_stat_activity a WHERE a.pid = pg_backend_pid())) * 1000)));
  t0 := clock_timestamp();
  BEGIN
    r := pg_temp.att('KA3', 'dD', 'T_b', NULL);
  EXCEPTION WHEN query_canceled THEN
    r := jsonb_build_object('ok', 'false', 'error', 'canceled by the 3 s statement_timeout');
  END;
  INSERT INTO pg_temp.t_time VALUES ('run2', jsonb_build_object('path', 'anon: public.mcp_attach_template as anon, second attach of the session',
    'wall_ms', round(extract(epoch FROM clock_timestamp() - t0) * 1000),
    'ok', r ->> 'ok', 'error', r ->> 'error', 'status', r -> 'result' ->> 'status', 'items_total', r -> 'result' -> 'checklist' -> 'items_total',
    'items_before', n0, 'items_after', (SELECT count(*) FROM public.cloud_deal_checklist_items t WHERE t.cloud_deal_id = pg_temp.f('dD')),
    'bytes', octet_length(r::text), 'log', pg_temp.last_log('KA3')));
END $h$;
SET LOCAL statement_timeout = '3s';
SELECT pg_temp.g2_anon();
SET LOCAL statement_timeout = '30s';
"""
    end = (r"""-- the answer: built in a guarded block, then the unconditional outer RAISE (prints one variable)
DO $g2end$
DECLARE ans text;
BEGIN
  BEGIN
    ans := jsonb_build_object('kind', 'g2_cold', 'migration_md5', '@MIG1@', 'write_side_md5', '@MIG2@',
      'ledger_4284', (SELECT coalesce(jsonb_agg(m.version ORDER BY m.version), '[]') FROM supabase_migrations.schema_migrations m
                       WHERE m.version IN ('20261217100000', '20261217110000', '20261217120000')),
      'cap', public._cloud_attach_max_items(),
      'session_started', (SELECT a.backend_start FROM pg_catalog.pg_stat_activity a WHERE a.pid = pg_backend_pid()),
      'tx_started', now(), 'at', clock_timestamp(),
      'run1', (SELECT v FROM pg_temp.t_time WHERE k = 'run1'),
      'run2', (SELECT v FROM pg_temp.t_time WHERE k = 'run2'),
      'stamps', (SELECT jsonb_object_agg(k, v) FROM pg_temp.t_stamp),
      'limitation', 'fixture rows written by this call (in cache): measures session start and relation / plan first touch; deal 0 items at run 1, 200 at run 2; run 2 is the second attach of the session')::text;
  EXCEPTION WHEN OTHERS THEN
    ans := jsonb_build_object('kind', 'g2_cold', 'answer_build_failed', SQLSTATE || ' ' || left(SQLERRM, 300))::text;
  END;
  RAISE EXCEPTION 'G2-ANSWER %', ans;
END
$g2end$;
""").replace('@MIG1@', mig1).replace('@MIG2@', mig2)
    return head + b1.HELPERS + b2.HELPERS2 + fixtures + run1 + run2 + end


def files(mig_dir=MIGDIR):
    out = {f'apply-{v}.sql': apply_bytes(v, mig_dir) for v in MIGRATIONS}
    out[G2_FILE] = g2_text().encode('utf-8')
    return out


# the tables the G2 call's own statements write (build_pr2.footprint_of; the product functions it calls write others)
G2_FOOTPRINT = {
    'UPDATE': ['public.cloud_release_switches', 'public.mcp_settings', 'public.mcp_write_settings'],
    'DELETE FROM': ['public.mcp_rate_counters'],
    'INSERT INTO': ['auth.users', 'public.checklist_template_items', 'public.checklist_templates', 'public.mcp_connections',
                    'public.mcp_tokens', 'public.organization_members', 'public.organization_plans', 'public.organizations',
                    'public.users'],
}


# the rolled-back call already sent on the hosted test project (2026-12-17 05:22 UTC, under the standing class of 247 row
# b0c521c6): the G2 call's own-statement tables and the public functions it names must be a subset of this file's
CAP_ANON_FILE = 'harness-4284w-time-cap-anon.sql'


def footprint_subset(text, ref_text=None):
    """own-statement tables (build_pr2.footprint_of UPDATE / DELETE FROM / INSERT INTO) and public function names
    (`public.<name>(`, minus INSERT INTO targets, which match the same pattern) of text against the cap-anon file.
    A name in the text is not proof the function ran; it bounds what the call can reach."""
    import build_pr2 as b2
    if ref_text is None:
        ref_text = open(os.path.join(HERE, CAP_ANON_FILE), encoding='utf-8', newline='').read()

    def sets(t):
        fp = b2.footprint_of(t)
        tabs = {x for k in ('UPDATE', 'DELETE FROM', 'INSERT INTO') for x in fp[k]}
        fns = {'public.' + n for n in re.findall(r'\bpublic\.([A-Za-z_][A-Za-z_0-9]*)\s*\(', t)} - set(fp['INSERT INTO'])
        return tabs, fns
    tg, fg = sets(text)
    tr, fr = sets(ref_text)
    return {'g2_tables': len(tg), 'ref_tables': len(tr), 'tables_outside': sorted(tg - tr),
            'g2_fns': len(fg), 'ref_fns': len(fr), 'fns_outside': sorted(fg - fr)}


def g2_problems(text):
    import build_pr2 as b2
    fp = {k: v for k, v in b2.footprint_of(text).items() if v}
    sub = footprint_subset(text)
    out = [f'{G2_FILE}: footprint {fp} is not G2_FOOTPRINT (update SITTING-COMMITTED.md step 5 and 7 with it)'] if fp != G2_FOOTPRINT else []
    if sub['tables_outside'] or sub['fns_outside']:
        out.append(f"{G2_FILE}: not a subset of {CAP_ANON_FILE}: tables {sub['tables_outside']}, functions {sub['fns_outside']} "
                   f"(update SITTING-COMMITTED.md step 5)")
    return out + ([f'{G2_FILE}: {p}' for p in b2.presend(text)] + [f'{G2_FILE}: {p}' for p in b2.keyed(text)]
            + [f'{G2_FILE}: {p}' for p in b2.final_raise_plain(text)])


def check(mig_dir=MIGDIR, apply_dir=HERE):
    bad = []
    for v in MIGRATIONS:
        mig = read_bytes(os.path.join(mig_dir, MIGRATIONS[v]))
        p = os.path.join(apply_dir, f'apply-{v}.sql')
        if not os.path.exists(p):
            bad.append(f'apply-{v}.sql: missing')
            continue
        a = read_bytes(p)
        bad += apply_problems(v, mig, a)
        if a != marker_line(v) + mig + ledger_insert(v, ledger_name(v)):
            bad.append(f'apply-{v}.sql: differs from what write makes')
    g2p = os.path.join(HERE, G2_FILE)
    want = g2_text()
    if not os.path.exists(g2p) or open(g2p, encoding='utf-8', newline='').read() != want:
        bad.append(f'{G2_FILE}: differs from what write makes')
    if os.path.exists(g2p):
        bad += g2_problems(open(g2p, encoding='utf-8', newline='').read())
    return bad


# ---------------------------------------------------------------------------------------------- judge
def answer_json(answer):
    """the JSON after 'G2-ANSWER ' (the kt-sql error body's message, or the raw text); None when absent"""
    texts = [answer]
    for line in answer.splitlines():
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if isinstance(o, dict) and isinstance(o.get('message'), str):
            texts.insert(0, o['message'])
    for t in texts:
        i = t.find('G2-ANSWER ')
        if i >= 0:
            try:
                return json.JSONDecoder().raw_decode(t, i + len('G2-ANSWER '))[0]
            except ValueError:
                return None
    return None


RUN1_FAIL_MS = 3000      # run 1 at or above this: FAIL (the anon first call would hit anon's 3 s statement_timeout)
RUN1_CAP_MS = 1500       # run 1 above this (and under 3000): CAP RE-OPENS (decision 110, PLAN-S1 section 6: cold time <= 1.5 s)
RUN2_FAIL_MS = 3000      # run 2 (anon, at the cap) at or above this: FAIL
FRESH_MAX_MS = 5000      # backend age at transaction start above this: the backend predates the call (SESSION NOT FRESH)
VERDICT_EXIT = {'PASS': 0, 'FAIL': 1, 'CAP RE-OPENS': 3, 'SESSION NOT FRESH': 4}


def judge(answer):
    """(verdict, problems, notes). In order of precedence:
    FAIL               refused, no answer, wrong kind / md5s / cap; run 1 or run 2 not an added attach of 200 written items;
                       run 1 wall_ms >= 3000; run 2 wall_ms >= 3000.
    CAP RE-OPENS       1500 < run 1 wall_ms < 3000 (decision 110 e05aefef; PLAN-S1 section 6: the cap needs cold time <= 1.5 s).
    SESSION NOT FRESH  the backend's age when the transaction started (stamps run1_session_age_ms - run1_tx_start_to_step_ms)
                       is above 5000 ms or not in the answer: run 1 was not the first touch of a new backend.
    PASS               otherwise."""
    if 'G2-REFUSED' in answer:
        return 'FAIL', [f"refused: {answer[answer.find('G2-REFUSED'):][:300]}"], []
    a = answer_json(answer)
    if not isinstance(a, dict):
        return 'FAIL', [f'no G2-ANSWER in the answer: {answer[:200]!r}'], []
    bad, notes, cap_reopens = [], [], []
    if a.get('kind') != 'g2_cold':
        bad.append(f"kind {a.get('kind')!r} is not g2_cold")
    if 'answer_build_failed' in a:
        bad.append(f"the answer was not built: {a['answer_build_failed']}")
    m1 = md5(read_bytes(os.path.join(MIGDIR, MIGRATIONS['20261217100000'])))
    m2 = md5(read_bytes(os.path.join(MIGDIR, MIGRATIONS['20261217110000'])))
    if a.get('migration_md5') != m1 or a.get('write_side_md5') != m2:
        bad.append(f"migration md5s {a.get('migration_md5')} / {a.get('write_side_md5')} are not {m1} / {m2}")
    if a.get('cap') != 200:
        bad.append(f"cap {a.get('cap')!r} is not 200")
    for k, must_pass in (('run1', False), ('run2', True)):
        r = a.get(k)
        if not isinstance(r, dict):
            bad.append(f'{k}: missing')
            continue
        wrote = isinstance(r.get('items_after'), int) and isinstance(r.get('items_before'), int) and r['items_after'] - r['items_before'] == 200
        okk = r.get('ok') == 'true' and r.get('status') == 'added' and r.get('items_total') == 200 and wrote
        ms = r.get('wall_ms')
        if not okk:
            bad.append(f"{k}: not an added attach of 200 written items (ok {r.get('ok')!r}, status {r.get('status')!r}, error {r.get('error')!r}, "
                       f"items_total {r.get('items_total')!r}, items {r.get('items_before')!r} -> {r.get('items_after')!r})")
        if not isinstance(ms, (int, float)) or isinstance(ms, bool):
            bad.append(f'{k}: wall_ms {ms!r} is not a number')
            continue
        if must_pass and ms >= RUN2_FAIL_MS:
            bad.append(f'{k}: wall_ms {ms} is not under {RUN2_FAIL_MS} (anon statement_timeout)')
        if not must_pass and ms >= RUN1_FAIL_MS:
            bad.append(f'{k}: wall_ms {ms} is not under {RUN1_FAIL_MS}: the cold first attach would hit the anon 3 s limit')
        elif not must_pass and ms > RUN1_CAP_MS:
            cap_reopens.append(f'{k}: wall_ms {ms} is over {RUN1_CAP_MS} (PLAN-S1 section 6 cap rule; decision 110)')
        notes.append(f"{k} ({r.get('path')}): {ms} ms; {'within' if ms <= RUN1_CAP_MS else 'OVER'} 1.5 s (PLAN-S1 section 6 cap rule), "
                     f"{'under' if ms < 3000 else 'NOT under'} 3 s")
    st = a.get('stamps') or {}
    age, step = st.get('run1_session_age_ms'), st.get('run1_tx_start_to_step_ms')
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    pre = age - step if num(age) and num(step) else None
    notes.append(f"session_started {a.get('session_started')}, run1 session age {age} ms, run1 tx start to step {step} ms, "
                 f"backend age at transaction start {pre} ms (fresh at or under {FRESH_MAX_MS})")
    if bad:
        return 'FAIL', bad, notes
    if cap_reopens:
        return 'CAP RE-OPENS', cap_reopens, notes
    if pre is None or pre > FRESH_MAX_MS or pre < 0:
        return 'SESSION NOT FRESH', [f'backend age at transaction start {pre!r} ms is not in 0..{FRESH_MAX_MS}: '
                                     f'run 1 is not shown to be the first touch of a new backend'], notes
    return 'PASS', [], notes


# ---------------------------------------------------------------------------------------------- selftest
# transcribed from the hosted-test answer of harness-4284w-time-cap-anon.sql (2026-12-17 05:22 UTC, kt-sql error body):
# the run object's keys and value types are that answer's; items_before / items_after and path are this file's additions
REAL_RUN = {"ok": "true", "log": {"rows": 201, "tool": "attach_template", "outcome": "ok"}, "bytes": 19766, "error": None,
            "status": "added", "wall_ms": 832, "items_total": 200}


# the same answer's stamps: session_age_ms 5453, tx_start_to_step_ms 4743 (backend age at transaction start 710 ms). The four
# other 2026-12-17 timing answers read 548, 555, 629 and 598 ms: every kt-sql send got a backend started for it.
REAL_STAMPS = {'run1_session_age_ms': 5453, 'run1_tx_start_to_step_ms': 4743}


def planted_answer(run2_ms=832, run2_status='added', run2_written=200, cap=200, kind='g2_cold',
                   run1_ms=275, run1_status='added', run1_written=200, stamps=REAL_STAMPS):
    m1 = md5(read_bytes(os.path.join(MIGDIR, MIGRATIONS['20261217100000'])))
    m2 = md5(read_bytes(os.path.join(MIGDIR, MIGRATIONS['20261217110000'])))
    r1 = dict(REAL_RUN, wall_ms=run1_ms, status=run1_status, items_before=0, items_after=run1_written, path='postgres')
    r2 = dict(REAL_RUN, wall_ms=run2_ms, status=run2_status, items_before=200, items_after=200 + run2_written, path='anon')
    a = {'kind': kind, 'migration_md5': m1, 'write_side_md5': m2, 'cap': cap, 'run1': r1, 'run2': r2,
         'stamps': dict(stamps), 'session_started': '2026-12-17T05:22:09.355969+00:00'}
    msg = 'Failed to run sql query: ERROR:  P0001: G2-ANSWER ' + json.dumps(a) + '\nCONTEXT:  PL/pgSQL function inline_code_block line 12 at RAISE\n'
    return json.dumps({'message': msg}) + '\nkt-sql: HTTP 400\n'


def selftest(green_ok=False):
    wrong = 0
    mig = read_bytes(os.path.join(MIGDIR, MIGRATIONS['20261217120000']))
    mk = marker_line('20261217120000')
    good = mk + mig + ledger_insert('20261217120000', ledger_name('20261217120000'))
    i = mig.index(b'SET LOCAL lock_timeout')
    cases = [
        ('the committed apply 20261217120000', good, False),
        ('one migration byte changed', mk + mig[:i] + b'X' + mig[i + 1:] + ledger_insert('20261217120000', ledger_name('20261217120000')), True),
        ('the ledger version wrong', mk + mig + ledger_insert('20261217110000', ledger_name('20261217120000')), True),
        ('the ledger name wrong', mk + mig + ledger_insert('20261217120000', 'backlog_4284_templates_read_side'), True),
        ('no ledger INSERT', mk + mig, True),
        ('no line-1 marker', good[len(mk):], True),
        ('two ledger INSERTs', good + ledger_insert('20261217120000', ledger_name('20261217120000'))[1:], True),
    ]
    for name, a, want in cases:
        got = apply_problems('20261217120000', mig, a)
        ok = bool(got) == want
        wrong += not ok
        print(f"{'ok ' if ok else 'BAD'} apply: {name}: {got or 'clean'}")
    t = g2_text()
    last = t.rindex('DO $g2end$')
    g2cases = [('the G2 file', t, False),
               ('a COMMIT in the G2 file', t.replace('CREATE TEMP TABLE t_stamp', 'COMMIT;\nCREATE TEMP TABLE t_stamp', 1), True),
               ('the G2 file without its final RAISE', t[:last], True),
               ('a statement after the final RAISE', t + 'SELECT 1;\n', True),
               ('an unkeyed UPDATE', t.replace("SET one_computer = false WHERE id;", "SET one_computer = false;", 1), True),
               ('a table outside the footprint', t.replace("SET one_computer = false WHERE id;", "SET one_computer = false WHERE id;\n"
                                                            "  UPDATE public.cloud_deals SET removed_at = NULL WHERE id = pg_temp.f('dD');", 1), True),
               ('a public function outside the cap-anon file', t.replace("SET one_computer = false WHERE id;", "SET one_computer = false WHERE id;\n"
                                                                          "  PERFORM public.cloud_blob_erase_scrub();", 1), True)]
    for name, text, want in g2cases:
        got = g2_problems(text)
        ok = bool(got) == want
        wrong += not ok
        print(f"{'ok ' if ok else 'BAD'} g2 static: {name}: {got or 'clean'}")
    P, F, C, S = 'PASS', 'FAIL', 'CAP RE-OPENS', 'SESSION NOT FRESH'
    jcases = [('a fast added answer (832 ms)', planted_answer(), P),
              ('2999 ms', planted_answer(run2_ms=2999), P),
              ('3000 ms', planted_answer(run2_ms=3000), F),
              ('a fabricated slow answer (3100 ms)', planted_answer(run2_ms=3100), F),
              ('status exists', planted_answer(run2_status='exists'), F),
              ('status timeout', planted_answer(run2_status='timeout'), F),
              ('status busy', planted_answer(run2_status='busy'), F),
              ('added but nothing written', planted_answer(run2_written=0), F),
              ('cap not 200', planted_answer(cap=150), F),
              ('a refusal', 'ERROR: P0001: G2-REFUSED ledger row 20261217100000 missing', F),
              ('a statement timeout', '{"message":"Failed to run sql query: ERROR:  57014: canceling statement due to statement timeout"}', F),
              ('a fixture failure', '{"message":"Failed to run sql query: ERROR:  P0001: FIXTURE register client failed: x"}', F),
              # run 1 (the cold first attach as postgres): <= 1500 pass, 1500 < ms < 3000 cap re-opens, >= 3000 fail
              ('run 1 900 ms', planted_answer(run1_ms=900), P),
              ('run 1 1500 ms', planted_answer(run1_ms=1500), P),
              ('run 1 1501 ms', planted_answer(run1_ms=1501), C),
              ('run 1 1600 ms', planted_answer(run1_ms=1600), C),
              ('run 1 2900 ms', planted_answer(run1_ms=2900), C),
              ('run 1 2999 ms', planted_answer(run1_ms=2999), C),
              ('run 1 3000 ms', planted_answer(run1_ms=3000), F),
              ('run 1 9000 ms', planted_answer(run1_ms=9000), F),
              ('run 1 2000 ms and run 2 3100 ms (FAIL outranks)', planted_answer(run1_ms=2000, run2_ms=3100), F),
              ('run 1 1600 ms on a stale backend (CAP RE-OPENS outranks)',
               planted_answer(run1_ms=1600, stamps={'run1_session_age_ms': 905000, 'run1_tx_start_to_step_ms': 4743}), C),
              ('run 1 status timeout', planted_answer(run1_status='timeout'), F),
              ('run 1 status busy', planted_answer(run1_status='busy'), F),
              ('run 1 status exists', planted_answer(run1_status='exists'), F),
              ('run 1 added but nothing written', planted_answer(run1_written=0), F),
              # session freshness: backend age at transaction start = run1_session_age_ms - run1_tx_start_to_step_ms
              ('backend 5000 ms old at transaction start', planted_answer(stamps={'run1_session_age_ms': 9743, 'run1_tx_start_to_step_ms': 4743}), P),
              ('backend 5001 ms old at transaction start', planted_answer(stamps={'run1_session_age_ms': 9744, 'run1_tx_start_to_step_ms': 4743}), S),
              ('backend 15 min old (a reused pooled backend)', planted_answer(stamps={'run1_session_age_ms': 904743, 'run1_tx_start_to_step_ms': 4743}), S),
              ('no session stamps', planted_answer(stamps={}), S)]
    if green_ok:
        jcases[3] = jcases[3][:2] + (P,)
    for name, text, want in jcases:
        got, why, _ = judge(text)
        ok = got == want
        wrong += not ok
        print(f"{'ok ' if ok else 'BAD'} judge: {name}: {got} (want {want}) {why or ''}")
    print('selftest: ' + ('OK' if not wrong else f'{wrong} WRONG'))
    return 1 if wrong else 0


def arg(name):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else None


if __name__ == '__main__':
    mode = sys.argv[1:2]
    if mode == ['write']:
        for n, b in files().items():
            with open(os.path.join(HERE, n), 'wb') as fh:
                fh.write(b)
            print('written', n, len(b), md5(b))
    elif mode == ['check']:
        bad = check(arg('--mig-dir') or MIGDIR, arg('--apply-dir') or HERE)
        print('check: ' + ('OK' if not bad else 'PROBLEMS:\n  ' + '\n  '.join(bad)))
        sys.exit(1 if bad else 0)
    elif mode == ['judge'] and len(sys.argv) >= 3:
        text = open(sys.argv[2], encoding='utf-8').read()
        verdict, bad, notes = judge(text)
        for n in notes:
            print('note:', n)
        print('judge: ' + verdict + ('' if not bad else ':\n  ' + '\n  '.join(bad)))
        sys.exit(VERDICT_EXIT[verdict])
    elif mode == ['footprint']:
        n = footprint_subset(open(os.path.join(HERE, G2_FILE), encoding='utf-8', newline='').read())
        print(f"{G2_FILE} against {CAP_ANON_FILE}: own-statement tables {n['g2_tables']} of {n['ref_tables']}, outside {n['tables_outside']}; "
              f"public functions named {n['g2_fns']} of {n['ref_fns']}, outside {n['fns_outside']}")
        sys.exit(1 if n['tables_outside'] or n['fns_outside'] else 0)
    elif mode == ['selftest']:
        sys.exit(selftest('--control-green-ok' in sys.argv))
    else:
        print(__doc__)
        sys.exit(2)
