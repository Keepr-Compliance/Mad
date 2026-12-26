"""BACKLOG-4275 q31: the two-session files of migration 20270103100000 and their fixture person. Imported by harness_trim.py,
which writes and checks them through gen_trim.py. The order, and what each file must answer: README.md, "Two sessions".

THE PERSON: one invented account under one fixed id, two rows: auth.users and a marked cloud_autosave_settings row. No profile,
brokerage, licence, plan or file. That is enough: cloud_register_blob locks the settings row before it asks for a licence, and
the trim locks a marked person before it decides anything. The setup COMMITS the two rows, the teardown COMMITS their removal;
every other file ends in RAISE.

Each body is written as a list of STEPS (below). The files are rendered from it, and the offline model (model_run) runs the same
steps, their own conditions and statements, in SQLite: every refusal is shown with the mutation that removes it. SQLite, not
PostgreSQL: it says nothing about locks, triggers or rights."""
import copy
import json
import re
import sqlite3

ID = '00000000-0000-4275-8103-000000000001'   # pii-allow-uuid: invented fixture id
WAIVE = '   -- pii-allow-uuid: invented fixture id'
MAIL = 'race-4275trim@example.test'
LAST_START, LAST_STEP = 10, 16   # the setup starts in minutes 0 to 10; no race step after minute 16; the erase job runs at 23
FILES = {'state': 'race-4275trim-state-read.sql', 'setup': 'race-4275trim-0-setup-COMMITS.sql', 'a1': 'race-4275trim-1a-upload-holds.sql',
         'b1': 'race-4275trim-1b-trim-skips.sql', 'a2': 'race-4275trim-2a-trim-holds.sql', 'b2': 'race-4275trim-2b-upload-waits.sql',
         'teardown': 'race-4275trim-9-teardown-COMMITS.sql'}
COMMITS = ('setup', 'teardown')
WANT = {
    'state': 'RACE-STATE-ANSWER: before the setup and after the teardown "clean": true, "rows": {}, the same auth_users both times',
    'setup': 'HTTP 200, one row: {"race": "setup done", "rows": 2, "marked": 1, "auth_users": the number read before + 1}',
    'a1': 'RACE-A1-ANSWER, answer not_entitled (it comes after the lock), held_s about 12',
    'b1': 'RACE-B1-ANSWER with trim_busy 1, trim_errors 0, waited_s under 1',
    'a2': 'RACE-A2-ANSWER with trim_busy 0, trim_errors 0, held_s about 12', 'b2': 'RACE-B2-ANSWER with answer "blocked", waited_s about 3',
    'teardown': 'HTTP 200, one row: {"race": "teardown done", "rows": 0, "marked": 0, "auth_users": the number read before}',
}
MADE = json.dumps({'auth.users.id': 1, 'public.cloud_autosave_settings.user_id': 1}, sort_keys=True)

# every place that can name the id: each foreign key to auth.users or public.users, cascading ones included; each uuid column
# of public named user_id or owner_user_id; and the two user tables by their own id (public.users has no key to auth.users)
COUNT = """  v_have := '{}';
  FOR v_c IN
    SELECT format('%I.%I', ns.nspname, cl.relname) AS tbl, att.attname::text AS col
      FROM pg_catalog.pg_constraint con
      JOIN pg_catalog.pg_class cl ON cl.oid = con.conrelid
      JOIN pg_catalog.pg_namespace ns ON ns.oid = cl.relnamespace
      CROSS JOIN LATERAL unnest(con.conkey, con.confkey) AS pair(mine, theirs)
      JOIN pg_catalog.pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = pair.mine
      JOIN pg_catalog.pg_attribute ref ON ref.attrelid = con.confrelid AND ref.attnum = pair.theirs AND ref.attname = 'id'
     WHERE con.contype = 'f' AND con.confrelid IN ('auth.users'::regclass, 'public.users'::regclass)
    UNION
    SELECT format('%I.%I', ns.nspname, cl.relname), att.attname::text
      FROM pg_catalog.pg_class cl
      JOIN pg_catalog.pg_namespace ns ON ns.oid = cl.relnamespace AND ns.nspname = 'public'
      JOIN pg_catalog.pg_attribute att ON att.attrelid = cl.oid AND NOT att.attisdropped AND att.atttypid = 'uuid'::regtype
     WHERE cl.relkind IN ('r', 'p') AND att.attname IN ('user_id', 'owner_user_id')
    UNION VALUES ('auth.users', 'id'), ('public.users', 'id')
  LOOP
    EXECUTE format('SELECT count(*) FROM %s WHERE %I = $1', v_c.tbl, v_c.col) INTO v_n USING v_z;
    IF v_n > 0 THEN v_have := v_have || jsonb_build_object(v_c.tbl || '.' || v_c.col, v_n); END IF;
  END LOOP;
"""
MARKED = 'SELECT count(*) FROM public.cloud_autosave_settings s WHERE s.user_id = v_z AND s.files_over_since IS NOT NULL'

# a race sitting's person, of this kit or of another: every two-session kit makes its account under this pattern (race-<kit>@example.test),
# so two sittings cannot overlap. Standing test accounts at example.test do not carry the prefix and do not count
RACERS = "FROM auth.users u WHERE lower(u.email) LIKE 'race-%@example.test'"
assert re.fullmatch(r'race-[a-z0-9]+@example\.test', MAIL)

# the account columns the auth service writes as empty text and that have no default: a NULL there can break its account list
TOKENS = ('confirmation_token', 'recovery_token', 'email_change_token_new', 'email_change')

# not _cloud_erase_job_live(): that one also asks for scope_step_at, which a live run does not set today
LIVE = "EXISTS (SELECT 1 FROM public.cloud_blob_erase_runs run WHERE run.mode = 'live' AND run.started_at > now() - interval '2 days')"

# ('refuse', name, condition, message, value)  RAISE when the condition is true
# ('count',)                                   v_have := {"table.column": rows} of the fixture id
# ('sql', statement)                           run as it stands
# ('one', name, statement)                     run, and RAISE unless exactly one row went
STEPS = {
    'setup': [
        ('refuse', 'minute', f'extract(minute FROM clock_timestamp()) > {LAST_START}', f'minute % is not in 0 to {LAST_START}: wait for the next hour', 'extract(minute FROM clock_timestamp())'),
        ('sql', 'SET LOCAL session_replication_role = replica'),
        ('refuse', 'triggers', "current_setting('session_replication_role') IS DISTINCT FROM 'replica'", 'the triggers are not off: %', "current_setting('session_replication_role')"),
        ('refuse', 'migration', "NOT EXISTS (SELECT 1 FROM supabase_migrations.schema_migrations m WHERE m.version = '{V}')", 'migration {V} is not applied (rows of the id: %)', 'v_have'),
        ('refuse', 'live', LIVE, 'the erase job ran live in the last 2 days: it is not in practice mode (rows of the id: %)', 'v_have'),
        ('count',),
        ('refuse', 'exists', "v_have IS DISTINCT FROM '{}'::jsonb OR EXISTS (SELECT 1 FROM auth.users u WHERE lower(u.email) = v_mail)"
                             " OR EXISTS (SELECT 1 FROM public.users u WHERE lower(u.email) = v_mail)", 'the fixture id or address is already there: %', 'v_have'),
        ('refuse', 'other', f'EXISTS (SELECT 1 {RACERS})', 'the account of a race sitting is there, wait until its teardown: %', f"(SELECT string_agg(u.email, ', ' ORDER BY u.email) {RACERS})"),
        ('sql', "INSERT INTO auth.users (id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at,\n"
                f"                          {', '.join(TOKENS)})\n"
                "  VALUES (v_z, v_mail, 'authenticated', 'authenticated', '00000000-0000-0000-0000-000000000000', '{\"provider\":\"email\"}', '{}', now(), now(),\n"
                "          '', '', '', '')"),
        ('sql', "INSERT INTO public.cloud_autosave_settings (user_id, files_over_since, files_over_limit_mb, files_over_seen_at)\n"
                "  VALUES (v_z, now() - interval '1 hour', 1, now())"),
        ('sql', 'SET LOCAL session_replication_role = origin'),
        ('count',),
        ('refuse', 'made', "v_have IS DISTINCT FROM '" + MADE + "'::jsonb", 'the rows made are not the two expected: %', 'v_have'),
    ],
    'teardown': [
        ('count',),
        ('refuse', 'found', "v_have IS DISTINCT FROM '" + MADE + "'::jsonb", 'the rows of the fixture id are not exactly the two of the setup: %', 'v_have'),
        ('one', 'settings', 'DELETE FROM public.cloud_autosave_settings s WHERE s.user_id = v_z'),
        ('one', 'account', 'DELETE FROM auth.users u WHERE u.id = v_z AND u.email = v_mail'),
        ('count',),
        ('refuse', 'left', "v_have IS DISTINCT FROM '{}'::jsonb", 'rows are left: %', 'v_have'),
    ],
    'state': [('count',)],
}
# a message goes into a quoted SQL literal and has one value: no quote, one place
for _s in (x for _x in STEPS.values() for x in _x if x[0] == 'refuse'):
    assert "'" not in _s[3] and _s[3].count('%') == 1, ('a refusal text that breaks its RAISE', _s[1])
# so does the name of a 'one' step
for _s in (x for _x in STEPS.values() for x in _x if x[0] == 'one'):
    assert "'" not in _s[1] and '%' not in _s[1], ('a step name that breaks its RAISE', _s[1])

CLEAN = "v_have = '{}'::jsonb"


def top(g, side, limits, guard):
    f = FILES
    return (f"-- (generated by {g.REL}/gen_trim.py; do not hand-edit). NOT FOR THE STAGED SITTING: needs its own before-note.\n"
            f"-- Two sessions, migration {g.V} APPLIED, the erase job in practice mode. Fixture id {ID}.{WAIVE}\n"
            f"-- Order: {f['state']}; {f['setup']} (minute 0 to {LAST_START}); 1a and, 2 to 4 s later in a second session, 1b; then 2a and,\n"
            f"--   2 to 4 s later in a second session, 2b; {f['teardown']} (always, before minute 18); the state read again.\n"
            "-- 1: an upload that started first holds the person's settings row: the erase job must SKIP the person, not wait.\n"
            "-- 2: a trim that started first holds the row: an upload must WAIT for it.\n"
            f"-- This file ({side}): {WANT[side]}.\n" + ''.join(limits) + guard)


def render(side, steps, v):
    out = []
    for s in steps:
        if s[0] == 'count':
            out.append(COUNT)
        elif s[0] == 'sql':
            out.append(f'  {s[1]};\n')
        elif s[0] == 'refuse':
            out.append(f"  IF {s[2]} THEN   /*RACE:{s[1]}*/\n    RAISE EXCEPTION 'race {side} REFUSED, nothing kept: {s[3]}', {s[4]};\n  END IF;\n")
        else:
            out.append(f"  {s[2]};\n  GET DIAGNOSTICS v_n = ROW_COUNT;\n  IF v_n <> 1 THEN   /*RACE:{s[1]}*/\n"
                       f"    RAISE EXCEPTION 'race {side} REFUSED, nothing kept: % rows of {s[1]}, expected 1', v_n;\n  END IF;\n")
    return ''.join(out).replace('{V}', v)


DECLARE = f"DECLARE v_z uuid := '{ID}';{WAIVE}\n  v_mail text := '{MAIL}'; v_have jsonb := '{{}}'; v_c record; v_n bigint;"
AFTER = (f"WITH p(z) AS (VALUES ('{ID}'::uuid)){WAIVE}\n"
         "SELECT jsonb_build_object('race', '{what} done',\n"
         "         'rows', (SELECT count(*) FROM auth.users u WHERE u.id = p.z) + (SELECT count(*) FROM public.cloud_autosave_settings s WHERE s.user_id = p.z),\n"
         f"         'marked', ({MARKED.replace('v_z', 'p.z')}), 'auth_users', (SELECT count(*) FROM auth.users)) AS answer FROM p;\n")


def text(g, side, limits, guard, steps=None):
    head = top(g, side, limits, guard)
    if side in STEPS:
        body = render(side, STEPS[side] if steps is None else steps, g.V)
        if side == 'state':
            body += (f"  RAISE EXCEPTION 'RACE-STATE-ANSWER %', json_build_object('clean', {CLEAN}, 'rows', v_have,\n"
                     f"    'marked', ({MARKED}), 'auth_users', (SELECT count(*) FROM auth.users),\n"
                     f"    'live_run_2_days', {LIVE}, 'minute', extract(minute FROM clock_timestamp()));\n")
        return head + f'DO $race$\n{DECLARE}\nBEGIN\n{body}END\n$race$;\n' + (AFTER.replace('{what}', side) if side in COMMITS else '')
    register = ("public.cloud_register_blob(v_z, '00000000-0000-0000-0000-000000000000'::uuid, repeat('a', 64), 1::bigint, 'application/octet-stream')::text")
    person = ("  PERFORM set_config('request.jwt.claims', json_build_object('sub', v_z, 'role', 'authenticated')::text, true);\n"
              "  PERFORM set_config('request.jwt.claim.sub', v_z::text, true);\n"
              "  PERFORM set_config('request.jwt.claim.role', 'authenticated', true);\n")
    job = ("  PERFORM set_config('request.jwt.claims', '{\"role\": \"service_role\"}', true);\n"
           "  PERFORM set_config('request.jwt.claim.sub', '', true);\n"
           "  PERFORM set_config('request.jwt.claim.role', 'service_role', true);\n")
    n = side.upper()
    pick = (f"  IF extract(minute FROM clock_timestamp()) > {LAST_STEP} THEN   /*RACE:late*/\n"
            f"    RAISE EXCEPTION 'RACE-{n}-ANSWER %', json_build_object('error', 'after minute {LAST_STEP}: send the teardown now');\n  END IF;\n"
            "  IF NOT EXISTS (SELECT 1 FROM public.cloud_autosave_settings s JOIN auth.users u ON u.id = s.user_id\n"
            "                  WHERE s.user_id = v_z AND u.email = v_mail AND s.files_over_since IS NOT NULL) THEN   /*RACE:person*/\n"
            f"    RAISE EXCEPTION 'RACE-{n}-ANSWER %', json_build_object('error', 'the marked fixture person is not there');\n  END IF;\n")
    claim = "  v_r := (public.cloud_blob_erase_claim(false, 1, 1) -> 'counts')::text;\n"
    call = {'a1': person + f'  v_r := {register};\n', 'b1': job + claim, 'a2': job + claim,
            'b2': person + f"  BEGIN\n    v_r := {register};\n  EXCEPTION WHEN lock_not_available THEN v_r := 'blocked';\n  END;\n"}[side]
    hold, key = ('  PERFORM pg_sleep(12);\n', 'held_s') if side in ('a1', 'a2') else ('', 'waited_s')
    return (head + f"DO $race$\nDECLARE v_z uuid := '{ID}';{WAIVE}\n  v_mail text := '{MAIL}'; v_r text; v_t0 timestamptz;\nBEGIN\n" + pick
            + '  v_t0 := clock_timestamp();\n' + call + hold
            + f"  RAISE EXCEPTION 'RACE-{n}-ANSWER %', json_build_object('answer', v_r, '{key}', round(extract(epoch FROM clock_timestamp() - v_t0)::numeric, 1));\n"
              'END\n$race$;\n')


# ------------------------------------------------------------------------------------------------ static rules
WRITES = {'setup': ['auth.users', 'public.cloud_autosave_settings'], 'teardown': ['public.cloud_autosave_settings', 'auth.users']}


def static(t, side, forbidden, table):
    bad = []
    for p in forbidden:
        if re.search(p, t, re.I) and not (p == r'\bpg_sleep' and side in ('a1', 'a2')):
            bad.append(f'race {side}: forbidden: {p}')
    if 'NOT FOR THE STAGED SITTING' not in t.split('\n')[0] or 'DO $guard4271sw$' not in t or t.index('DO $guard4271sw$') > t.index('DO $race$'):
        bad.append(f'race {side}: not marked as outside the staged sitting, or no test-database guard first')
    writes = re.findall(r'\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+' + table, t)
    if writes != WRITES.get(side, []):
        bad.append(f'race {side}: writes {writes}')
    if any('v_z' not in m.group(0) for m in re.finditer(r'\b(?:INSERT\s+INTO|DELETE\s+FROM)\b[^;]*;', t)):
        bad.append(f'race {side}: a write that does not name the fixture id')
    ends = t.rstrip().endswith("AS answer FROM p;") if side in COMMITS else bool(re.search(rf"RAISE EXCEPTION 'RACE-{side.upper()}-ANSWER %', [^;]*;\nEND\n\$race\$;\s*$", t))
    if (side in COMMITS) != ('COMMITS' in FILES[side]) or not ends:
        bad.append(f'race {side}: a file that commits must say so in its name; any other ends in its answer RAISE')
    if side != 'state' and side not in STEPS and ("u.email LIKE" in t or 'LIMIT 1' in t or t.count(ID) != 2 or '/*RACE:late*/' not in t):
        bad.append(f'race {side}: the person must be the fixed id, and the step must refuse after minute {LAST_STEP}')
    if side == 'setup' and not re.search(r'BEGIN\n  IF extract.*?END IF;\n  SET LOCAL session_replication_role = replica;', t, re.S):
        bad.append('race setup: the triggers must go off before anything else is done')
    return bad


# ------------------------------------------------------------------------------------------------ the offline model
KEYS = [('auth.users', 'id'), ('public.users', 'id'), ('public.cloud_autosave_settings', 'user_id'), ('public.member_addons', 'user_id'), ('auth.identities', 'user_id')]


def sq(e, v):
    for a, b in (('{V}', v), ('::jsonb', ''), ('::text', ''), ('extract(minute FROM clock_timestamp())', ':minute'), ("current_setting('session_replication_role')", ':repl'),
                 ('IS DISTINCT FROM', 'IS NOT'), ("now() - interval '2 days'", '0'), ("now() - interval '1 hour'", '1'), ('now()', '2')):
        e = e.replace(a, b)
    e = re.sub(r"'[^']*'|\b(auth|public|supabase_migrations)\.(\w+)", lambda m: f'{m.group(1)}_{m.group(2)}' if m.group(1) else m.group(0), e)   # not inside a literal
    e = re.sub(r'\b(DELETE FROM \w+) (\w+) WHERE', r'\1 AS \2 WHERE', e)
    return re.sub(r'\bv_(z|mail|have|n)\b', r':\1', e)


def model_run(steps, rows, v, minute=5, live=0, applied=True, settable=True):
    """('done' or 'refused: <name>', the rows after it) of one file over rows {table: [(id, email or None)]}"""
    db = sqlite3.connect(':memory:', isolation_level=None)
    cols = {'auth_users': 'id, email, aud, role, instance_id, raw_app_meta_data, raw_user_meta_data, created_at, updated_at, '
                           + ', '.join(f"{t} NOT NULL" for t in TOKENS), 'public_users': 'id, email',
            'public_cloud_autosave_settings': 'user_id, files_over_since, files_over_limit_mb, files_over_seen_at', 'public_member_addons': 'user_id', 'auth_identities': 'user_id',
            'supabase_migrations_schema_migrations': 'version', 'public_cloud_blob_erase_runs': 'mode, started_at'}
    for t, c in cols.items():
        db.execute(f'CREATE TABLE {t} ({c})')
    for t, rs in rows.items():
        for r in rs:
            tok = TOKENS if t == 'auth.users' else ()   # the other accounts have empty texts there
            db.execute(f"INSERT INTO {t.replace('.', '_')} ({', '.join((('id', 'email') if t.endswith('.users') else ('user_id',)) + tok)}) VALUES ({','.join('?' * len(r + tok))})", r + ('',) * len(tok))
    if applied:
        db.execute('INSERT INTO supabase_migrations_schema_migrations VALUES (?)', (v,))
    db.execute('INSERT INTO public_cloud_blob_erase_runs VALUES (?, 1)', ('live' if live else 'dry_run',))
    env = {'z': ID, 'mail': MAIL, 'have': '{}', 'n': None, 'minute': minute, 'repl': 'origin'}

    def run(e):
        e = sq(e, v)
        return db.execute(e, {k: x for k, x in env.items() if re.search(rf':{k}\b', e)})
    state = lambda: {f'{t}.{c}': n for t, c in KEYS for n in [db.execute(f"SELECT count(*) FROM {t.replace('.', '_')} WHERE {c} = ?", (ID,)).fetchone()[0]] if n}
    before = state()
    db.execute('BEGIN')
    for s in steps:
        name = None
        if s[0] == 'count':
            env['have'] = json.dumps(state(), sort_keys=True)
        elif s[0] == 'sql' and 'session_replication_role' in s[1]:
            if not settable:
                return 'refused: 42501', before
            env['repl'] = s[1].split('= ')[1]
        elif s[0] == 'sql':
            run(s[1])
        elif s[0] == 'refuse':
            name = s[1] if run(f'SELECT ({s[2]})').fetchone()[0] else None
        else:
            name = s[1] if run(s[2]).rowcount != 1 else None
        if name:
            db.execute('ROLLBACK')
            return f'refused: {name}', before
    db.execute('COMMIT')
    return 'done', state()


ACC, SET = {'auth.users': [(ID, MAIL)]}, {'public.cloud_autosave_settings': [(ID,)]}
BASE = {'auth.users': [('u-1', 'someone@example.com')], 'public.cloud_autosave_settings': [('u-1',)]}
BOTH = json.loads(MADE)


def plus(*ds):
    out = {}
    for d in ds:
        for k, x in d.items():
            out[k] = out.get(k, []) + x
    return out


def cases(v):
    """name -> (file, rows before, model arguments, wanted answer, wanted rows after)"""
    fx = plus(ACC, SET)
    extra = plus(fx, {'public.member_addons': [(ID,)]})
    return {
        'setup, nothing there': ('setup', BASE, {}, 'done', BOTH),
        'setup in minute 10': ('setup', BASE, {'minute': 10}, 'done', BOTH),
        'setup in minute 11': ('setup', BASE, {'minute': 11}, 'refused: minute', {}),
        'setup, triggers may not be switched off': ('setup', BASE, {'settable': False}, 'refused: 42501', {}),
        'setup, migration not applied': ('setup', BASE, {'applied': False}, 'refused: migration', {}),
        'setup, a live erase run': ('setup', BASE, {'live': 1}, 'refused: live', {}),
        "setup while another race's person is there": ('setup', plus(BASE, {'auth.users': [('u-2', 'race-other@Example.test')]}), {}, 'refused: other', {}),
        'setup with standing test accounts': ('setup', plus(BASE, {'auth.users': [('u-3', 'qa-0000-walk@example.test'), ('u-4', 'x-race-1@example.test'), ('u-5', 'race-1@example.com')]}), {}, 'done', BOTH),
        'setup on an existing id': ('setup', plus(BASE, {'auth.users': [(ID, 'x@example.test')]}), {}, 'refused: exists', {'auth.users.id': 1}),
        'setup on an existing address': ('setup', plus(BASE, {'auth.users': [('u-2', MAIL.upper())]}), {}, 'refused: exists', {}),
        'setup on a leftover profile': ('setup', plus(BASE, {'public.users': [(ID, None)]}), {}, 'refused: exists', {'public.users.id': 1}),
        'setup sent twice': ('setup', plus(BASE, fx), {}, 'refused: exists', BOTH),
        'teardown': ('teardown', plus(BASE, fx), {}, 'done', {}),
        'teardown with one extra foreign-key row': ('teardown', plus(BASE, extra), {}, 'refused: found', {**BOTH, 'public.member_addons.user_id': 1}),
        'teardown with a profile': ('teardown', plus(BASE, fx, {'public.users': [(ID, MAIL)]}), {}, 'refused: found', {**BOTH, 'public.users.id': 1}),
        'teardown sent twice': ('teardown', BASE, {}, 'refused: found', {}),
        'teardown, the account has another address': ('teardown', plus(BASE, SET, {'auth.users': [(ID, 'x@example.test')]}), {}, 'refused: account', BOTH),
    }


def without(side, name):
    return [s for s in STEPS[side] if not (s[0] in ('refuse', 'one') and s[1] == name)]


def mutants():
    """name -> (file, its steps with the mutation, the cases that must change)"""
    swap = lambda side, old, new: [tuple(x.replace(old, new) if isinstance(x, str) else x for x in s) for s in STEPS[side]]
    return {
        'setup without the minute check': ('setup', without('setup', 'minute'), ['setup in minute 11']),
        'setup without the migration check': ('setup', without('setup', 'migration'), ['setup, migration not applied']),
        'setup without the live-run check': ('setup', without('setup', 'live'), ['setup, a live erase run']),
        'setup without the check for an existing id or address': ('setup', without('setup', 'exists'),
                                                                 ['setup on an existing id', 'setup on an existing address', 'setup on a leftover profile', 'setup sent twice']),
        "setup without the check for another race's person": ('setup', without('setup', 'other'), ["setup while another race's person is there"]),
        'setup without the prefix in that check': ('setup', swap('setup', "'race-%@example.test'", "'%@example.test'"), ['setup with standing test accounts']),
        **{f'setup that leaves {c} NULL': ('setup', swap('setup', "'', '', '', '')", ', '.join('NULL' if x == c else "''" for x in TOKENS) + ')'),
                                           ['setup in minute 10', 'setup with standing test accounts', 'setup, nothing there']) for c in TOKENS},
        'setup without any check of accounts and rows': ('setup', [s for s in without('setup', 'exists') if s[1:2] not in (('made',), ('other',))],
                                                         ["setup while another race's person is there", 'setup on an existing id', 'setup on an existing address',
                                                          'setup on a leftover profile', 'setup sent twice']),
        'teardown without the count of the rows found': ('teardown', without('teardown', 'found'), ['teardown sent twice', 'teardown with one extra foreign-key row', 'teardown with a profile']),
        'teardown without both of its row checks': ('teardown', [s for s in without('teardown', 'found') if s[1:2] != ('left',)],
                                                    ['teardown with one extra foreign-key row', 'teardown with a profile', 'teardown sent twice']),
        'teardown by the id alone': ('teardown', swap('teardown', ' AND u.email = v_mail', ''), ['teardown, the account has another address']),
    }


def model(v, side=None, steps=None):
    """[cases whose answer or rows differ from what is wanted], with one file's steps replaced when given"""
    bad = []
    for n, (s, rows, args, want, after) in cases(v).items():
        if side and s != side:
            continue
        try:
            got = model_run(STEPS[s] if steps is None else steps, copy.deepcopy(rows), v, **args)
        except sqlite3.Error as e:
            got = (f'error {e}', None)
        if got != (want, after):
            bad.append((n, got))
    return bad


def clean_answers(cond=CLEAN):
    """what the state read says of: nothing left; one row left; the two rows of the setup"""
    db = sqlite3.connect(':memory:')
    return [bool(db.execute(f"SELECT ({sq(cond, '')})", {'have': h}).fetchone()[0]) if ':have' in sq(cond, '') else bool(db.execute(f'SELECT ({cond})').fetchone()[0])
            for h in ('{}', '{"public.member_addons.user_id": 1}', MADE)]


def selftest(g, say):
    got = model(g.V)
    say(not got, f'race model: {len(cases(g.V))} cases' + ''.join(f'; {n}: {x}' for n, x in got))
    for what, (side, steps, want) in mutants().items():
        lost = [s for s in STEPS[side] if s not in steps]
        print(f'MUTATION APPLIED race, {what}: ' + ' | '.join((s[2] if s[0] != 'sql' else s[1]).replace('{V}', g.V)[:110] for s in lost))
        red = [n for n, _ in model(g.V, side, steps)]
        say(bool(lost) and set(want) == set(red), f'race model: {what}: red on {red}')
    say(clean_answers() == [True, False, False], 'race state read: clean only when nothing is left')
    print("MUTATION APPLIED race, state read that always says clean: 'clean', true")
    say(clean_answers('1') != [True, False, False], 'race state read: the one that always says clean differs on a leftover')
