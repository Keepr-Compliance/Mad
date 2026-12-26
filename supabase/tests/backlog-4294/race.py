"""BACKLOG-4294 phase 1: the committed fixture of the two-session files, two more two-session files, and their judge. Imported by gen.py.

  race-4294-state-read.sql          read-only: is anything of the fixture there, and how many rows the touched tables hold
  race-4294-0-setup-COMMITS.sql     one invented person with Keepr Cloud on, one deal, one person on it
  race-4294-a-people.sql, -b-todo   as reviewed before (harness.py); b is sent three times
  race-4294-2a-people-waited-for.sql   holds the deal, waits until b waits for it, then saves a person
  race-4294-3a-wrong-order.sql      the same with a people function that takes the todo head after the deal: one side must answer 40P01
  race-4294-9-teardown-COMMITS.sql  Keepr Cloud off, then every row of the setup, counted

race-4294-a cannot show a wrong order: its first save would take the head as well, so b would wait for the head and hold nothing.
2a takes only the deal first, as the people functions do, and saves after b holds the head: that is the order that deadlocks.
"""
import json
import re

OUT = 'pii-allow-uuid: invented fixture id'
N = {'person': 1, 'org': 2, 'member': 3, 'plan': 4, 'install': 5}
ID = {k: f'00000000-0000-4294-8101-{n:012d}' for k, n in N.items()}   # pii-allow-uuid: invented fixture ids, zeros
TRIM_ID = '00000000-0000-4275-8103-000000000001'   # pii-allow-uuid: the invented person of the trim kit (backlog-4275-trim)
# every two-session fixture's invented account is race-<kit>@example.test; a setup refuses while any of them is there
MAIL, SLUG, RACE_LIKE = 'race-4294p1@example.test', 'fx4294race', 'race-%@example.test'
MINUTE, HOUR = 'extract(minute FROM clock_timestamp())', "extract(hour FROM clock_timestamp() AT TIME ZONE 'UTC')"
FILES = {'state': 'race-4294-state-read.sql', 'setup': 'race-4294-0-setup-COMMITS.sql', 'a2': 'race-4294-2a-people-waited-for.sql', 'a3': 'race-4294-3a-wrong-order.sql',
         'down': 'race-4294-9-teardown-COMMITS.sql'}
ORDER = [('state', 'A'), ('setup', 'A'), ('race-4294-a-people.sql', 'A'), ('race-4294-b-todo.sql', 'B'), ('a2', 'A'), ('race-4294-b-todo.sql', 'B'), ('a3', 'A'), ('race-4294-b-todo.sql', 'B'),
         ('down', 'A'), ('state', 'A')]

# every table the setup or the turn-off writes, and what the census of the fixed ids must find there
MADE = {'auth.users.id': 1, 'public.organizations.id': 1, 'public.organization_plans.id': 1, 'public.organization_plans.organization_id': 1,
        'public.organization_members.id': 1, 'public.organization_members.organization_id': 1, 'public.organization_members.user_id': 1,
        'public.member_addons.membership_id': 1, 'public.member_addons.organization_id': 1, 'public.member_addons.user_id': 1,
        'public.cloud_autosave_settings.user_id': 1, 'public.cloud_autosave_settings.active_install_id': 1, 'public.cloud_todo_feed_head.owner_user_id': 1,
        'public.cloud_deals.owner_user_id': 1, 'public.cloud_deals.source_install_id': 1, 'public.cloud_deal_parties.owner_user_id': 1}
_GONE = ('public.cloud_deals.', 'public.cloud_deal_parties.', 'public.cloud_todo_feed_head.', 'public.cloud_autosave_settings.active_install_id')
AFTER_OFF = {**{k: v for k, v in MADE.items() if not k.startswith(_GONE)}, 'public.mcp_call_log.user_id': 1}
TOUCHED = sorted({k.rsplit('.', 1)[0] for k in {**MADE, **AFTER_OFF}} | {'public.cloud_deal_history'})
# deleted by the teardown after the turn-off, in this order: (table, condition)
DELETES = [('public.mcp_call_log', "x.user_id = v_z AND x.event = 'cloud_off'"), ('public.cloud_autosave_settings', 'x.user_id = v_z AND NOT x.enabled'),
           ('public.member_addons', 'x.user_id = v_z AND x.membership_id = v_m'), ('public.organization_members', 'x.id = v_m AND x.user_id = v_z AND x.organization_id = v_o'),
           ('public.organization_plans', 'x.id = v_p AND x.organization_id = v_o'), ('public.organizations', "x.id = v_o AND x.slug = v_slug"), ('auth.users', 'x.id = v_z AND x.email = v_mail')]


class Race:
    def __init__(self, M, H):
        self.M, self.H, self.REL, self.V = M, H, M.REL, M.V
        self.lit = M.lit
        js = lambda x: M.lit(json.dumps(x, separators=(',', ':'), sort_keys=True)) + '::jsonb'
        self.js = js
        self.DECL = ("DECLARE\n" + ''.join(f"  {v} uuid := '{ID[k]}';   -- {OUT}\n" for v, k in (('v_z', 'person'), ('v_o', 'org'), ('v_m', 'member'), ('v_p', 'plan'), ('v_i', 'install')))
                     + f"  v_mail text := '{MAIL}'; v_slug text := '{SLUG}'; v_have jsonb := '{{}}'; v_c record; v_row jsonb; v_n bigint; v_a jsonb; v_deal uuid; v_pick uuid[]; v_t timestamptz := clock_timestamp(); v_unread text[] := '{{}}';\n")
        # one scan per table: every uuid column of public, auth.users.id, and in any other schema every column with a foreign key to a table of the fixture
        self.CENSUS = ("  v_have := '{}';\n  FOR v_c IN\n"
                       "    SELECT format('%I.%I', ns.nspname, cl.relname) AS tbl, string_agg(format('%L, count(*) FILTER (WHERE %I = ANY ($1))', att.attname, att.attname), ', ' ORDER BY att.attnum) AS cols\n"
                       "      FROM pg_catalog.pg_class cl JOIN pg_catalog.pg_namespace ns ON ns.oid = cl.relnamespace\n"
                       "      JOIN pg_catalog.pg_attribute att ON att.attrelid = cl.oid AND att.attnum > 0 AND NOT att.attisdropped AND att.atttypid = 'uuid'::regtype\n"
                       "     WHERE cl.relkind IN ('r', 'p') AND NOT cl.relispartition AND (ns.nspname = 'public' OR (ns.nspname, cl.relname, att.attname) = ('auth', 'users', 'id')\n"
                       "         OR EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.contype = 'f' AND k.conrelid = cl.oid AND att.attnum = ANY (k.conkey)\n"
                       "                       AND k.confrelid IN ('auth.users'::regclass, 'public.users'::regclass, 'public.organizations'::regclass, 'public.organization_members'::regclass, 'public.organization_plans'::regclass)))\n"
                       "     GROUP BY ns.nspname, cl.relname\n  LOOP\n"
                       "    IF NOT (has_schema_privilege(split_part(v_c.tbl, '.', 1), 'USAGE') AND has_table_privilege(v_c.tbl, 'SELECT')) THEN v_unread := v_unread || v_c.tbl; CONTINUE; END IF;\n"
                       "    EXECUTE format('SELECT jsonb_build_object(%s) FROM %s', v_c.cols, v_c.tbl) INTO v_row USING ARRAY[v_z, v_o, v_m, v_p, v_i];\n"
                       "    v_have := v_have || (SELECT coalesce(jsonb_object_agg(v_c.tbl || '.' || e.key, e.value) FILTER (WHERE e.value <> '0'::jsonb), '{}') FROM jsonb_each(v_row) e);\n"
                       "  END LOOP;\n")
        self.COUNTS = "jsonb_build_object(" + ', '.join(f"'{t}', (SELECT count(*) FROM {t})" for t in TOUCHED) + ")"
        self.CLAIMS = lambda role: ("  PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', v_z, 'role', '" + role + "')::text, true);\n"
                                    "  PERFORM set_config('request.jwt.claim.sub', v_z::text, true);\n  PERFORM set_config('request.jwt.claim.role', '" + role + "', true);\n")

    # ---------------------------------------------------------------- the texts
    def head(self, key, says):
        f = FILES[key]
        return (f"-- {f} (generated by {self.REL}/gen.py; do not hand-edit)\n"
                "-- NOT PART OF THE STAGED SITTING: a committed fixture on the hosted TEST database; needs its own before-note.\n"
                f"-- Send list, sessions and stop rules: {self.REL}/README.md, \"Two sessions\". One call per file.\n" + ''.join(f"-- {l}\n" for l in says)
                + "SET LOCAL statement_timeout = '25s';\nSET LOCAL lock_timeout = '" + ('12s' if key in ('a2', 'a3') else '3s') + "';\nSET LOCAL idle_in_transaction_session_timeout = '60s';\n" + self.H.GUARD)

    def refuse(self, who, cond, mark, why, args=''):
        why = why.replace("'", "''")
        return f"  IF {cond} THEN   /*RACE:{mark}*/\n    RAISE EXCEPTION 'race {who} REFUSED, nothing kept: {why}'{args};\n  END IF;\n"

    def state(self):
        return (self.head('state', ['Read-only. Answer (HTTP 400): RACE-STATE-ANSWER {"clean", "rows", "counts", "deal_history", "race_accounts", "unread", "census_s"}.',
                                    'Before the setup and after the teardown: clean true, rows {}, deal_history false, race_accounts [], unread [], and the SAME counts both times. census_s above 3: no setup.'])
                + "DO $race$\n" + self.DECL.replace('v_unread text[]', 'v_s numeric; v_race text[] := ' + self.other() + ';\n  v_unread text[]') + "BEGIN\n" + self.CENSUS +
                "  v_s := round(extract(epoch FROM clock_timestamp() - v_t)::numeric, 2);\n"
                "  RAISE EXCEPTION 'RACE-STATE-ANSWER %', jsonb_build_object('clean', v_have = '{}'::jsonb AND cardinality(v_race) = 0\n"
                "    AND NOT EXISTS (SELECT 1 FROM public.organizations g WHERE g.slug = v_slug), 'rows', v_have,\n"
                f"    'counts', {self.COUNTS},\n"
                "    'deal_history', (SELECT w.deal_history FROM public.cloud_release_switches w), 'race_accounts', v_race" + f",\n    'unread', v_unread, 'census_s', v_s,\n    'minute', {MINUTE});\nEND\n$race$;\n")

    def other(self):
        """the accounts of any two-session fixture, this one included, by address (and the trim kit's by its fixed id)"""
        return ("ARRAY(SELECT lower(a.email) FROM (SELECT u.id, u.email FROM auth.users u UNION SELECT u.id, u.email FROM public.users u) a\n"
                f"              WHERE lower(a.email) LIKE '{RACE_LIKE}' OR a.id = '{TRIM_ID}' /* {OUT} */ ORDER BY 1)")

    def setup(self):
        P = self.H.PAY
        call = lambda what, expr, ok: f"  v_a := {expr};\n" + self.refuse('setup', f"({ok}) IS NOT TRUE", 'call', f"{what} answered %", ", v_a")
        body = (self.refuse('setup', f"{MINUTE} > 10", 'minute', 'minute % is not in 0 to 10: wait for the next hour', f", {MINUTE}")
                + self.refuse('setup', f"{HOUR} = 4", 'hour', 'the daily history purge runs at 04:13 UTC: not in this hour')
                + self.refuse('setup', f"NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{self.V}')", 'ledger', f'migration {self.V} is not applied')
                + self.refuse('setup', "(SELECT w.deal_history FROM public.cloud_release_switches w) IS DISTINCT FROM false", 'switch', 'the switch deal_history is not off')
                + self.refuse('setup', f"cardinality({self.other()}) > 0", 'other', "the account of a two-session fixture is there, one sitting at a time: %", ", " + self.other())
                + self.refuse('setup', "EXISTS (SELECT 1 FROM public.cloud_deals d)", 'deals', 'cloud_deals is not empty: the two-session files take the first live deal')
                + "  v_t := clock_timestamp();\n" + self.CENSUS
                + self.refuse('setup', "clock_timestamp() - v_t > interval '3 seconds'", 'slow', 'one count of the fixed ids took more than 3 s; the teardown needs three within 25 s')
                + self.refuse('setup', "v_unread <> '{}'", 'unread', 'tables that cannot be read here: %', ", v_unread")
                + self.refuse('setup', "v_have <> '{}'::jsonb OR EXISTS (SELECT 1 FROM public.organizations g WHERE g.slug = v_slug)", 'exists', 'a fixed id or the slug is already there: %', ", v_have")
                + "  -- the account, the organization, its plan and the membership: no function of the product makes them alone; triggers off, so nothing else is written\n"
                  "  SET LOCAL session_replication_role = replica;\n"
                  "  INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)\n"
                  "  VALUES (v_z, v_mail, 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000', '{\"provider\":\"email\"}', '{}', now(), now());\n"
                  "  INSERT INTO public.organizations (id, name, slug) VALUES (v_o, 'Fixture 4294 race', v_slug);\n"
                  "  INSERT INTO public.organization_plans (id, organization_id, plan_id, feature_overrides)\n"
                  "  VALUES (v_p, v_o, (SELECT l.id FROM public.plans l WHERE l.tier = 'team' ORDER BY l.sort_order, l.name LIMIT 1), '{\"cloud_autosave_assignable\": {\"enabled\": true}}');\n"
                  "  INSERT INTO public.organization_members (id, organization_id, user_id, role, license_status) VALUES (v_m, v_o, v_z, 'agent', 'active');\n"
                  "  SET LOCAL session_replication_role = origin;\n"
                  "  -- everything else through the product's own functions\n"
                + self.CLAIMS('service_role') + call('assign_member_addon', "public.assign_member_addon(v_o, v_z, 'cloud_autosave', true, NULL::timestamptz)", "v_a ->> 'state' = 'assigned'")
                + self.CLAIMS('authenticated')
                + call('turning Keepr Cloud on', "public.set_my_cloud_autosave(v_z, true, public._cloud_autosave_current_notice_version(), NULL::uuid)", "v_a -> 'enabled' = 'true'::jsonb")
                + call('the claim of the computer', "public.cloud_claim_install(v_z, v_i, false)", "v_a -> 'active' = 'true'::jsonb")
                + call('the deal', f"public.cloud_upsert_deal(v_z, {self.js({k: v for k, v in P['deal_first'].items() if k != 'source_install_id'})} || jsonb_build_object('source_install_id', v_i))", "v_a #>> '{results,0,status}' = 'applied'")
                + "  v_deal := (v_a #>> '{results,0,cloud_id}')::uuid;\n"
                + call('the person on it', f"public.cloud_upsert_parties(v_z, v_i, v_deal, {self.js(P['people_first'][:1])})", "v_a #>> '{results,0,status}' = 'applied'")
                + self.CENSUS + self.refuse('setup', f"v_have IS DISTINCT FROM {self.js(MADE)}", 'made', 'the rows made are not the expected ones: %', ", v_have")
                + "  -- what the two-session files will pick\n"
                  "  SELECT ARRAY[d.owner_user_id, d.source_install_id, d.id] INTO v_pick\n"
                + self.H.PICK.split('INTO z, i, dl, pt\n', 1)[1].split('  IF z IS NULL', 1)[0]
                + self.refuse('setup', "v_pick IS DISTINCT FROM ARRAY[v_z, v_i, v_deal]", 'pick', "the two-session files would not pick this deal"))
        return (self.head('setup', [f'COMMITS. Answer (HTTP 200): one row {{"race": "setup done", "counts"}}: each of {len({k.rsplit(".", 1)[0] for k in MADE})} tables one row more than the state read said.',
                                    'Anything else (HTTP 400, "race setup REFUSED, nothing kept"): nothing was written. Lost answer: the state read, never this file again.'])
                + "DO $race$\n" + self.DECL + "BEGIN\n" + body + "END\n$race$;\n" + f"SELECT jsonb_build_object('race', 'setup done', 'counts', {self.COUNTS}) AS answer;\n")

    WRONG_AT = "  IF v_deal IS NULL THEN RETURN jsonb_build_object('ok', false, 'error', 'not_found'); END IF;\n"

    def wrong_function(self):
        add = "  PERFORM public._cloud_todo_take_seq(v_uid, 0);   /*WRONG:the todo head after the deal*/\n"
        s = self.M.edit(self.M.NEW['cloud_upsert_parties'], self.WRONG_AT, self.WRONG_AT + add, 'the wrong order')
        return s[:s.index('\nREVOKE ')]

    def waited(self, key):
        wrong, tag = key == 'a3', key[1] + 'A'
        body = (self.H.PICK.replace('@X@', tag)
                + self.refuse(f'step {tag}', f"z IS DISTINCT FROM '{ID['person']}'::uuid /* {OUT} */", 'fixture', "the deal picked is not the fixture's")
                + self.refuse(f'step {tag}', f"{MINUTE} > 16", 'late', 'minute % is past 16: send the teardown', f", {MINUTE}")
                + "  UPDATE public.cloud_release_switches SET deal_history = true WHERE id;\n"
                + (f"  EXECUTE $wrong${self.wrong_function()}$wrong$;\n" if wrong else '')
                + "  SELECT to_jsonb(p) || jsonb_build_object('local_id', p.local_party_id) INTO j FROM public.cloud_deal_parties p WHERE p.id = pt;\n"
                  "  -- the lock the people functions take first, alone; then the other session takes the todo head and waits for this deal\n"
                  "  PERFORM 1 FROM public.cloud_deals d WHERE d.id = dl FOR NO KEY UPDATE;\n"
                  "  PERFORM pg_sleep(6);\n"
                  "  seen := EXISTS (SELECT 1 FROM pg_catalog.pg_locks l WHERE NOT l.granted AND pg_backend_pid() = ANY (pg_blocking_pids(l.pid)));\n"
                  "  t0 := clock_timestamp();\n  BEGIN\n"
                  "    y := public.cloud_upsert_parties(z, i, dl, jsonb_build_array((j - 'base_version') || jsonb_build_object('notes', 'race waited', 'content_hash', repeat('3', 64))));\n"
                  "    t := 'ok';\n  EXCEPTION WHEN OTHERS THEN t := SQLSTATE;\n  END;\n"
                  f"  RAISE EXCEPTION 'RACE-{tag}-ANSWER %', json_build_object('t', t, 'saved', coalesce(y #>> '{{results,0,status}}', y ->> 'error'), 'someone_waited', seen,\n"
                  "    'save_s', round(extract(epoch FROM clock_timestamp() - t0)::numeric, 1), 'body', (SELECT md5(f.prosrc) FROM pg_catalog.pg_proc f WHERE f.oid = pg_catalog.to_regprocedure('public.cloud_upsert_parties(uuid,uuid,uuid,jsonb)')));\n")
        says = (['Session A; race-4294-b-todo.sql 2 s later in session B. MUTATION, only inside this rolled-back call: the people function takes the todo head AFTER the deal.',
                 'Answer (HTTP 400): RACE-3A-ANSWER with t = "40P01" (deadlock detected) and someone_waited true; B then answers t "ok", "not_found". Which side is',
                 'stopped is PostgreSQL\'s choice: B with t "40P01" and A with t "ok" says the same. No 40P01 on either side: the pair 2a/b proves nothing.'] if wrong else
                ['Session A; race-4294-b-todo.sql 2 s later in session B. Holds the deal alone, as the people functions do first, until B holds the todo head and waits.',
                 'Answer (HTTP 400): RACE-2A-ANSWER {"t": "ok", "saved": "applied", "someone_waited": true}; B: t "ok", "not_found". 40P01 on either side: a wrong lock order.',
                 'someone_waited false: B came too late or not at all; send both again.'])
        return (self.head(key, says) + "DO $race$\nDECLARE z uuid; i uuid; dl uuid; pt uuid; j jsonb; y jsonb; t text; seen boolean; t0 timestamptz;\nBEGIN\n" + body + "END\n$race$;\n")

    def down(self):
        body = (self.CENSUS + self.refuse('teardown', f"v_have IS DISTINCT FROM {self.js(MADE)}", 'found', 'the rows of the fixed ids are not exactly those of the setup: %', ", v_have")
                + "  SELECT d.id INTO v_deal FROM public.cloud_deals d WHERE d.owner_user_id = v_z;\n"
                  "  -- one history row, so that \"turning off erases the history\" has something to erase\n"
                  "  INSERT INTO public.cloud_deal_history (owner_user_id, cloud_deal_id, entity, entity_id, part, rev, outcome, changed_by) VALUES (v_z, v_deal, 'deal', v_deal, 'status', 2, 'changed', 'desktop:race');\n"
                + self.CLAIMS('authenticated')
                + "  v_a := public.set_my_cloud_autosave(v_z, false, NULL::integer, v_i);\n"
                + self.refuse('teardown', "(v_a -> 'enabled' = 'false'::jsonb AND v_a #> '{deleted,deals}' = '1'::jsonb AND v_a #> '{deleted,parties}' = '1'::jsonb) IS NOT TRUE", 'off', 'turning Keepr Cloud off answered %', ", v_a")
                + self.CENSUS + self.refuse('teardown', f"v_have IS DISTINCT FROM {self.js(AFTER_OFF)}", 'left_by_off', 'after turning off, the rows are not the expected ones (deal, person, history gone): %', ", v_have")
                + "  SET LOCAL session_replication_role = replica;\n"
                + ''.join(f"  DELETE FROM {t} x WHERE {c};\n  GET DIAGNOSTICS v_n = ROW_COUNT;\n" + self.refuse('teardown', "v_n <> 1", 'one', f'% rows of {t}, expected 1', ", v_n") for t, c in DELETES)
                + "  SET LOCAL session_replication_role = origin;\n"
                + self.CENSUS + self.refuse('teardown', "v_have <> '{}'::jsonb", 'empty', 'rows are left: %', ", v_have"))
        return (self.head('down', ['COMMITS. ALWAYS sent once the setup was, also after a stop, before minute 18; it has no time check of its own.',
                                   'Answer (HTTP 200): one row {"race": "teardown done", "counts"}: the counts of the first state read. HTTP 400, "race teardown REFUSED, nothing',
                                   'kept": stop and report what it names; delete nothing by hand. Lost answer: the state read, never this file again.'])
                + "DO $race$\n" + self.DECL + "BEGIN\n" + body + "END\n$race$;\n" + f"SELECT jsonb_build_object('race', 'teardown done', 'counts', {self.COUNTS}) AS answer;\n")

    def files(self):
        return {f'{self.REL}/{FILES["state"]}': self.state(), f'{self.REL}/{FILES["setup"]}': self.setup(), f'{self.REL}/{FILES["a2"]}': self.waited('a2'),
                f'{self.REL}/{FILES["a3"]}': self.waited('a3'), f'{self.REL}/{FILES["down"]}': self.down()}

    # ---------------------------------------------------------------- judge
    def plain(self, text):
        """JSON documents that start a line (the sender's bodies, compact or indented) become their message or rows; other lines stay"""
        out, i, text = [], 0, text.replace('\r\n', '\n')
        while i < len(text):
            e = text.find('\n', i)
            e = len(text) if e < 0 else e
            if text[i:i + 1] in ('{', '['):
                try:
                    v, e = json.JSONDecoder().raw_decode(text, i)
                except ValueError:
                    v = None
                if v is not None:
                    while isinstance(v, dict) and set(v) & {'message', 'error', 'result'}:
                        v = v.get('message', v.get('error', v.get('result')))
                    out.append(self.plain(v) if isinstance(v, str) else json.dumps(v))
                    i = e
                    continue
            out.append(text[i:e])
            i = e + 1
        return '\n'.join(out)

    def answers(self, text):
        out, text = [], self.plain(text)
        for m in re.finditer(r'RACE-(\w+)-ANSWER\s+(?=\{)|(?=\{\s*"race"\s*:\s*")', text):
            a = json.JSONDecoder().raw_decode(text, m.end())[0]
            out.append((m.group(1) or a['race'], a))
        return out

    def judge(self, text):
        """problems of the ten answers in send order"""
        got, bad = self.answers(text), []
        want = ['STATE', 'setup done', 'A', 'B', '2A', 'B', '3A', 'B', 'teardown done', 'STATE']
        names = [n for n, _ in got]
        if names != want:
            return [f'answers {names}, expected {want} (send order)']
        a = [x for _, x in got]
        need = lambda ok, what: None if ok else bad.append(what)
        for k, s in (('first', a[0]), ('last', a[9])):
            need(s.get('clean') is True and s.get('rows') == {} and s.get('deal_history') is False and s.get('race_accounts') == [] and s.get('unread') == [], f'{k} state read: not clean: {json.dumps(s)[:200]}')
        slow = a[0].get('census_s')
        need(isinstance(slow, (int, float)) and not isinstance(slow, bool) and 0 <= slow <= 3, f'first state read: census_s {slow}, not 0 to 3: the setup must not be sent')
        need(a[0].get('counts') == a[9].get('counts') == a[8].get('counts') and bool(a[0].get('counts')), 'the counts after the teardown are not those before the setup')
        made = {k.rsplit('.', 1)[0] for k in MADE}
        need({t: (n or 0) + (1 if t in made else 0) for t, n in (a[0].get('counts') or {}).items()} == a[1].get('counts'), 'the setup did not add exactly one row to each of its tables')
        need(a[2].get('t') == 'ok' and a[2].get('first') == a[2].get('second') == 'applied' and a[2].get('history_rows') == 2, f'a: {a[2]}')
        waited = lambda b: b.get('t') == 'ok' and b.get('status') == 'not_found' and 2 <= float(b.get('waited_s', 0)) <= 8
        need(waited(a[3]), f'b after a: {a[3]}')
        need(a[4].get('t') == 'ok' and a[4].get('saved') == 'applied' and a[4].get('someone_waited') is True and a[4].get('body') == self.M.NEW_MD5['cloud_upsert_parties'], f'2a: {a[4]}')
        need(waited(a[5]), f'b after 2a: {a[5]}')
        need(a[6].get('someone_waited') is True and a[6].get('body') == self.M.md5(self.M.prosrc(self.wrong_function() + '\n')), f'3a: the other session did not wait, or the wrong order was not in effect: {a[6]}')
        need(sorted(x == '40P01' for x in (a[6].get('t'), a[7].get('t'))) == [False, True] and {a[6].get('t'), a[7].get('t')} == {'ok', '40P01'}, f'3a / b: not exactly one 40P01: the pair cannot see a wrong order: {a[6]} {a[7]}')
        saved = lambda x: x.get('t') == 'ok' and x.get('saved') == 'applied'
        stopped = lambda x, k: x.get('t') == '40P01' and x.get(k) is None
        need((stopped(a[6], 'saved') and waited(a[7])) or (saved(a[6]) and stopped(a[7], 'status')), f'3a / b: the side that went on did not finish as it should, or the stopped side reports a result: {a[6]} {a[7]}')
        return bad
