"""BACKLOG-4297 switch notices: the texts of migration 20270109100000, its rollback, its read-only pre- and post-check. Imported by gen.py.

The claim, done, give-up list and give-up acknowledgement are the live texts of the computer-move notices (md5 asserted) with exact-once
edits, so the lease, the retry schedule and the give-up rule are the ones already in use."""
import hashlib
import os

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4297-notices'
V = '20270109100000'
NAME = 'backlog_4297_ai_connections_notices'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
P1V = '20270101100000'
P2V = '20270105100000'     # the switch takes effect: before it "AI apps have stopped working" is not true
T = 'public.org_ai_connection_notices'
AUD = 'public.org_ai_connection_settings_audit'
TRG = 'org_ai_connection_notice_on_change'
LEDGER = 'supabase_migrations.schema_migrations'
md5 = lambda s: hashlib.md5(s.encode('utf-8')).hexdigest()
rd = lambda p: open(os.path.join(REPO, p), encoding='utf-8').read()
lit = lambda s: "'" + s.replace("'", "''") + "'"


def edit(text, old, new, what='edit'):
    n = text.count(old)
    if n != 1:
        raise SystemExit(f'{what}: the text to replace is there {n} times, not once: {old[:80]!r}')
    return text.replace(old, new)


def stmt_of(text, fn):
    i = text.index(f'CREATE OR REPLACE FUNCTION public.{fn}(')
    j = text.index('\n$fn$;\n', i) + 7
    out = text[i:j]
    for line in text[j:].split('\n'):
        if not line.startswith(('REVOKE ', 'GRANT ')):
            break
        out += line + '\n'
    return out


prosrc = lambda s: s[s.index('$fn$') + 4:s.rindex('$fn$')]
between = lambda t, a, b: t[t.index(a):t.index(b, t.index(a)) + len(b)]

# ------------------------------------------------------------------------------------------------ the live texts this follows
_RETRY = rd('supabase/migrations/20261210100000_backlog_4268_notice_retry.sql')
_MOVE = rd('supabase/migrations/20261123100000_backlog_4263_one_computer.sql')
_ALLOW = rd('supabase/migrations/20261014002359_backlog_3917_member_status_allow_list.sql')
SRC_CLAIM = stmt_of(_RETRY, 'cloud_computer_move_notice_claim')
SRC_DONE = stmt_of(_MOVE, 'cloud_computer_move_notice_done')
SRC_LIST = stmt_of(_RETRY, 'security_notice_gave_up_list')
SRC_ACK = stmt_of(_RETRY, 'security_notice_gave_up_ack')
for _s, _w in ((SRC_CLAIM, 'e6761eca722ef24bf58a0b8e2ae0c479'), (SRC_DONE, 'b4b115cf7f04d19977baf0b5a622032a'),
               (SRC_LIST, 'e0649ee1b6ffdef1e9bbe4d13926928f'), (SRC_ACK, 'bdcb071e93c0619e08056fa769a03311')):
    assert md5(prosrc(_s)) == _w, ('a text this migration follows has changed', _s[:80], md5(prosrc(_s)))
_i = _ALLOW.index('CREATE OR REPLACE FUNCTION public.member_status_grants_access(')
GRANTS_BODY = _ALLOW[_ALLOW.index('$function$', _i) + 10:_ALLOW.index('$function$;', _i)]
DEPS = {'public.member_status_grants_access(text)': md5(GRANTS_BODY),
        'public._security_notice_backoff(integer)': '58e1777e6bb811f60172633679fc96e7',
        'public._security_notice_giveup()': 'a3e4486e55c4dadf3fba2ef37c41a259'}

# ------------------------------------------------------------------------------------------------ table
TABLE = f"""CREATE TABLE {T} (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id          uuid NOT NULL,
  audit_id         uuid NOT NULL REFERENCES {AUD} (id) ON DELETE CASCADE,
  changed_at       timestamptz NOT NULL,
  changed_by_email text NULL,
  changed_by_name  text NULL,
  status           text NOT NULL DEFAULT 'due' CHECK (status IN ('due', 'sent', 'queued', 'failed', 'skipped')),
  attempts         smallint NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  lease_until      timestamptz NULL,
  sent_at          timestamptz NULL,
  last_error       text NULL CHECK (last_error IS NULL OR char_length(last_error) <= 40),
  next_attempt_at  timestamptz NULL DEFAULT now(),
  first_attempt_at timestamptz NULL,
  gave_up_at       timestamptz NULL,
  alerted_at       timestamptz NULL,
  alert_tried_at   timestamptz NULL,
  CONSTRAINT org_ai_connection_notices_once UNIQUE (audit_id, user_id)
);
CREATE INDEX org_ai_connection_notices_due_idx ON {T} (changed_at) WHERE status = 'due';
CREATE INDEX org_ai_connection_notices_user_idx ON {T} (user_id);
ALTER TABLE {T} ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE {T} FROM PUBLIC, anon, authenticated, service_role;
REVOKE TRUNCATE ON TABLE {T} FROM anon, authenticated;
"""


def grants(sig, *roles):
    return (f'REVOKE ALL ON FUNCTION {sig} FROM PUBLIC, anon, authenticated, service_role;\n'
            + ''.join(f'GRANT EXECUTE ON FUNCTION {sig} TO {r};\n' for r in roles))


CHANGED = 'coalesce(a.enabled_before, true) IS DISTINCT FROM a.enabled_after'
FN = {}
SIGS = {'_org_ai_connection_notice_queue': 'public._org_ai_connection_notice_queue(uuid)',
        '_org_ai_connection_notice_on_change': 'public._org_ai_connection_notice_on_change()',
        'org_ai_connection_notice_claim': 'public.org_ai_connection_notice_claim(integer)',
        'org_ai_connection_notice_done': 'public.org_ai_connection_notice_done(uuid,integer,text,text)',
        'org_ai_connection_notice_gave_up_list': 'public.org_ai_connection_notice_gave_up_list()',
        'org_ai_connection_notice_gave_up_ack': 'public.org_ai_connection_notice_gave_up_ack(uuid[])'}
# SECURITY DEFINER, the roles that may execute
MODES = {fn: (False, ()) if fn.startswith('_') else (True, ('service_role',)) for fn in SIGS}

FN['_org_ai_connection_notice_queue'] = f"""CREATE OR REPLACE FUNCTION public._org_ai_connection_notice_queue(p_audit uuid)
RETURNS void LANGUAGE sql VOLATILE SECURITY INVOKER SET search_path = '' AS $fn$
  INSERT INTO {T} (audit_id, user_id, changed_at, changed_by_email, changed_by_name)
  SELECT a.id, m.user_id, a.changed_at,
         acc.email,   /*BY:address*/
         left(coalesce(nullif(btrim(p.display_name), ''), nullif(btrim(coalesce(p.first_name, '') || ' ' || coalesce(p.last_name, '')), '')), 200)   /*BY:name*/
    FROM {AUD} a
    JOIN public.organization_members m ON m.organization_id = a.organization_id   /*TO:brokerage*/
    LEFT JOIN auth.users acc ON acc.id = a.changed_by
    LEFT JOIN public.users p ON p.id = a.changed_by
   WHERE a.id = p_audit   /*TO:change*/
     AND {CHANGED}   /*TO:changed*/
     AND m.user_id IS NOT NULL   /*TO:person*/
     AND m.role IN ('admin', 'it_admin')   /*TO:role*/
     AND public.member_status_grants_access(m.license_status)   /*TO:active*/
  ON CONFLICT (audit_id, user_id) DO NOTHING   /*TO:once*/
$fn$;
""" + grants(SIGS['_org_ai_connection_notice_queue'])

HANDLER = ("  EXCEPTION WHEN OTHERS THEN   /*ON_CHANGE:keep*/\n"
           "    RAISE WARNING 'org_ai_connection_notices: not queued with the change (% %), the claim queues it', SQLSTATE, left(SQLERRM, 200);\n")
FN['_org_ai_connection_notice_on_change'] = """CREATE OR REPLACE FUNCTION public._org_ai_connection_notice_on_change()
RETURNS trigger LANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path = '' SET lock_timeout = '1s' AS $fn$
BEGIN
  BEGIN
    PERFORM public._org_ai_connection_notice_queue(NEW.id);
""" + HANDLER + """  END;
  RETURN NULL;
END
$fn$;
""" + grants(SIGS['_org_ai_connection_notice_on_change'])
# the settings each function carries. The trigger's lock wait ends after 1 s as an error its handler catches; a cancelled statement is not one
CONFIG = {fn: ['search_path=""'] + (['lock_timeout=1s'] if fn == '_org_ai_connection_notice_on_change' else []) for fn in SIGS}

BACKSTOP = f"""  -- a change whose notices could not be written with it: queue them now. One change per block, so one failure never stops the rest
  -- (each brokerage's oldest first, then each one's second: no brokerage holds back another)
  FOR v_audit IN SELECT q.id
                   FROM (SELECT a.id, a.changed_at, row_number() OVER (PARTITION BY a.organization_id ORDER BY a.changed_at, a.id) AS turn
                           FROM {AUD} a
                          WHERE a.changed_at > now() - interval '7 days'   /*BACKSTOP:window*/
                            AND {CHANGED}
                            AND NOT EXISTS (SELECT 1 FROM {T} n WHERE n.audit_id = a.id)) q
                  ORDER BY q.turn, q.changed_at, q.id LIMIT 100 LOOP   /*FAIR:backstop*/
    BEGIN
      PERFORM public._org_ai_connection_notice_queue(v_audit);   /*BACKSTOP:queue*/
      v_late := v_late + (SELECT count(*) FROM {T} n WHERE n.audit_id = v_audit);   /*GAP:late*/
    EXCEPTION WHEN OTHERS THEN
      RAISE WARNING 'org_ai_connection_notices: still not queued (% %)', SQLSTATE, left(SQLERRM, 200);
    END;
  END LOOP;
"""
WINDOW = "a.changed_at > now() - interval '7 days'"
MISSING = f"""  -- changes that still have no notice although their brokerage has somebody to tell: the sender reports a number above 0
  SELECT count(*) INTO v_missing
    FROM {AUD} a
   WHERE {WINDOW}
     AND {CHANGED}   /*GAP:changed*/
     AND NOT EXISTS (SELECT 1 FROM {T} n WHERE n.audit_id = a.id)
     AND EXISTS (SELECT 1 FROM public.organization_members m
                  WHERE m.organization_id = a.organization_id AND m.user_id IS NOT NULL AND m.role IN ('admin', 'it_admin')
                    AND public.member_status_grants_access(m.license_status));   /*GAP:missing*/
"""
CLEAR_SKIP = ', changed_by_email = NULL, changed_by_name = NULL'
DELETED = f"""  -- the recipient's account was deleted since: nobody to write to, and nothing to alert about
  UPDATE {T} n
     SET status = 'skipped', last_error = 'account_deleted', lease_until = NULL{CLEAR_SKIP}   /*DELETED:skip*/
   WHERE n.id IN (SELECT x.id FROM {T} x
                   WHERE x.status = 'due'
                     AND (x.lease_until IS NULL OR x.lease_until <= now() + interval '1 minute')   /*LEASE:deleted*/
                     AND NOT EXISTS (SELECT 1 FROM auth.users acc WHERE acc.id = x.user_id)
                   LIMIT 500 FOR UPDATE SKIP LOCKED);
"""
RETURN = "  RETURN jsonb_build_object('notices', v_rows, 'backstop_queued', v_late, 'changes_without_notices', v_missing);   /*KEYS:answer*/\n"
_c = SRC_CLAIM.replace('cloud_computer_move_notice_claim', 'org_ai_connection_notice_claim').replace('cloud_computer_move_notices', 'org_ai_connection_notices').replace('moved_at', 'changed_at')
_c = edit(_c, '/*CALLER:move_claim*/', '/*CALLER:claim*/')
_c = edit(_c, '  v_min integer;\n', '  v_min integer;\n  v_audit uuid;\n  v_late integer := 0;\n  v_missing integer;\n')
_c = edit(_c, "  SELECT g.give_up_after,", BACKSTOP + MISSING + DELETED + "  SELECT g.give_up_after,")
_c = edit(_c, '  RETURN v_rows;\n', RETURN)
_c = edit(_c, 'RETURNING n.id, n.user_id, n.changed_at, n.attempts)', 'RETURNING n.id, n.user_id, n.audit_id, n.changed_at, n.changed_by_email, n.changed_by_name, n.attempts, c.turn)')
# fair between brokerages: each one's oldest due notice first, then each one's second, and so on. The conditions stand twice: the inner ones
# choose what is ranked, the outer ones are checked again on the locked row
DUE = """WHERE x.status = 'due'
       AND (x.lease_until IS NULL OR x.lease_until <= now() + interval '1 minute')   /*LEASE:free*/
       AND (x.next_attempt_at IS NULL OR x.next_attempt_at <= now() + interval '1 minute')   /*DUE:next*/
"""
_c = edit(_c, f'''  WITH c AS (
    SELECT x.id FROM {T} x
     {DUE}     ORDER BY x.changed_at, x.id
''', f'''  WITH r AS (
    SELECT x.id, row_number() OVER (PARTITION BY a.organization_id ORDER BY x.changed_at, x.id) AS turn
      FROM {T} x
      JOIN {AUD} a ON a.id = x.audit_id
     {DUE.replace('LEASE:free', 'LEASE:ranked').replace('DUE:next', 'DUE:ranked')}  ),
  c AS (
    SELECT x.id, r.turn
      FROM {T} x
      JOIN r ON r.id = x.id
     {DUE}     ORDER BY r.turn, x.changed_at, x.id   /*FAIR:claim*/
''')
_c = edit(_c, '     FOR UPDATE SKIP LOCKED),\n', '     FOR UPDATE OF x SKIP LOCKED),\n')
KEYS = """  SELECT coalesce(jsonb_agg(jsonb_build_object('id', u.id, 'user_id', u.user_id, 'changed_at', u.changed_at, 'attempts', u.attempts,
                                               'enabled', a.enabled_after, 'organization_name', o.name,
                                               'changed_by', CASE WHEN u.changed_by_email IS NULL AND u.changed_by_name IS NULL THEN NULL ELSE
                                                 jsonb_build_object('email', u.changed_by_email, 'name', u.changed_by_name) END)
                            ORDER BY u.turn, u.changed_at, u.id), '[]'::jsonb)   /*KEYS:claim*/
"""
_c = edit(_c, "  SELECT coalesce(jsonb_agg(jsonb_build_object('id', u.id, 'user_id', u.user_id, 'changed_at', u.changed_at, 'attempts', u.attempts) ORDER BY u.changed_at, u.id), '[]'::jsonb)   /*KEYS:claim*/\n", KEYS)
FN['org_ai_connection_notice_claim'] = edit(_c, '    FROM u;\n', f"""    FROM u
    JOIN {AUD} a ON a.id = u.audit_id
    JOIN public.organizations o ON o.id = a.organization_id;
""")
FN['org_ai_connection_notice_done'] = edit(SRC_DONE, '/*CALLER:move_done*/', '/*CALLER:done*/').replace('cloud_computer_move_notice_done', 'org_ai_connection_notice_done').replace('cloud_computer_move_notices', 'org_ai_connection_notices')

_REFUSE = lambda k: f"  IF auth.role() IS DISTINCT FROM 'service_role' THEN   /*CALLER:{k}*/\n    RAISE EXCEPTION 'Unauthorized' USING ERRCODE = '42501';\n  END IF;\n"
_l = between(SRC_LIST, f'  WITH u AS (\n    UPDATE public.cloud_computer_move_notices n', 'INTO v_move FROM u;\n').replace('cloud_computer_move_notices', 'org_ai_connection_notices').replace('v_move', 'v_rows')
FN['org_ai_connection_notice_gave_up_list'] = ("CREATE OR REPLACE FUNCTION public.org_ai_connection_notice_gave_up_list()\n"
    "RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$\nDECLARE\n  v_rows jsonb;\nBEGIN\n" + _REFUSE('list') + _l
    + "  RETURN v_rows;\nEND\n$fn$;\n" + grants(SIGS['org_ai_connection_notice_gave_up_list'], 'service_role'))
_a = between(SRC_ACK, '  UPDATE public.cloud_computer_move_notices n', '/*ACK:scope*/\n').replace('cloud_computer_move_notices', 'org_ai_connection_notices')
FN['org_ai_connection_notice_gave_up_ack'] = ("CREATE OR REPLACE FUNCTION public.org_ai_connection_notice_gave_up_ack(p_ids uuid[])\n"
    "RETURNS integer LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$\nDECLARE\n  v_n integer;\nBEGIN\n" + _REFUSE('ack')
    + "  IF p_ids IS NULL OR cardinality(p_ids) > 500 THEN   /*ACK:cap*/\n"
      "    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'org_ai_connection_notice_gave_up_ack: between 0 and 500 ids';\n  END IF;\n"
    + _a + "  GET DIAGNOSTICS v_n = ROW_COUNT;\n  RETURN v_n;\nEND\n$fn$;\n" + grants(SIGS['org_ai_connection_notice_gave_up_ack'], 'service_role'))
# the copy of who made the change goes when the notice is finished: sent, skipped, or given up and acknowledged
CLEAR_DONE = ''.join(f"         {c} = CASE WHEN p_status IN ('sent', 'queued', 'skipped') THEN NULL ELSE n.{c} END,   /*COPY:done*/\n" for c in ('changed_by_email', 'changed_by_name'))
FN['org_ai_connection_notice_done'] = edit(FN['org_ai_connection_notice_done'], "         lease_until = NULL,\n", "         lease_until = NULL,\n" + CLEAR_DONE)
CLEAR_ACK = ', changed_by_email = NULL, changed_by_name = NULL   /*COPY:acked*/'
FN['org_ai_connection_notice_gave_up_ack'] = edit(FN['org_ai_connection_notice_gave_up_ack'], 'SET alerted_at = now()\n', 'SET alerted_at = now()' + CLEAR_ACK + '\n')
assert list(FN) == list(SIGS)
assert not any('cloud_computer_move' in s or 'moved_at' in s for s in FN.values())

TRIGGER = (f'CREATE TRIGGER {TRG} AFTER INSERT ON {AUD}\n'
           '  FOR EACH ROW EXECUTE FUNCTION public._org_ai_connection_notice_on_change();\n')
FN_MD5 = {fn: md5(prosrc(s)) for fn, s in FN.items()}

# ------------------------------------------------------------------------------------------------ terms (name, condition)
body_ok = lambda sig, want: f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(sig)})) IS NOT DISTINCT FROM {lit(want)}"


def cols_ok(table, cols):
    want = ', '.join(f'({lit(c)}, {lit(t)})' for c, t in cols)
    return (f"NOT EXISTS (SELECT 1 FROM (VALUES {want}) w(c, t) WHERE NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a"
            f" WHERE a.attrelid = pg_catalog.to_regclass('{table}') AND a.attname = w.c AND NOT a.attisdropped AND (w.t = '' OR pg_catalog.format_type(a.atttypid, NULL) = w.t)))")


UUID, TS, BOOL = 'uuid', 'timestamp with time zone', 'boolean'   # '' below: the column exists, any type
READS = [('the history table carries who, when, before and after', cols_ok(AUD, [('id', UUID), ('organization_id', UUID), ('changed_by', UUID), ('enabled_before', BOOL), ('enabled_after', BOOL), ('changed_at', TS)])),
         ('the member columns', cols_ok('public.organization_members', [('organization_id', UUID), ('user_id', UUID), ('role', ''), ('license_status', '')])),
         ('the name columns', cols_ok('public.users', [('id', UUID), ('display_name', ''), ('first_name', ''), ('last_name', '')])),
         ('the account columns', cols_ok('auth.users', [('id', UUID), ('email', '')]))]
PRE_TERMS = ([(f'ledger {v} present', f"EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version = '{v}')") for v in (P1V, P2V)]
             + [
              (f'ledger has nothing at or above {V}', f"NOT EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version >= '{V}')")]
             + READS + [(f'{s} as read', body_ok(s, w)) for s, w in DEPS.items()]
             + [('no notice table yet', f"pg_catalog.to_regclass('{T}') IS NULL"),
                ('no function of this migration yet', "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname IN ("
                 + ', '.join(lit(f) for f in FN) + '))'),
                ('no trigger on the history table', f"NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgrelid = pg_catalog.to_regclass('{AUD}') AND NOT t.tgisinternal)")])


GRANTS = lambda acl, owner: ("(SELECT coalesce(string_agg(g.x, ',' ORDER BY g.x COLLATE \"C\"), '') FROM (SELECT (CASE WHEN z.grantee = 0 THEN 'PUBLIC' ELSE pg_catalog.pg_get_userbyid(z.grantee)::text END)"
                             f" || ':' || z.privilege_type AS x FROM pg_catalog.aclexplode({acl}) z WHERE z.grantee <> {owner}) g)")
CONFIG_MD5 = {fn: md5(','.join(sorted(c))) for fn, c in CONFIG.items()}


def fn_terms(fn, by_md5):
    """by_md5: the migration's own DO block pins the settings as it pins the bodies (lock-timeout-first-4263.test.ts lets no top-level statement
    name that setting); the standalone post-check names them"""
    sig, (secdef, roles) = SIGS[fn], MODES[fn]
    oid = f'pg_catalog.to_regprocedure({lit(sig)})'
    want = ', '.join(lit(r + ':EXECUTE') for r in roles)
    cfg = 'ARRAY[' + ', '.join(lit(c) for c in CONFIG[fn]) + ']'
    same = (f"(SELECT md5(string_agg(c, ',' ORDER BY c COLLATE \"C\")) FROM unnest(p.proconfig) c) = {lit(CONFIG_MD5[fn])}" if by_md5 else f'p.proconfig @> {cfg} AND p.proconfig <@ {cfg}')
    return [(f'{fn} body', body_ok(sig, FN_MD5[fn])),
            (f'{fn} owner mode config', f"(SELECT p.prosecdef = {str(secdef).lower()} AND p.provolatile = 'v' AND pg_catalog.pg_get_userbyid(p.proowner) = 'postgres'"
             f" AND {same} FROM pg_catalog.pg_proc p WHERE p.oid = {oid}) IS TRUE"),
            (f'{fn} exact grants', f"{oid} IS NOT NULL AND (SELECT coalesce(array_agg(g.x ORDER BY g.x COLLATE \"C\"), ARRAY[]::text[]) FROM (SELECT (CASE WHEN a.grantee = 0 THEN 'PUBLIC'"
             " ELSE pg_catalog.pg_get_userbyid(a.grantee)::text END) || ':' || a.privilege_type AS x FROM pg_catalog.pg_proc o"
             " CROSS JOIN LATERAL pg_catalog.aclexplode(coalesce(o.proacl, pg_catalog.acldefault('f', o.proowner))) a"
             f" WHERE o.oid = {oid} AND a.grantee <> o.proowner) g) = ARRAY[{want}]::text[]")]


_more = ([('notice table: row security, no policy, no API role',
                  "(SELECT c.relrowsecurity AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_policy p WHERE p.polrelid = c.oid)"
                  " AND NOT EXISTS (SELECT 1 FROM pg_catalog.aclexplode(coalesce(c.relacl, pg_catalog.acldefault('r', c.relowner))) a WHERE a.grantee <> c.relowner)"
                  f" FROM pg_catalog.pg_class c WHERE c.oid = pg_catalog.to_regclass('{T}')) IS TRUE"),
                 ('one notice per change and person', f"EXISTS (SELECT 1 FROM pg_catalog.pg_constraint c WHERE c.conrelid = pg_catalog.to_regclass('{T}') AND c.conname = 'org_ai_connection_notices_once' AND c.contype = 'u')"),
                 ('the trigger: after insert, each row, enabled, the only one',
                  f"(SELECT count(*) = 1 AND bool_and(t.tgname = '{TRG}' AND t.tgtype = 5 AND t.tgenabled = 'O' AND t.tgqual IS NULL"
                  f" AND t.tgfoid = pg_catalog.to_regprocedure('{SIGS['_org_ai_connection_notice_on_change']}'))"
                  f" FROM pg_catalog.pg_trigger t WHERE t.tgrelid = pg_catalog.to_regclass('{AUD}') AND NOT t.tgisinternal) IS TRUE")]
              + READS + [(f'{s} unchanged', body_ok(s, w)) for s, w in DEPS.items()])
POST_INSIDE, POST_TERMS = ([t for fn in FN for t in fn_terms(fn, by)] + _more for by in (True, False))
values = lambda terms: ',\n'.join(f'    ({lit(k)}, {c})' for k, c in terms)


def check_block(tag, terms, say):
    return (f"DO ${tag}$\nDECLARE bad text[];\nBEGIN\n  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n{values(terms)}\n  ) c(k, ok)\n"
            f"   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n    RAISE EXCEPTION '{say}: %', bad;\n  END IF;\nEND\n${tag}$;\n")


_s = lambda t: f'-- ============================================================================ {t}\n'
MIGRATION = f"""-- ============================================================================
-- Migration {V}: an e-mail notice for every change of the AI app connections switch (BACKLOG-4297)
-- (generated by {REL}/gen.py; do not hand-edit: `python3 -I {REL}/gen.py check`)
--
-- ADDS only. No existing function or column is changed; set_org_ai_connections stays as it is.
-- New table org_ai_connection_notices: one row per change and recipient, with its sending state. Row security on, no policy, no privilege
--   for PUBLIC or any API role, TRUNCATE included.
-- New trigger {TRG} on org_ai_connection_settings_audit (after insert, each row): queues the notices in the transaction
--   of the change. An error there is a WARNING: the change stays. A lock wait there ends after 1 second, as such an error. The next claim
--   queues what is missing (changes of the last 7 days).
-- Recipients, fixed when the row is queued: every active (member_status_grants_access) admin and it_admin of the brokerage, the person
--   who made the change included. A call that sets the value already in force is no change (never set = on) and queues nothing.
-- New, service_role only, each refusing any other caller inside: org_ai_connection_notice_claim, _done, _gave_up_list, _gave_up_ack:
--   the computer-move notices' texts (lease 5 minutes, _security_notice_backoff, _security_notice_giveup). The claim takes turns between
--   brokerages (each one's oldest due notice first) and also answers the new value, the brokerage's name and who made the change; besides the
--   notices, how many it had to queue itself and how many changes still have none.
-- Who made the change (account e-mail and name) is copied into the row when it is queued; later edits do not change it. Null when that
--   account no longer existed. Cleared when the notice is finished: sent, skipped, or given up and acknowledged. A notice whose recipient's account was deleted is skipped ('account_deleted').
-- New, no API role: _org_ai_connection_notice_queue, _org_ai_connection_notice_on_change.
-- Locks: lock_timeout 3s; SHARE ROW EXCLUSIVE on org_ai_connection_settings_audit until commit (changes of the switch wait). auth.users: no
--   foreign key and no lock that makes a sign-in wait.
-- Rollback: {REL}/rollback-{V}.sql
-- ============================================================================

SET LOCAL lock_timeout = '3s';

""" + (check_block('pre4297n', PRE_TERMS, f'MIGRATION {V} REFUSED, nothing changed') + '\n' + _s('table') + TABLE + '\n'
       + _s('who gets a notice (no API role)') + FN['_org_ai_connection_notice_queue'] + '\n' + FN['_org_ai_connection_notice_on_change'] + TRIGGER + '\n'
       + _s('email job (service_role; every check is inside)')
       + '\n'.join(FN[f] for f in FN if MODES[f][0]) + '\n' + _s('post-check') + check_block('post4297n', POST_INSIDE, f'POST-CHECK {V} FAILED'))
MIG_MD5 = md5(MIGRATION)
APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen.py; do not hand-edit) marker: pre4297n\n-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: the migration text unchanged, then its ledger row. Send this file as one call.\n\n"
         + MIGRATION + f"\nINSERT INTO {LEDGER} (version, name, statements)\nVALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

# ------------------------------------------------------------------------------------------------ rollback
ACK = 'keepr.rollback_4297n_ack_due_count'
RB_MISSING = "  IF v_due > 0 AND v_ack IS NULL THEN   /*RB:ack_missing*/\n"
RB_COMPARE = "  ELSIF v_ack IS NOT NULL AND v_ack IS DISTINCT FROM v_due::text THEN   /*RB:ack_compare*/\n"
RB_LOCK = f'LOCK TABLE {AUD}, {T} IN ACCESS EXCLUSIVE MODE;\n'
RB_PRE = ("DO $pre4297nrb$\nDECLARE bad text[] := '{}'; v text; r record; v_due bigint; v_ack text;\nBEGIN\n  FOR r IN SELECT * FROM (VALUES\n"
          + ',\n'.join(f"      ({lit(SIGS[f])}, {lit(FN_MD5[f])})" for f in FN) + ") x(fn, want) LOOP\n"
          "    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.fn));\n"
          "    IF v IS DISTINCT FROM r.want THEN\n      bad := bad || (r.fn || ' is ' || coalesce(v, 'missing') || ', expected ' || r.want);\n    END IF;\n  END LOOP;\n"
          f"  IF EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version > '{V}') THEN\n    bad := bad || 'a later version is in the ledger: roll it back first'::text;\n  END IF;\n"
          f"  v_due := (SELECT count(*) FROM {T} n WHERE n.status = 'due');\n  v_ack := nullif(pg_catalog.current_setting('{ACK}', true), '');\n"
          + RB_MISSING + f"    bad := bad || format('%s notice(s) not sent yet, none acknowledged: they would never be sent; {ACK} not set', v_due);\n"
          + RB_COMPARE + "    bad := bad || format('acknowledged %s notice(s) not sent, found %s', v_ack, v_due);\n  END IF;\n"
          f"  IF cardinality(bad) > 0 THEN\n    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;\n  END IF;\nEND\n$pre4297nrb$;\n")
RB_TERMS = [('the trigger, the table and the functions are gone', f"pg_catalog.to_regclass('{T}') IS NULL AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgrelid = pg_catalog.to_regclass('{AUD}') AND NOT t.tgisinternal)"
             " AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname IN (" + ', '.join(lit(f) for f in FN) + '))'),
            ('no ledger row', f"NOT EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version = '{V}')")]
ROLLBACK = (f"-- rollback-{V}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
            f"-- Drops everything {MIG} added, and its ledger row. The switch, its history and its functions are not touched. Changes send no\n"
            "-- e-mail from then on. The sending state of past notices is lost (email_delivery_log keeps what was sent).\n"
            "-- Refuses (nothing changed) while a function is not the one the migration wrote, a later version is in the ledger, or notices are\n"
            f"-- not sent yet and their exact number is not acknowledged. To acknowledge, send before the file, in the same call:  SET LOCAL {ACK} = '<n>';\n"
            "-- Locks: ACCESS EXCLUSIVE on the history table and the notice table until commit (a change of the switch waits).\n"
            "SET LOCAL lock_timeout = '3s';\n" + RB_LOCK + RB_PRE + f"\nDROP TRIGGER {TRG} ON {AUD};\n"
            + ''.join(f'DROP FUNCTION {SIGS[f]};\n' for f in reversed(list(FN))) + f"DROP TABLE {T};\nDELETE FROM {LEDGER} WHERE version = '{V}';\n\n"
            + check_block('post4297nrb', RB_TERMS, f'POST-CHECK ROLLBACK {V} FAILED'))


# ------------------------------------------------------------------------------------------------ read-only checks (raise when red)
def raising_read(name, what, terms, extra):
    label = name.upper()
    return (f"-- {name}-{V}.sql (generated by {REL}/gen.py; do not hand-edit). {what}\n"
            "-- One SELECT, writes nothing. All terms hold: one row, answer 'ok'. Otherwise it RAISES 22P02 with the red terms in the text.\n"
            f"WITH term(k, ok) AS (VALUES\n{values(terms)}),\nbad AS (SELECT t.k FROM term t WHERE t.ok IS NOT TRUE),\n"
            f"rep(v) AS (SELECT jsonb_build_object({extra}))\nSELECT CASE WHEN NOT EXISTS (SELECT 1 FROM bad) THEN 'ok'\n"
            f"            ELSE ('{label} {V} REFUSED: ' || (SELECT string_agg(b.k, ' | ' ORDER BY b.k COLLATE \"C\") FROM bad b) || ' || VALUES: ' || (SELECT r.v::text FROM rep r))::integer::text END AS answer,\n"
            "       (SELECT count(*) FROM term) AS terms_read, (SELECT r.v FROM rep r) AS reported;\n")


_REP = f"'ledger_max', (SELECT max(m.version) FROM {LEDGER} m), 'waiting_locks', (SELECT count(*) FROM pg_catalog.pg_locks l WHERE NOT l.granted), "
_FIRST = (f"FROM {AUD} a JOIN public.organization_members m ON m.organization_id = a.organization_id WHERE a.changed_at > now() - interval '7 days' AND {CHANGED}"
          " AND m.user_id IS NOT NULL AND m.role IN ('admin', 'it_admin') AND public.member_status_grants_access(m.license_status)")
PRECHECK = raising_read('precheck', "Run before the apply and before a sitting. Reported, not a term: changes_last_7_days are the changes of the switch the\n"
                        "-- first claim after a COMMITTED apply sends e-mails about: first_claim_emails e-mails to first_claim_people admins and IT admins.", PRE_TERMS,
                        _REP + f"'changes_last_7_days', (SELECT count(*) FROM {AUD} a WHERE a.changed_at > now() - interval '7 days' AND {CHANGED}),"
                        f" 'first_claim_emails', (SELECT count(*) {_FIRST}), 'first_claim_people', (SELECT count(DISTINCT m.user_id) {_FIRST})")
POSTCHECK = raising_read('postcheck', 'Run after the apply commits.', POST_TERMS + [(f'ledger {V} present', f"EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version = '{V}')")],
                         _REP + f"'notices', (SELECT count(*) FROM {T} n)")
FILES = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK, f'{REL}/precheck-{V}.sql': PRECHECK, f'{REL}/postcheck-{V}.sql': POSTCHECK}
