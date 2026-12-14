"""BACKLOG-4272 (K1), migration 20261203100000: the race R8e as a committing two-session pair, its committed setup, its
teardown and the database fingerprint (m1-sr-review.md "## K1 at 662c5646c - phase A done; K-H; the race design",
section 1 R8e). Data and texts only; gen.py reads it by file location and the kit (K-I) writes the pair files from
RACE_PAIRS.

R8e: session 1 (races/races-e-a.sql, COMMITS) upserts owner RA's message M to deal E through cloud_upsert_messages (M
reused by its key, E's link added, M locked by M1:403 and :432), then holds M until session 2 is seen blocked on it and
commits. Session 2 (races/races-e-b.sql, rolled back) tombstones D's link of M through cloud_tombstone; plain M1 locks M
(:530-534) before its link update, so it waits there; after session 1 commits, the orphan helper's live-link test (:321-328,
a later statement) sees E's committed link and M is not scrubbed. The twin (races-e-m) installs, in session 2 only, the
double mutant (TOMB:lockmessages and ORPHAN:keyorder's FOR UPDATE dropped): session 2 then decides "orphan" before session
1 commits and blocks at the scrub UPDATE (:335-337); the UPDATE re-checks only id = ANY (v_soft) and scrubs M while E's link
is live. Each pair consumes its own copy of the rows: copy p (plain) and copy t (twin), made by the setup."""
import hashlib

md5 = lambda t: hashlib.md5(t.encode('utf-8')).hexdigest()
TAG = 'fxrace4271'
OWNER_LIKE = f"{TAG}-%-ra@example.test"
COPIES = {'p': 'races-e', 't': 'races-e-m'}
WHO = '{"from":"Race Agent <race-agent@example.test>","to":["race-buyer@example.test"]}'


def owner():
    return f"(SELECT u.id FROM auth.users u WHERE u.email LIKE '{OWNER_LIKE}')"


def deal(c, k):
    return f"(SELECT d.id FROM public.cloud_deals d WHERE d.owner_user_id = {owner()} AND d.local_transaction_id = '{TAG}-{c}-{k}')"


def install(c):
    return f"(SELECT d.source_install_id FROM public.cloud_deals d WHERE d.owner_user_id = {owner()} AND d.local_transaction_id = '{TAG}-{c}-e')"


def message(c):
    return (f"(SELECT m.id FROM public.cloud_messages m WHERE m.owner_user_id = {owner()} AND m.channel_kind = 'email'"
            f" AND m.local_message_id = '{TAG}-{c}-m')")


def subject(c):
    return f'Race offer {c}'


def body(c):
    return f'Race body {c}'


def row(c):
    """M's row, the same in the setup (to D) and in session 1 (to E): same key and content, so session 1 reuses M and
    changes none of its content (M1:457-461 updates the message only when its content differs or it is new or removed)"""
    return ("jsonb_build_array(jsonb_build_object("
            f"'local_id', '{TAG}-{c}-m', 'local_link_id', 'cm-{TAG}-{c}-m', 'content_hash', encode(sha256(convert_to('{TAG}-{c}-m-content', 'UTF8')), 'hex'), "
            f"'channel_kind', 'email', 'channel', 'email', 'direction', 'inbound', 'subject', '{subject(c)}', 'body_text', '{body(c)}', "
            f"'participants', '{WHO}'::jsonb, 'thread_key', '{TAG}-thr-{c}', 'sent_at', '2026-01-08T10:00:00.000Z', 'received_at', NULL, "
            "'link_source', 'auto', 'link_confidence', 1, 'match_reason', NULL, 'linked_at', NULL, 'link_origin', 'link', "
            "'hidden_from_export', false, 'source_updated_at', NULL))")


def link(c, k):
    return f"(SELECT l.id FROM public.cloud_message_links l WHERE l.cloud_message_id = {message(c)} AND l.cloud_deal_id = {deal(c, k)})"


def pre_state(c):
    """copy c as the setup leaves it: one tagged owner; D and E live; M live with its content; one live link (D's); no
    link of E; no file row"""
    o, m = owner(), message(c)
    return (f"(SELECT count(*) FROM auth.users u WHERE u.email LIKE '{OWNER_LIKE}') = 1"
            f" AND (SELECT count(*) FROM public.cloud_deals d WHERE d.owner_user_id = {o} AND d.local_transaction_id IN ('{TAG}-{c}-d', '{TAG}-{c}-e')"
            " AND d.removed_at IS NULL) = 2"
            f" AND (SELECT count(*) FROM public.cloud_messages m WHERE m.id = {m} AND m.removed_at IS NULL AND m.subject = '{subject(c)}'"
            f" AND m.body_text = '{body(c)}') = 1"
            f" AND (SELECT count(*) FROM public.cloud_message_links l WHERE l.cloud_message_id = {m} AND l.removed_at IS NULL) = 1"
            f" AND (SELECT count(*) FROM public.cloud_message_links l WHERE l.cloud_message_id = {m} AND l.cloud_deal_id = {deal(c, 'd')}"
            " AND l.removed_at IS NULL) = 1"
            f" AND (SELECT count(*) FROM public.cloud_message_links l WHERE l.cloud_message_id = {m} AND l.cloud_deal_id = {deal(c, 'e')}) = 0"
            f" AND (SELECT count(*) FROM public.cloud_message_files f WHERE f.cloud_message_id = {m}) = 0")


def fingerprint(c):
    """md5 of copy c's rows as text (deals, message, its links) and the owner's settings row; the same expression in the
    setup (after its writes) and in the precondition (before the pair), so equal means untouched since the setup"""
    o, m = owner(), message(c)
    return ("md5(concat_ws('|', "
            f"(SELECT string_agg(d::text, '|' ORDER BY d.id) FROM public.cloud_deals d WHERE d.owner_user_id = {o} AND d.local_transaction_id LIKE '{TAG}-{c}-%'), "
            f"(SELECT m::text FROM public.cloud_messages m WHERE m.id = {m}), "
            f"(SELECT string_agg(l::text, '|' ORDER BY l.id) FROM public.cloud_message_links l WHERE l.cloud_message_id = {m}), "
            f"(SELECT s::text FROM public.cloud_autosave_settings s WHERE s.user_id = {o})))")


SWITCH_ROW = "(SELECT w::text FROM public.cloud_release_switches w WHERE w.id)"
SWITCH_REFUSE = ("(SELECT w.one_computer OR w.messages_upload FROM public.cloud_release_switches w WHERE w.id) IS DISTINCT FROM false")


def session1_body(c, stage):
    """session 1's work: messages_upload on inside its own transaction only (the committed row text read first and
    restored before the commit, so no committed switch value changes); E's link to M through the real producer as RA.
    Every id is read as the stage role before the role switch (the authenticated role cannot read auth.users)"""
    o = owner()
    return (f"  -- the switch row as committed (one_computer and messages_upload off, as read on the dry-run database), kept to restore it\n"
            f"  IF {SWITCH_REFUSE} THEN\n"
            f"    RAISE EXCEPTION 'RACE_REFUSED {stage}: the committed switches are not one_computer = false, messages_upload = false';\n"
            "  END IF;\n"
            f"  PERFORM set_config('fx.sw0', {SWITCH_ROW}, true);\n"
            "  UPDATE public.cloud_release_switches SET messages_upload = true WHERE id;\n"
            f"  -- the real producer as RA from E's computer: M's row to E (M reused by its key and locked; E's link added)\n"
            f"  PERFORM set_config('fx.ra', {o}::text, true);\n"
            f"  PERFORM set_config('fx.ia', {install(c)}::text, true);\n"
            f"  PERFORM set_config('fx.de', {deal(c, 'e')}::text, true);\n"
            "  PERFORM set_config('request.jwt.claims', json_build_object('sub', current_setting('fx.ra'), 'role', 'authenticated')::text, true);\n"
            "  PERFORM set_config('request.jwt.claim.sub', current_setting('fx.ra'), true);\n"
            "  PERFORM set_config('request.jwt.claim.role', 'authenticated', true);\n"
            "  EXECUTE 'SET LOCAL ROLE authenticated';\n"
            f"  PERFORM set_config('fx.s1', public.cloud_upsert_messages(current_setting('fx.ra')::uuid, current_setting('fx.ia')::uuid, current_setting('fx.de')::uuid, {row(c)})::text, true);\n"
            "  EXECUTE 'RESET ROLE';\n"
            "  PERFORM set_config('request.jwt.claims', '', true);\n"
            "  PERFORM set_config('request.jwt.claim.sub', '', true);\n"
            "  PERFORM set_config('request.jwt.claim.role', '', true);\n"
            "  UPDATE public.cloud_release_switches SET messages_upload = false WHERE id;\n"
            f"  IF {SWITCH_ROW} IS DISTINCT FROM current_setting('fx.sw0') THEN\n"
            f"    RAISE EXCEPTION 'RACE_REFUSED {stage}: the switch row is not restored to its committed text';\n"
            "  END IF;\n"
            f"  IF (current_setting('fx.s1')::jsonb ->> 'ok') IS DISTINCT FROM 'true'"
            f" OR (current_setting('fx.s1')::jsonb -> 'results' -> 0 ->> 'status') IS DISTINCT FROM 'applied'\n"
            f"     OR (current_setting('fx.s1')::jsonb -> 'results' -> 0 ->> 'cloud_id')::uuid IS DISTINCT FROM {link(c, 'e')}\n"
            f"     OR (SELECT count(*) FROM public.cloud_messages m WHERE m.owner_user_id = {o} AND m.local_message_id = '{TAG}-{c}-m') <> 1 THEN\n"
            f"    RAISE EXCEPTION 'RACE_REFUSED {stage}: the upsert of E''s link did not reuse M: %', left(current_setting('fx.s1'), 300);\n"
            "  END IF;\n")


# session 2's fixture: lookups only (no write: session 1 holds the switch row it updated until its commit, and session 2
# must block on M and nothing else). fx_owners stays empty: session 1 commits a link of RA while session 2 runs, so a
# fingerprint of RA's rows would differ before and after the units for a reason outside this call.
def s2_fixture(c):
    return (f"    PERFORM pg_temp.put('RA', {owner()});\n"
            f"    PERFORM pg_temp.put('IA', {install(c)});\n"
            f"    PERFORM pg_temp.put('dD', {deal(c, 'd')});\n"
            f"    PERFORM pg_temp.put('dE', {deal(c, 'e')});\n"
            f"    PERFORM pg_temp.put('M', {message(c)});\n"
            f"    PERFORM pg_temp.put('kD', {link(c, 'd')});\n"
            f"    PERFORM pg_temp.fx_check('copy {c} found', pg_temp.f('RA') IS NOT NULL AND pg_temp.f('IA') IS NOT NULL AND pg_temp.f('dD') IS NOT NULL\n"
            "                             AND pg_temp.f('dE') IS NOT NULL AND pg_temp.f('M') IS NOT NULL AND pg_temp.f('kD') IS NOT NULL);\n"
            f"    PERFORM pg_temp.fx_check('copy {c} in its pre-state', ({pre_state(c)}) IS TRUE);\n")


# the declared outcomes (RACE_PAIRS 'outcome'): plain words and the exact assertion, written before the first send
INTACT = ("(pg_temp.j(current_setting('fx.tomb')) -> 'results' -> 0 ->> 'status') = 'removed'"
          " AND (SELECT l.removed_at IS NOT NULL FROM public.cloud_message_links l WHERE l.id = pg_temp.f('kD'))"
          " AND (SELECT m.removed_at IS NULL AND m.subject = '{s}' AND m.body_text = '{b}' FROM public.cloud_messages m WHERE m.id = pg_temp.f('M'))"
          " AND (SELECT count(*) FROM public.cloud_message_links l WHERE l.cloud_message_id = pg_temp.f('M') AND l.cloud_deal_id = pg_temp.f('dE')"
          " AND l.removed_at IS NULL) = 1")
SCRUBBED = ("(pg_temp.j(current_setting('fx.tomb')) -> 'results' -> 0 ->> 'status') = 'removed'"
            " AND (SELECT m.removed_at IS NOT NULL AND m.subject IS NULL AND m.body_text IS NULL FROM public.cloud_messages m WHERE m.id = pg_temp.f('M'))"
            " AND (SELECT count(*) FROM public.cloud_message_links l WHERE l.cloud_message_id = pg_temp.f('M') AND l.cloud_deal_id = pg_temp.f('dE')"
            " AND l.removed_at IS NULL) = 1")
WORDS_PLAIN = ("after session 1 commits E's link to M, session 2's tombstone of D's link removes D's link and does NOT scrub M: "
               "M stays live with its subject and body, and E's link to M is live (M is not orphaned)")
WORDS_TWIN = ("with TOMB:lockmessages and ORPHAN:keyorder's FOR UPDATE both dropped in session 2 only, the tombstone decides "
              "\"orphan\" before session 1 commits and scrubs M while E's link to M is live: CAUGHT")
DETAIL = ("'tombstone ' || coalesce(pg_temp.j(current_setting('fx.tomb')) -> 'results' -> 0 ->> 'status', left(current_setting('fx.tomb'), 160), 'none')"
          " || '; M removed ' || coalesce((SELECT (m.removed_at IS NOT NULL)::text FROM public.cloud_messages m WHERE m.id = pg_temp.f('M')), 'gone')"
          " || ' subject ' || coalesce((SELECT m.subject FROM public.cloud_messages m WHERE m.id = pg_temp.f('M')), 'null')"
          " || '; live links of E ' || (SELECT count(*) FROM public.cloud_message_links l WHERE l.cloud_message_id = pg_temp.f('M') AND l.cloud_deal_id = pg_temp.f('dE') AND l.removed_at IS NULL)")
TOMB = "      PERFORM set_config('fx.tomb', pg_temp.tomb('RA', 'IA', 'message', ARRAY[pg_temp.f('kD')])::text, true);\n"

# the twin's double mutant: both edits are exact-string anchors that must match once (apply_edits raises otherwise)
TWIN_EDITS = {
    'cloud_tombstone': [(
        "  IF p_kind = 'message' THEN\n"
        "    PERFORM 1 FROM public.cloud_messages m\n"
        "     WHERE m.owner_user_id = v_uid\n"
        "       AND m.id IN (SELECT l.cloud_message_id FROM public.cloud_message_links l WHERE l.id = ANY (p_cloud_ids) AND l.owner_user_id = v_uid)\n"
        "     ORDER BY m.source_install_id, m.channel_kind, m.local_message_id FOR UPDATE;           /*TOMB:lockmessages*/\n"
        "  END IF;\n",
        "  -- TOMB:lockmessages dropped (R8e twin)\n")],
    '_cloud_message_orphans': [(
        "     ORDER BY m.source_install_id, m.channel_kind, m.local_message_id FOR UPDATE) x;          /*ORPHAN:keyorder*/",
        "     ORDER BY m.source_install_id, m.channel_kind, m.local_message_id) x;          /*ORPHAN:keyorder*/")],
}


def build(MU, MG, mig_text, sql_comment):
    """({unit id: session 2 body}, [installed mutant bodies], {fn: md5 of its mutant body})"""
    plain = (sql_comment('R8e plain: tombstone of D\'s link while session 1 holds M (it commits E\'s link to M)')
             + TOMB
             + f"      res := CASE WHEN {INTACT.format(s=subject('p'), b=body('p'))} THEN 'PASS M intact: ' || {DETAIL}\n"
             f"                  ELSE 'FAIL not as declared: ' || {DETAIL} END;\n")
    bodies, inst, proof, pins = [], '', [], {}
    for fn in ('cloud_tombstone', '_cloud_message_orphans'):
        hdr, b = MU.fn_parts(mig_text, fn)
        if md5(b) != MG.NEW_FN_MD5.get(fn, md5(b)):
            raise ValueError(f'{fn}: the committed body differs from the generated one')
        mb = MU.apply_edits(f'R8e twin {fn}', b, TWIN_EDITS[fn])
        if MU.TAG in mb or '$f$' in mb:
            raise ValueError(f'R8e twin {fn}: a dollar tag in the mutant body')
        bodies.append(mb)
        pins[fn] = md5(mb)
        inst += f"      EXECUTE {MU.TAG}{hdr}{mb}$f$;{MU.TAG};\n"
        proof.append(MU.md5check(MG.SIGS[fn], md5(mb)))
    anchors = ' | '.join(' '.join(o.split())[:70] for fn in TWIN_EDITS for o, _n in TWIN_EDITS[fn])
    twin = (sql_comment(f'mutant anchor: {anchors}; installed in session 2 only, before its key')
            + inst
            + f"      PERFORM set_config('fx.inst', ({' AND '.join(proof)})::text, true);\n"
            + "      /*RACE:go*/\n"
            + TOMB
            + f"      res := CASE WHEN current_setting('fx.inst') <> 'true' THEN 'NOT_INSTALLED'\n"
            f"                  WHEN {SCRUBBED} THEN 'CAUGHT'\n"
            f"                  WHEN {INTACT.format(s=subject('t'), b=body('t'))} THEN 'MISSED: M intact under the twin: ' || {DETAIL}\n"
            f"                  ELSE 'FAIL neither as declared: ' || {DETAIL} END;\n")
    return {'R8e_tombstone_vs_upsert_other_link': plain, 'R8em2_tombstone_and_orphan_locks_dropped': twin}, bodies, pins


def race_pairs():
    """RACE_PAIRS for the model (kit K-I)"""
    return {
        'races-e': {'session1': 'races/races-e-a.sql', 'copy': 'p', 'twin': 'races-e-m', 'pre_state_sql': pre_state('p'),
                    'fingerprint_sql': fingerprint('p'), 'session1_body': session1_body('p', 'races-e'), 'blocked_on': 'cloud_messages',
                    'outcome': ('R8e_tombstone_vs_upsert_other_link', WORDS_PLAIN, INTACT.format(s=subject('p'), b=body('p')), 'PASS')},
        'races-e-m': {'session1': 'races/races-e-m-a.sql', 'copy': 't', 'twin_of': 'races-e', 'pre_state_sql': pre_state('t'),
                      'fingerprint_sql': fingerprint('t'), 'session1_body': session1_body('t', 'races-e-m'), 'blocked_on': 'cloud_messages',
                      'outcome': ('R8em2_tombstone_and_orphan_locks_dropped', WORDS_TWIN, SCRUBBED, 'CAUGHT')},
    }


# ---------------------------------------------------------------- the files the lane's holder sends around the pairs
SETUP_PRODUCERS = ('public.assign_member_addon(uuid,uuid,text,boolean,timestamp with time zone)', 'public.set_my_cloud_autosave(uuid,boolean,integer,uuid)',
                   'public.cloud_upsert_deal(uuid,jsonb)', 'public.cloud_upsert_messages(uuid,uuid,uuid,jsonb)')


def setup_text(KIT, FX):
    """race-setup.sql: COMMITS. One test owner RA (organization, membership, plan, add-on, Keepr Cloud on) and two disjoint
    copies p and t of the race rows (deals D and E, message M on D), through the real producers and the fixture's declared
    direct writes; the committed switch row unchanged (messages_upload on inside the call only, the row text restored and
    compared before the end); the last rows are RACE_SETUP_FP <copy> <md5>, one per copy"""
    pins = ''.join(f"""  IF (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{sig}')) IS DISTINCT FROM '{FX.FIXTURE_PRODUCERS_M1[sig]}' THEN
    RAISE EXCEPTION 'race setup refuses: producer % is not at body %', '{sig}', '{FX.FIXTURE_PRODUCERS_M1[sig]}';
  END IF;
""" for sig in SETUP_PRODUCERS)
    copies = ''
    for c in ('p', 't'):
        for k in ('d', 'e'):
            copies += (f"  PERFORM pg_temp.fx_check('deal {c}-{k} applied', pg_temp.as_user('RA', 'cloud_upsert_deal', '%L::uuid, %L::jsonb', pg_temp.s('RA'),\n"
                       f"    jsonb_build_object('source_install_id', pg_temp.s('IA'), 'local_id', '{TAG}-{c}-{k}', 'content_hash', pg_temp.h('d:{TAG}-{c}-{k}'),\n"
                       f"                       'property_address', 'Race {c} {k} Street', 'status', 'active')::text) -> 'results' -> 0 ->> 'status' = 'applied');\n")
        copies += (f"  PERFORM pg_temp.fx_check('message {c} on D applied', pg_temp.as_user('RA', 'cloud_upsert_messages', '%L::uuid, %L::uuid, %L::uuid, %L::jsonb',\n"
                   f"    pg_temp.s('RA'), pg_temp.s('IA'), {deal(c, 'd')}::text, ({row(c)})::text) -> 'results' -> 0 ->> 'status' = 'applied');\n")
    return (f"-- race-setup.sql (generated by {KIT.rel}/gen.py; do not hand-edit)\n"
            "-- DRY-RUN DATABASE ONLY. COMMITS (sent by the lane's holder, window D2, after FP-db and before the pairs). Its guard\n"
            "-- refuses the hosted test database and any database without the dry-run marker; it must never be run on production.\n"
            f"-- {KIT.readme_parts['header_id']} ({KIT.version}), race R8e: one test owner RA ({TAG}-<run>-ra@example.test) with its\n"
            "-- organization, membership, plan, add-on and Keepr Cloud on, and two disjoint copies of the race rows: copy p for the\n"
            f"-- plain pair races-e and copy t for its twin races-e-m (deals {TAG}-<copy>-d and -e, message {TAG}-<copy>-m on D).\n"
            "-- Real producers (body md5 asserted first) and the fixture's declared direct writes. Refuses when any tagged row\n"
            "-- exists or the committed switches are not both off; turns messages_upload on inside this call only and restores the\n"
            "-- switch row's text before the end. Its last two rows: RACE_SETUP_FP p <md5> and RACE_SETUP_FP t <md5>.\n"
            "-- Undo: race-teardown.sql.\n"
            "SET LOCAL lock_timeout = '3s';\n"
            "SET LOCAL statement_timeout = '3s';\n"
            + KIT.guard(True)
            + "SET LOCAL statement_timeout = '25s';\n"
            + f"""DO $rsetup{KIT.tag}$
BEGIN
  IF EXISTS (SELECT 1 FROM auth.users u WHERE u.email LIKE '{TAG}-%') OR EXISTS (SELECT 1 FROM public.cloud_deals d WHERE d.local_transaction_id LIKE '{TAG}-%')
     OR EXISTS (SELECT 1 FROM public.organizations o WHERE o.slug LIKE '{TAG}-%') THEN   /*RACE:rerun*/
    RAISE EXCEPTION 'race setup refuses: tagged rows already exist (send race-teardown.sql first)';
  END IF;
  IF {SWITCH_REFUSE} THEN
    RAISE EXCEPTION 'race setup refuses: the committed switches are not one_computer = false, messages_upload = false';
  END IF;
  PERFORM set_config('fx.sw0', {SWITCH_ROW}, true);
{KIT.helpers_region()}{pins}  PERFORM pg_temp.put('RUN', gen_random_uuid());
  PERFORM pg_temp.put('RA', gen_random_uuid());
  PERFORM pg_temp.put('O', gen_random_uuid());
  PERFORM pg_temp.put('IA', gen_random_uuid());
  -- set directly (the fixture's DIRECT_TABLES): the user, its organization, membership and plan
  SET LOCAL session_replication_role = replica;
  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
  VALUES (pg_temp.f('RA'), '{TAG}-' || left(pg_temp.s('RUN'), 8) || '-ra@example.test', 'authenticated', 'authenticated',
          '00000000-0000-0000-0000-000000000000', '{{"provider":"email"}}', '{{}}', now(), now());
  INSERT INTO public.users (id, email, oauth_provider, oauth_id, display_name)
  VALUES (pg_temp.f('RA'), '{TAG}-' || left(pg_temp.s('RUN'), 8) || '-ra@example.test', 'email', pg_temp.s('RA'), 'Race 4271') ON CONFLICT (id) DO NOTHING;
  INSERT INTO public.organizations (id, name, slug) VALUES (pg_temp.f('O'), 'Race 4271', '{TAG}-' || left(pg_temp.s('RUN'), 12));
  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status)
  VALUES (gen_random_uuid(), pg_temp.f('O'), pg_temp.f('RA'), 'agent', 'active');
  INSERT INTO public.organization_plans (organization_id, plan_id, feature_overrides)
  VALUES (pg_temp.f('O'), (SELECT id FROM public.plans WHERE tier = 'team' ORDER BY sort_order, name LIMIT 1), '{{"cloud_autosave_assignable":{{"enabled":true}}}}');
  SET LOCAL session_replication_role = origin;
  UPDATE public.cloud_release_switches SET messages_upload = true WHERE id;
  -- the real producers
  PERFORM set_config('fx.org', pg_temp.s('O'), true);
  PERFORM set_config('fx.user', pg_temp.s('RA'), true);
  PERFORM pg_temp.fx_check('addon assigned', pg_temp.j(pg_temp.call_as(NULL,
    'SELECT public.assign_member_addon(current_setting(''fx.org'')::uuid, current_setting(''fx.user'')::uuid, ''cloud_autosave'', true, NULL::timestamptz)',
    'service_role')) ->> 'state' = 'assigned');
  PERFORM pg_temp.fx_check('autosave enabled', pg_temp.as_user('RA', 'set_my_cloud_autosave', '%L::uuid, %L::boolean, %L::integer, %L::uuid',
                           pg_temp.s('RA'), 'true', '1', NULL) ->> 'success' = 'true');
{copies}  UPDATE public.cloud_release_switches SET messages_upload = false WHERE id;
  PERFORM pg_temp.fx_check('the switch row restored to its committed text', {SWITCH_ROW} IS NOT DISTINCT FROM current_setting('fx.sw0'));
  PERFORM pg_temp.fx_check('copy p in its pre-state', ({pre_state('p')}) IS TRUE);
  PERFORM pg_temp.fx_check('copy t in its pre-state', ({pre_state('t')}) IS TRUE);
  PERFORM set_config('fx.fp_p', {fingerprint('p')}, true);
  PERFORM set_config('fx.fp_t', {fingerprint('t')}, true);
END
$rsetup{KIT.tag}$;
SELECT 'RACE_SETUP_FP p ' || current_setting('fx.fp_p');
SELECT 'RACE_SETUP_FP t ' || current_setting('fx.fp_t');
""")


def teardown_text(KIT):
    """race-teardown.sql: COMMITS. Removes the one tagged owner's organization FIRST (its members and plan go by cascade
    while the organization is gone, so org_member_change_log, 20261021060000:94-97, returns on NOT FOUND and writes no
    billing_change_log row), then the account (every owned row goes by its cascades), then its public.users row; then a
    backstop DELETE of any billing_change_log row of the tagged organization (that log has no key to the organization,
    20261021060000:92-93). In the same call it asserts that nothing remains: every uuid column of every table in public and
    auth (the column list read from the catalogue at run time) holding the owner's id or the organization's id, and every
    column named organization_id; anything left raises and the whole call rolls back (nothing removed)"""
    return (f"-- race-teardown.sql (generated by {KIT.rel}/gen.py; do not hand-edit)\n"
            "-- DRY-RUN DATABASE ONLY. COMMITS (sent by the lane's holder, window D2, after both pairs). Its guard refuses the\n"
            "-- hosted test database and any database without the dry-run marker; it must never be run on production.\n"
            f"-- {KIT.readme_parts['header_id']} ({KIT.version}): removes what race-setup.sql made, in this order: the tagged organization\n"
            "-- (its members and plan by cascade, while it is gone, so the member trigger logs nothing), the account (every owned row\n"
            "-- by its cascades), the public.users row, then any activity-log row of the organization (backstop). In the same call it\n"
            "-- asserts that no row remains holding the owner's or the organization's id in any uuid column, or the organization's\n"
            "-- id in any organization_id column, of any table in the public and auth schemas (columns read from the catalogue when\n"
            "-- it runs); a remainder raises and nothing is removed. Refuses unless exactly one tagged owner exists and its\n"
            "-- organizations hold no other member (so a second run refuses: found 0). Last row: RACE_TEARDOWN ...\n"
            "SET LOCAL lock_timeout = '3s';\n"
            "SET LOCAL statement_timeout = '3s';\n"
            + KIT.guard(True)
            + "SET LOCAL statement_timeout = '25s';\n"
            + f"""DO $rteardown{KIT.tag}$
DECLARE v_users uuid[]; v_orgs uuid[]; v_ids uuid[]; n bigint; n_log bigint; left_over text[] := '{{}}'; t record;
BEGIN
  v_users := ARRAY(SELECT u.id FROM auth.users u WHERE u.email LIKE '{TAG}-%' ORDER BY u.id);
  IF cardinality(v_users) <> 1 OR NOT EXISTS (SELECT 1 FROM auth.users u WHERE u.id = v_users[1] AND u.email LIKE '{OWNER_LIKE}') THEN   /*RACE:rerun*/
    RAISE EXCEPTION 'race teardown refuses: expected exactly the one tagged owner, found %', cardinality(v_users);
  END IF;
  v_orgs := ARRAY(SELECT o.id FROM public.organizations o
                   WHERE o.id IN (SELECT m.organization_id FROM public.organization_members m WHERE m.user_id = ANY (v_users)) OR o.slug LIKE '{TAG}-%'
                   ORDER BY o.id);
  IF EXISTS (SELECT 1 FROM public.organization_members m WHERE m.organization_id = ANY (v_orgs) AND m.user_id IS DISTINCT FROM v_users[1])
     OR EXISTS (SELECT 1 FROM public.organizations o WHERE o.id = ANY (v_orgs) AND (o.slug NOT LIKE '{TAG}-%' OR o.personal_owner_user_id IS NOT NULL)) THEN
    RAISE EXCEPTION 'race teardown refuses: an organization of the owner is not the tagged one or has another member';
  END IF;
  v_ids := v_users || v_orgs;
  -- 1. the organization first: organization_members, organization_plans and member_addons go by its cascades while it is
  --    gone, so the member trigger finds no organization and logs nothing (20261021060000:94-97)
  DELETE FROM public.organizations WHERE id = ANY (v_orgs);
  -- 2. the account (every owned row by its cascades), then its public.users row
  DELETE FROM auth.users WHERE id = ANY (v_users);
  DELETE FROM public.users WHERE id = ANY (v_users);
  -- 3. backstop: an activity-log row of the organization (the log has no key to it, 20261021060000:92-93)
  DELETE FROM public.billing_change_log WHERE organization_id = ANY (v_orgs);
  GET DIAGNOSTICS n_log = ROW_COUNT;
  -- nothing remains: every uuid column (and every column named organization_id) of every table in public and auth, read
  -- from the catalogue now
  FOR t IN SELECT s.nspname AS sch, c.relname AS tab, a.attname AS col, a.atttypid = 'uuid'::regtype AS is_uuid
             FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class c ON c.oid = a.attrelid JOIN pg_catalog.pg_namespace s ON s.oid = c.relnamespace
            WHERE s.nspname IN ('public', 'auth') AND c.relkind IN ('r', 'p') AND a.attnum > 0 AND NOT a.attisdropped
              AND (a.atttypid = 'uuid'::regtype OR a.attname = 'organization_id')
            ORDER BY s.nspname COLLATE "C", c.relname COLLATE "C", a.attname COLLATE "C" LOOP
    IF t.is_uuid THEN
      EXECUTE format('SELECT count(*) FROM %I.%I WHERE %I = ANY ($1)', t.sch, t.tab, t.col) INTO n USING v_ids;
    ELSE
      EXECUTE format('SELECT count(*) FROM %I.%I WHERE %I::text = ANY ($1::text[])', t.sch, t.tab, t.col) INTO n USING v_orgs;
    END IF;
    IF n > 0 THEN left_over := left_over || (t.sch || '.' || t.tab || '.' || t.col || ' ' || n); END IF;
  END LOOP;
  SELECT count(*) INTO n FROM auth.users WHERE id = ANY (v_users) OR email LIKE '{TAG}-%';
  IF n > 0 THEN left_over := left_over || ('auth.users ' || n); END IF;
  SELECT count(*) INTO n FROM public.users WHERE id = ANY (v_users);
  IF n > 0 THEN left_over := left_over || ('public.users ' || n); END IF;
  SELECT count(*) INTO n FROM public.cloud_deals WHERE local_transaction_id LIKE '{TAG}-%';
  IF n > 0 THEN left_over := left_over || ('tagged deals ' || n); END IF;
  SELECT count(*) INTO n FROM public.cloud_messages WHERE local_message_id LIKE '{TAG}-%';
  IF n > 0 THEN left_over := left_over || ('tagged messages ' || n); END IF;
  SELECT count(*) INTO n FROM public.organizations WHERE id = ANY (v_orgs) OR slug LIKE '{TAG}-%';
  IF n > 0 THEN left_over := left_over || ('organizations ' || n); END IF;
  SELECT count(*) INTO n FROM public.organization_plans WHERE organization_id = ANY (v_orgs);
  IF n > 0 THEN left_over := left_over || ('organization_plans ' || n); END IF;
  IF cardinality(left_over) > 0 THEN   /*RACE:leftover*/
    RAISE EXCEPTION 'race teardown: rows remain, nothing removed: %', left_over;
  END IF;
  PERFORM set_config('fx.td', 'RACE_TEARDOWN removed owners ' || cardinality(v_users) || ' organizations ' || cardinality(v_orgs)
                     || ' log_backstop ' || n_log || ' remaining 0', true);
END
$rteardown{KIT.tag}$;
SELECT current_setting('fx.td');
""")


# every table (relkind r/p) of these schemas is counted by FP-db and by R0; no table is excluded by name (see fpdb_text)
COUNT_SCHEMAS = ('auth', 'public', 'storage', 'supabase_migrations')


def count_loop(var, indent='  '):
    """PL/pgSQL: {var} (jsonb) := every table of COUNT_SCHEMAS (relkind r/p) -> count(*), the table list read from the
    catalogue when it runs; needs DECLARE t_c record; n_c bigint"""
    sch = ', '.join(f"'{s}'" for s in COUNT_SCHEMAS)
    i = indent
    return (f"{i}{var} := '{{}}'::jsonb;\n"
            f"{i}FOR t_c IN SELECT s.nspname AS sch, c.relname AS tab FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace s ON s.oid = c.relnamespace\n"
            f"{i}             WHERE s.nspname IN ({sch}) AND c.relkind IN ('r', 'p')\n"
            f"{i}             ORDER BY s.nspname COLLATE \"C\", c.relname COLLATE \"C\" LOOP\n"
            f"{i}  EXECUTE format('SELECT count(*) FROM %I.%I', t_c.sch, t_c.tab) INTO n_c;\n"
            f"{i}  {var} := {var} || jsonb_build_object(t_c.sch || '.' || t_c.tab, n_c);\n"
            f"{i}END LOOP;\n")


def count_list(var):
    """SQL text: the counts object as one ordered list 'schema.table=count;...'"""
    return (f"(SELECT coalesce(string_agg(k || '=' || ({var} ->> k), ';' ORDER BY k COLLATE \"C\"), '') FROM jsonb_object_keys({var}) k)")


def count_diff(a, b):
    """SQL text: the tables whose counts differ between two counts objects, 'table a->b' (absent where a side lacks it)"""
    return (f"(SELECT string_agg(k || ' ' || coalesce({a} ->> k, 'absent') || '->' || coalesce({b} ->> k, 'absent'), ', ' ORDER BY k COLLATE \"C\")"
            f" FROM (SELECT jsonb_object_keys({a}) UNION SELECT jsonb_object_keys({b})) x(k) WHERE {a} -> k IS DISTINCT FROM {b} -> k)")




def fpdb_text(KIT):
    """fp-db.sql: reads only; ends in its RAISE. The database fingerprint taken before the race setup and after the race
    teardown (they must be equal, character for character): every table of COUNT_SCHEMAS counted, plus the md5s of the
    switch row, the MCP settings rows, the ledger and the public functions"""
    return (f"-- fp-db.sql (generated by {KIT.rel}/gen.py; do not hand-edit)\n"
            "-- DRY-RUN DATABASE ONLY. Reads only; ends in its RAISE, so nothing persists. Window D2: the database fingerprint before the\n"
            "-- race setup and after the race teardown; the two answers must be equal character for character.\n"
            f"-- count(*) of EVERY table (relkind r and p) in the schemas {', '.join(COUNT_SCHEMAS)}, read from the catalogue\n"
            "-- when it runs, as one ordered list schema.table=count (so a difference names its table: gen.py fpdb <before> <after>);\n"
            "-- md5 of the release switch row, mcp_settings, mcp_write_settings, the migration ledger and every public function (name,\n"
            "-- argument types, md5 of its body). No table is left out. No sequence value or statistic is read, and no value depends on\n"
            "-- the time of the call. The answer: FPDB_RESULT md5 <md5 of all that follows> counts_md5 <md5 of the list> tables <n>\n"
            "-- switches <md5> mcp_settings <md5> mcp_write_settings <md5> ledger <md5> functions <md5> | <the list> | FPDB_END\n"
            "SET LOCAL lock_timeout = '3s';\n"
            "SET LOCAL statement_timeout = '3s';\n"
            + KIT.guard(True)
            + "SET LOCAL statement_timeout = '25s';\n"
            + f"""DO $fpdb{KIT.tag}$
DECLARE c jsonb; t_c record; n_c bigint; lst text; tail text;
BEGIN
{count_loop('c')}  lst := {count_list('c')};
  tail := 'counts_md5 ' || md5(lst) || ' tables ' || (SELECT count(*) FROM jsonb_object_keys(c))
    || ' switches ' || coalesce((SELECT md5(string_agg(w::text, '|' ORDER BY w::text COLLATE "C")) FROM public.cloud_release_switches w), 'none')
    || ' mcp_settings ' || (SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x::text COLLATE "C"), '')) FROM public.mcp_settings x)
    || ' mcp_write_settings ' || (SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x::text COLLATE "C"), '')) FROM public.mcp_write_settings x)
    || ' ledger ' || (SELECT md5(string_agg(m.version || ':' || coalesce(m.name, ''), '|' ORDER BY m.version COLLATE "C")) FROM supabase_migrations.schema_migrations m)
    || ' functions ' || (SELECT md5(string_agg(p.proname || '(' || pg_catalog.pg_get_function_identity_arguments(p.oid) || ') ' || md5(p.prosrc), '|'
                                               ORDER BY p.proname COLLATE "C", pg_catalog.pg_get_function_identity_arguments(p.oid) COLLATE "C"))
                         FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace s ON s.oid = p.pronamespace WHERE s.nspname = 'public')
    || ' | ' || lst || ' | FPDB_END';
  RAISE EXCEPTION 'FPDB_RESULT md5 % %', md5(tail), tail;
END
$fpdb{KIT.tag}$;
""")


# ---------------------------------------------------------------- R0: the rehearsal of the committing texts (rolled back)
R0_MARKER = 'R0_RESULT'
# the copies R0's slots carry, in order (kit slot sources: FIXTURE_COPIES / UCOPY_EDITS / UCOPY_MUTANTS of the folder)
R0_SLOTS = ('m1_apply', 'race_setup', 'race_s1_plain_nowait', 'race_teardown', 'm1_rollback')
# R0m: the teardown slot holds a declared mutant copy instead (UCOPY_MUTANTS); R0m2 also neuters the teardown's own
# remainder check, so that only R0's count comparison can see the row
R0_FILES = {'races/r0-rehearsal.sql': ('r0', 'race_teardown', None),
            'races/r0m-rehearsal-teardown-order.sql': ('r0m', 'race_teardown_m_order', 'teardown'),
            'races/r0m2-rehearsal-teardown-order-unchecked.sql': ('r0m2', 'race_teardown_m_order_unchecked', 'c2_vs_c1')}
S1_DONE = "RACE_S1_REHEARSAL races-e: session 1 work done without its wait (rolled back with R0)"
TD_OK = "RACE_TEARDOWN removed owners 1 organizations 1 log_backstop 0 remaining 0"


def r0_text(KIT, f, mode, teardown_copy):
    """one rolled-back call on the pre-M1 layout: counts C0, the M1 apply copy, C1, the race setup, session 1 of the plain
    pair without its wait, the teardown (a raise in it is caught and reported), C2 (must equal C1), the M1 rollback copy,
    C3 (must equal C0), then its own RAISE R0_RESULT {...}. Nothing in it can commit."""
    slot = lambda name: f"  /*UCOPY:{name}*/ EXECUTE $uc${KIT.ucopy_text(name)}$uc$; /*UCOPY:end*/\n"
    return (f"-- {f.split('/')[-1]} (generated by {KIT.rel}/gen.py; do not hand-edit)\n"
            "-- DRY-RUN DATABASE ONLY. Rolled back: ends in its RAISE, so nothing persists. Sent through the runner on the PRE-M1 layout\n"
            "-- (20261203100000 not applied), before window D2: the first parse and first run of the committing race texts, where nothing\n"
            "-- can commit. Counts C0 of every table (auth, public, storage, supabase_migrations); the M1 apply copy; C1; the race setup\n"
            "-- copy; session 1 of the plain pair without its wait (a declared edit copy); the race teardown copy (a raise in it is caught\n"
            "-- and reported); C2, which must equal C1 table by table; the M1 rollback copy; C3, which must equal C0; then its RAISE.\n"
            f"-- {KIT.readme_parts['header_id']} ({KIT.version}), call {mode}: teardown slot {teardown_copy}. Read with: gen.py r0 <out> {mode}\n"
            "SET LOCAL lock_timeout = '3s';\n"
            "SET LOCAL statement_timeout = '3s';\n"
            + KIT.guard(True)
            + "SET LOCAL statement_timeout = '25s';\n"
            + f"""DO $r0{KIT.tag}$
DECLARE c0 jsonb; c1 jsonb; c2 jsonb; c3 jsonb; t_c record; n_c bigint; v_s1 text; v_td text := 'not reached'; d10 text; d21 text; d30 text;
BEGIN
  IF EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{KIT.version}') THEN
    RAISE EXCEPTION 'R0 refuses: {KIT.version} is applied (R0 runs on the pre-M1 layout)';
  END IF;
{count_loop('c0')}{slot('m1_apply')}{count_loop('c1')}  d10 := {count_diff('c0', 'c1')};
{slot('race_setup')}{slot('race_s1_plain_nowait')}  v_s1 := current_setting('fx.race_seen', true);
  BEGIN
  {slot(teardown_copy)}    v_td := current_setting('fx.td', true);
  EXCEPTION WHEN raise_exception THEN
    v_td := 'RAISED ' || SQLERRM;
  END;
{count_loop('c2')}  d21 := {count_diff('c1', 'c2')};
{slot('m1_rollback')}{count_loop('c3')}  d30 := {count_diff('c0', 'c3')};
  RAISE EXCEPTION '{R0_MARKER} %', jsonb_build_object('mode', '{mode}', 'teardown_copy', '{teardown_copy}', 'tables', (SELECT count(*) FROM jsonb_object_keys(c0)),
    'tables_c1', (SELECT count(*) FROM jsonb_object_keys(c1)), 'c1_vs_c0', coalesce(d10, 'equal'), 'session1', v_s1, 'teardown', v_td, 'c2_vs_c1', coalesce(d21, 'equal'), 'c3_vs_c0', coalesce(d30, 'equal'));
END
$r0{KIT.tag}$;
""")


def r0_copies(teardown_text, s1_text):
    """the declared slot sources, the edit copy and the two mutant copies R0 needs (whole files; md5s pinned by the caller):
    ({FIXTURE_COPIES entries}, {UCOPY_EDITS}, {UCOPY_MUTANTS}) as (name -> (source, edits)); the md5 pins are in gen.py"""
    w0 = s1_text.index("  PERFORM pg_advisory_xact_lock(")
    w1 = s1_text.index("  RAISE NOTICE '%', current_setting('fx.race_seen');\n") + len("  RAISE NOTICE '%', current_setting('fx.race_seen');\n")
    nowait = [(s1_text[w0:w1], f"  PERFORM set_config('fx.race_seen', '{S1_DONE}', true);   /*R0:nowait*/\n")]
    order_old = ("  DELETE FROM public.organizations WHERE id = ANY (v_orgs);\n"
                 "  -- 2. the account (every owned row by its cascades), then its public.users row\n"
                 "  DELETE FROM auth.users WHERE id = ANY (v_users);\n"
                 "  DELETE FROM public.users WHERE id = ANY (v_users);\n")
    order_new = ("  DELETE FROM public.organization_members WHERE user_id = ANY (v_users);   -- R0m: the order of 7be4bc974\n"
                 "  DELETE FROM auth.users WHERE id = ANY (v_users);\n"
                 "  DELETE FROM public.users WHERE id = ANY (v_users);\n"
                 "  DELETE FROM public.organization_plans WHERE organization_id = ANY (v_orgs);\n"
                 "  DELETE FROM public.organizations WHERE id = ANY (v_orgs);\n")
    backstop = ("  DELETE FROM public.billing_change_log WHERE organization_id = ANY (v_orgs);\n", "  PERFORM 1;   -- R0m: the backstop DELETE removed\n")
    unchecked = ("  IF cardinality(left_over) > 0 THEN   /*RACE:leftover*/\n", "  IF false AND cardinality(left_over) > 0 THEN   /*RACE:leftover*/\n")
    return ({'race_s1_plain_nowait': ('race_s1_plain', nowait)},
            {'race_teardown_m_order': ('race_teardown', [(order_old, order_new), backstop]),
             'race_teardown_m_order_unchecked': ('race_teardown_m_order', [unchecked])})
