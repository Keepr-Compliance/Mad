"""BACKLOG-4305: the texts of migration 20270110100000, its rollback, its read-only pre- and post-check. Imported by gen.py.

The claim, done, give-up list and give-up acknowledgement follow the switch-change notices of 20270109100000 (lease, retry times and
give-up rule are the same helpers); the caller check of the action is the text of set_org_ai_connections (asserted below)."""
import hashlib
import os

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
REL = 'supabase/tests/backlog-4305'
V = '20270110100000'
NAME = 'backlog_4305_disconnect_org_ai_apps'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
SWV, NTV = '20270105100000', '20270109100000'     # the switch takes effect; its notices (apply order only: none of its objects is used)
EV, T = 'public.org_ai_disconnect_events', 'public.org_ai_disconnect_notices'
LOG, CONN, TOK, COD, REQ = (f'public.mcp_{x}' for x in ('call_log', 'connections', 'tokens', 'authorization_codes', 'authorization_requests'))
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
SETTER = stmt_of(rd('supabase/migrations/20270105100000_backlog_4297_ai_connections_enforce.sql'), 'set_org_ai_connections')
CALLER = """  IF v_uid IS NULL THEN
    RETURN jsonb_build_object('ok', false, 'error', 'not_signed_in');                             /*SET:signed_in*/
  END IF;
  IF public._mcp_impersonating(v_uid) IS NOT FALSE THEN                                         /*SET:support*/
    RETURN jsonb_build_object('ok', false, 'error', 'impersonating');
  END IF;
"""
MEMBER = """  IF NOT EXISTS (SELECT 1
                   FROM public.organization_members m
                   JOIN public.organizations o ON o.id = m.organization_id
                  WHERE m.organization_id = p_org                                                /*SET:org*/
                    AND m.user_id = v_uid                                                        /*SET:caller*/
                    AND m.role IN ('admin', 'it_admin')                                          /*SET:role*/
                    AND m.license_status = 'active'                                              /*SET:active*/
                    AND o.personal_owner_user_id IS NULL) THEN                                   /*SET:brokerage*/
    RETURN jsonb_build_object('ok', false, 'error', 'not_allowed');
  END IF;
"""
assert CALLER in SETTER and MEMBER in SETTER, "the caller check is no longer the switch's"

# ------------------------------------------------------------------------------------------------ what is there before
DEPS = {'public._mcp_bump(text,interval,integer)': '9a8047a8d2fdf6b0599afd58fdb20ecc',
        'public._mcp_impersonating(uuid)': '4acea2daf391be7e3d2e5d7cca11c069',
        'public.member_status_grants_access(text)': 'f9e7a2defaa0de6e96d4feee43527c3c',
        'public._security_notice_backoff(integer)': '58e1777e6bb811f60172633679fc96e7',
        'public._security_notice_giveup()': 'a3e4486e55c4dadf3fba2ef37c41a259'}
EVENTS = ['call', 'refresh_reuse', 'code_replay', 'code_replay_refused', 'code_rejected', 'disconnect', 'disconnect_all', 'cloud_off', 'reconnect_replaced']
NEW_EVENT = 'org_disconnect'
NEW_EVENTS = [NEW_EVENT, 'removed_from_org', 'deactivated_in_org']      # the last two: allowed, written by nothing here
ALL_EVENTS = EVENTS + NEW_EVENTS
KINDS = ['everyone', 'member_removed', 'member_deactivated']
CK = 'mcp_call_log_event_check'
ck_def = lambda ev: 'CHECK ((event = ANY (ARRAY[' + ', '.join(f"'{e}'::text" for e in ev) + '])))'
swap = lambda ev: (f'ALTER TABLE {LOG} DROP CONSTRAINT {CK};\nALTER TABLE {LOG} ADD CONSTRAINT {CK}\n  CHECK (event IN (' + ', '.join(lit(e) for e in ev) + '));\n')

# ------------------------------------------------------------------------------------------------ tables
TABLES = f"""CREATE TABLE {EV} (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id   uuid NOT NULL REFERENCES public.organizations (id) ON DELETE CASCADE,
  kind              text NOT NULL DEFAULT 'everyone',
  done_by           uuid NULL,
  done_at           timestamptz NOT NULL DEFAULT now(),
  connections_ended integer NOT NULL CHECK (connections_ended >= 0),
  people_affected   integer NOT NULL CHECK (people_affected >= 0),
  affected          uuid[] NOT NULL,
  CONSTRAINT org_ai_disconnect_events_kind CHECK (kind IN ('everyone', 'member_removed', 'member_deactivated')),
  CONSTRAINT org_ai_disconnect_events_by CHECK (done_by IS NOT NULL OR kind <> 'everyone'),
  CONSTRAINT org_ai_disconnect_events_counts CHECK (people_affected <= connections_ended AND (people_affected = 0) = (connections_ended = 0)),
  CONSTRAINT org_ai_disconnect_events_list CHECK (cardinality(affected) = people_affected OR cardinality(affected) = 0)
);
CREATE INDEX org_ai_disconnect_events_org_idx ON {EV} (organization_id, done_at);
ALTER TABLE {EV} ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE {EV} FROM PUBLIC, anon, authenticated, service_role;
REVOKE TRUNCATE ON TABLE {EV} FROM anon, authenticated;

CREATE TABLE {T} (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  event_id         uuid NOT NULL REFERENCES {EV} (id) ON DELETE CASCADE,
  user_id          uuid NOT NULL,
  is_admin         boolean NOT NULL,
  lost_apps        boolean NOT NULL,
  done_at          timestamptz NOT NULL,
  done_by_email    text NULL,
  done_by_name     text NULL,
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
  CONSTRAINT org_ai_disconnect_notices_once UNIQUE (event_id, user_id),
  CONSTRAINT org_ai_disconnect_notices_who CHECK (is_admin OR (lost_apps AND done_by_email IS NULL AND done_by_name IS NULL))
);
CREATE INDEX org_ai_disconnect_notices_due_idx ON {T} (done_at) WHERE status = 'due';
CREATE INDEX org_ai_disconnect_notices_user_idx ON {T} (user_id);
ALTER TABLE {T} ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE {T} FROM PUBLIC, anon, authenticated, service_role;
REVOKE TRUNCATE ON TABLE {T} FROM anon, authenticated;
"""


def grants(sig, *roles):
    return (f'REVOKE ALL ON FUNCTION {sig} FROM PUBLIC, anon, authenticated, service_role;\n'
            + ''.join(f'GRANT EXECUTE ON FUNCTION {sig} TO {r};\n' for r in roles))


F, Q, C = 'disconnect_org_ai_apps', '_org_ai_disconnect_notice_queue', 'org_ai_disconnect_notice_claim'
D, L, A = 'org_ai_disconnect_notice_done', 'org_ai_disconnect_notice_gave_up_list', 'org_ai_disconnect_notice_gave_up_ack'
SIGS = {Q: f'public.{Q}(uuid)', F: f'public.{F}(uuid)', C: f'public.{C}(integer)', D: f'public.{D}(uuid,integer,text,text)', L: f'public.{L}()', A: f'public.{A}(uuid[])'}
MODES = {Q: (False, ()), F: (True, ('authenticated',)), **{x: (True, ('service_role',)) for x in (C, D, L, A)}}     # SECURITY DEFINER, who may execute
TRIES, STOP_S, LOCK_MS, NOTE_MS, PER_HOUR = 3, 5, 2000, 1000, 10
FN = {}
ADMIN = "m.role IN ('admin', 'it_admin') AND public.member_status_grants_access(m.license_status)"

FN[Q] = f"""CREATE OR REPLACE FUNCTION public.{Q}(p_event uuid)
RETURNS integer LANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path = '' AS $fn$
DECLARE
  v_n integer;
BEGIN
  INSERT INTO {T} (event_id, user_id, is_admin, lost_apps, done_at, done_by_email, done_by_name)
  SELECT v.id, w.user_id, w.is_admin, w.lost_apps, v.done_at,
         CASE WHEN w.is_admin THEN acc.email END,   /*BY:address*/
         CASE WHEN w.is_admin THEN left(coalesce(nullif(btrim(p.display_name), ''), nullif(btrim(coalesce(p.first_name, '') || ' ' || coalesce(p.last_name, '')), '')), 200) END   /*BY:name*/
    FROM {EV} v
    CROSS JOIN LATERAL (
      SELECT z.user_id, bool_or(z.is_admin) AS is_admin, bool_or(z.lost) AS lost_apps
        FROM (SELECT m.user_id, true AS is_admin, false AS lost
                FROM public.organization_members m
               WHERE m.organization_id = v.organization_id AND m.user_id IS NOT NULL
                 AND {ADMIN}   /*TO:admins*/
              UNION ALL
              SELECT x.user_id, false, true FROM unnest(v.affected) x(user_id)   /*TO:lost*/
             ) z
       GROUP BY z.user_id) w
    LEFT JOIN auth.users acc ON acc.id = v.done_by
    LEFT JOIN public.users p ON p.id = v.done_by
   WHERE v.id = p_event
     AND v.kind = 'everyone'   /*TO:kind*/
  ON CONFLICT (event_id, user_id) DO NOTHING;   /*TO:once*/
  GET DIAGNOSTICS v_n = ROW_COUNT;
  RETURN v_n;
END
$fn$;
""" + grants(SIGS[Q])

S_ORG = "      PERFORM 1 FROM public.organizations o WHERE o.id = p_org FOR KEY SHARE;   /*LOCK:brokerage*/\n"
MEMBERS_Q = """  v_members := ARRAY(SELECT DISTINCT m.user_id FROM public.organization_members m
                      WHERE m.organization_id = p_org AND m.user_id IS NOT NULL ORDER BY m.user_id);   /*MEMBERS:all*/
"""
S_REQ = f"      DELETE FROM {REQ} r WHERE r.claimed_by = ANY (v_members);   /*END:requests*/\n"
S_COD = f"""      PERFORM 1 FROM {COD} k
        WHERE k.connection_id IN (SELECT c.id FROM {CONN} c WHERE c.user_id = ANY (v_members))
        ORDER BY k.used_at IS NOT NULL, k.code_sha256 FOR UPDATE;   /*LOCK:codes*/
"""
S_TOK = f"""      PERFORM 1 FROM {TOK} t
        WHERE t.connection_id IN (SELECT c.id FROM {CONN} c WHERE c.user_id = ANY (v_members))
        ORDER BY (t.kind = 'refresh' AND t.used_at IS NULL AND t.expires_at > now()) DESC, t.token_sha256 FOR UPDATE;   /*LOCK:tokens*/
"""
S_CON = f"""      PERFORM 1 FROM {CONN} c WHERE c.user_id = ANY (v_members) ORDER BY c.id FOR UPDATE;   /*LOCK:connections*/
"""
S_END = f"""      WITH gone AS (
        DELETE FROM {CONN} c WHERE c.user_id = ANY (v_members) RETURNING c.user_id, c.status),   /*END:connections*/
      logged AS (
        INSERT INTO {LOG} (user_id, event, outcome, ended_at, rows_returned)
        SELECT g.user_id, '{NEW_EVENT}', 'ok', now(), count(*) FROM gone g GROUP BY g.user_id)   /*END:log*/
      SELECT count(*) FILTER (WHERE g.status = 'active'),
             coalesce(array_agg(DISTINCT g.user_id ORDER BY g.user_id) FILTER (WHERE g.status = 'active'), ARRAY[]::uuid[])
        INTO v_ended, v_lost
        FROM gone g;   /*END:count*/
"""
S_EVT = f"""      INSERT INTO {EV} (organization_id, done_by, connections_ended, people_affected, affected)
      VALUES (p_org, v_uid, v_ended, cardinality(v_lost), v_lost)   /*END:event*/
      RETURNING id INTO v_event;
"""
S_BUMP = f"""      v_bump := public._mcp_bump('org_disconnect:' || p_org::text, interval '1 hour', {PER_HOUR});   /*BOUND:hour*/
      IF v_bump = 'rate_limited' THEN
        PERFORM set_config('lock_timeout', v_lt, true);
        RETURN jsonb_build_object('ok', false, 'error', 'rate_limited');
      ELSIF v_bump IS DISTINCT FROM 'ok' THEN
        RAISE EXCEPTION USING ERRCODE = 'lock_not_available', MESSAGE = 'another call holds the counter';
      END IF;
"""
RETRY = f"""    EXCEPTION WHEN lock_not_available OR deadlock_detected THEN   /*RETRY:codes*/
      -- this try is undone, its place in the bound and its lock limit included
      IF v_try >= {TRIES} OR clock_timestamp() - v_t0 >= interval '{STOP_S} seconds' THEN   /*RETRY:stop*/
        RETURN jsonb_build_object('ok', false, 'error', 'busy');
      END IF;
"""
NOTE = f"""  BEGIN
    PERFORM set_config('lock_timeout', '{NOTE_MS}ms', true);   /*NOTE:limit*/
    PERFORM public.{Q}(v_event);   /*NOTE:queue*/
"""
NOTE_X = """  EXCEPTION WHEN query_canceled OR OTHERS THEN   /*NOTE:keep*/
    RAISE WARNING 'org_ai_disconnect_notices: not queued with the event (% %), the claim queues it', SQLSTATE, left(SQLERRM, 200);
"""
FN[F] = f"""CREATE OR REPLACE FUNCTION public.{F}(p_org uuid)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$
DECLARE
  v_uid uuid := auth.uid();
  v_t0 timestamptz := clock_timestamp();
  v_lt text := current_setting('lock_timeout');
  v_members uuid[];
  v_try integer := 0;
  v_bump text;
  v_ended integer;
  v_lost uuid[];
  v_event uuid;
BEGIN
{CALLER}  IF p_org IS NULL THEN
    RETURN jsonb_build_object('ok', false, 'error', 'invalid_input');
  END IF;
  -- the switch's member check, byte for byte. The plan, the switch and mcp_settings.enabled are not asked: ending access always works
{MEMBER}  -- everyone with an account, any role, any licence status; read once, before the first try
{MEMBERS_Q}  -- all or nothing: requests, codes, tokens, connections, the log rows and the event row. A busy row undoes the whole try
  LOOP
    v_try := v_try + 1;
    BEGIN
      PERFORM set_config('lock_timeout', '{LOCK_MS}ms', true);   /*LOCK:limit*/
{S_BUMP}      -- the brokerage's row before anybody's connections: removing an active admin holds it first too (_guard_last_admin)
{S_ORG}      -- then the order of approve (request, connection), exchange (code, connection, tokens) and refresh (token, connection). The rows those
      -- calls hold first come first here too: the unused code, the live refresh token
{S_REQ}{S_COD}{S_TOK}{S_CON}{S_END}{S_EVT}      EXIT;
{RETRY}    END;
  END LOOP;
  -- the notices last, on their own: an error here is a warning, the disconnect stays, and the next claim queues them from the event row
{NOTE}{NOTE_X}  END;
  PERFORM set_config('lock_timeout', v_lt, true);
  RETURN jsonb_build_object('ok', true, 'disconnected', v_ended, 'people', cardinality(v_lost));   /*KEYS:answer*/
END
$fn$;
""" + grants(SIGS[F], 'authenticated')

_refuse = lambda k: f"  IF auth.role() IS DISTINCT FROM 'service_role' THEN   /*CALLER:{k}*/\n    RAISE EXCEPTION 'Unauthorized' USING ERRCODE = '42501';\n  END IF;\n"
WINDOW = "v.done_at > now() - interval '7 days'"
NONE_YET = f"NOT EXISTS (SELECT 1 FROM {T} n WHERE n.event_id = v.id)"
LEASE = lambda k: f"(x.lease_until IS NULL OR x.lease_until <= now() + interval '1 minute')   /*LEASE:{k}*/"
CLEAR_SKIP = ', done_by_email = NULL, done_by_name = NULL'
DELETED = f"""  -- the recipient's account was deleted since: nobody to write to, and nothing to alert about
  UPDATE {T} n
     SET status = 'skipped', last_error = 'account_deleted', lease_until = NULL{CLEAR_SKIP}   /*DELETED:skip*/
   WHERE n.id IN (SELECT x.id FROM {T} x
                   WHERE x.status = 'due'
                     AND {LEASE('deleted')}
                     AND NOT EXISTS (SELECT 1 FROM auth.users acc WHERE acc.id = x.user_id)
                   ORDER BY x.id LIMIT 500 FOR UPDATE SKIP LOCKED);
"""
# the ids are for the backstop (7 days) and for looking into a use; the event row and its numbers stay
FORGET = f"""  -- after 90 days an event forgets whose connections ended; who did it, when and the two numbers stay
  UPDATE {EV} v
     SET affected = ARRAY[]::uuid[]
   WHERE v.id IN (SELECT y.id FROM {EV} y
                   WHERE y.done_at < now() - interval '90 days' AND cardinality(y.affected) > 0   /*KEEP:people*/
                   ORDER BY y.id LIMIT 500 FOR UPDATE SKIP LOCKED);
"""
DUE = lambda k: f"""WHERE x.status = 'due'
       AND {LEASE(k)}
       AND (x.next_attempt_at IS NULL OR x.next_attempt_at <= now() + interval '1 minute')   /*DUE:{k}*/
"""
LATE = f"      v_late := v_late + public.{Q}(v_event);   /*BACKSTOP:queue*/\n"
RETURN = "  RETURN jsonb_build_object('notices', v_rows, 'backstop_queued', v_late, 'events_without_notices', v_missing);   /*KEYS:claim*/\n"
TURN = 'PARTITION BY v.organization_id ORDER BY x.is_admin DESC, x.done_at, x.id'
PICK = 'ORDER BY r.turn, x.done_at, x.id'
FINAL = 'ORDER BY u.turn, u.done_at, u.id'
FN[C] = f"""CREATE OR REPLACE FUNCTION public.{C}(p_limit integer)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$
DECLARE
  v_rows jsonb;
  v_after interval;
  v_min integer;
  v_event uuid;
  v_late integer := 0;
  v_missing integer;
BEGIN
{_refuse('claim')}  -- an event of 'everyone' whose notices could not be written with it: queue them now, from the people stored on it. One event per block, so one
  -- failure never stops the rest (each brokerage's oldest first, then each one's second)
  FOR v_event IN SELECT q.id
                   FROM (SELECT v.id, v.done_at, row_number() OVER (PARTITION BY v.organization_id ORDER BY v.done_at, v.id) AS turn
                           FROM {EV} v
                          WHERE {WINDOW}   /*BACKSTOP:window*/
                            AND v.kind = 'everyone'   /*BACKSTOP:kind*/
                            AND {NONE_YET}) q
                  ORDER BY q.turn, q.done_at, q.id LIMIT 100 LOOP
    BEGIN
{LATE}    EXCEPTION WHEN OTHERS THEN
      RAISE WARNING 'org_ai_disconnect_notices: still not queued (% %)', SQLSTATE, left(SQLERRM, 200);
    END;
  END LOOP;
  -- events of 'everyone' that still have no notice although there is somebody to tell: the sender reports a number above 0
  SELECT count(*) INTO v_missing
    FROM {EV} v
   WHERE {WINDOW}
     AND {NONE_YET}
     AND v.kind = 'everyone'   /*GAP:kind*/
     AND (cardinality(v.affected) > 0
          OR EXISTS (SELECT 1 FROM public.organization_members m
                      WHERE m.organization_id = v.organization_id AND m.user_id IS NOT NULL AND {ADMIN}));   /*GAP:missing*/
{DELETED}  SELECT g.give_up_after, g.give_up_min_claims INTO v_after, v_min FROM public._security_notice_giveup() g;
  -- give up: due, lease free, first claimed at least v_after ago AND claimed at least v_min times
  UPDATE {T} n
     SET status = 'failed', last_error = coalesce(n.last_error, 'attempts'), lease_until = NULL
   WHERE n.id IN (SELECT x.id FROM {T} x
                   WHERE x.status = 'due'
                     AND {LEASE('giveup')}
                     AND x.first_attempt_at <= now() - v_after   /*GIVEUP:time*/
                     AND x.attempts >= v_min   /*GIVEUP:count*/
                   ORDER BY x.id LIMIT 500 FOR UPDATE SKIP LOCKED);
  -- retention: finished rows after 30 days; a given-up row only once its alert is acknowledged, after 90 days. The event row stays
  DELETE FROM {T} n
   WHERE n.id IN (SELECT x.id FROM {T} x
                   WHERE (x.status IN ('sent', 'queued', 'skipped') AND x.done_at < now() - interval '30 days')   /*KEEP:finished*/
                      OR (x.status = 'failed' AND x.alerted_at IS NOT NULL AND x.done_at < now() - interval '90 days')   /*KEEP:failed*/
                   ORDER BY x.id LIMIT 500 FOR UPDATE SKIP LOCKED);
{FORGET}  -- brokerages take turns; within a brokerage its admins first, then the older event
  WITH r AS (
    SELECT x.id, row_number() OVER ({TURN}) AS turn   /*FAIR:turn*/
      FROM {T} x
      JOIN {EV} v ON v.id = x.event_id
     {DUE('ranked')}  ),
  c AS (
    SELECT x.id, r.turn
      FROM {T} x
      JOIN r ON r.id = x.id
     {DUE('free')}     {PICK}   /*FAIR:claim*/
     LIMIT least(greatest(coalesce(p_limit, 0), 0), 50)   /*CAP:limit*/
     FOR UPDATE OF x SKIP LOCKED),
  u AS (
    UPDATE {T} n
       SET attempts = n.attempts + 1, lease_until = now() + interval '5 minutes',
           first_attempt_at = coalesce(n.first_attempt_at, now()),   /*FIRST:keep*/
           next_attempt_at = now() + public._security_notice_backoff(n.attempts + 1)   /*NEXT:claim*/
      FROM c
     WHERE n.id = c.id
    RETURNING n.id, n.user_id, n.event_id, n.is_admin, n.lost_apps, n.done_at, n.done_by_email, n.done_by_name, n.attempts, c.turn)
  SELECT coalesce(jsonb_agg(jsonb_build_object('id', u.id, 'user_id', u.user_id, 'done_at', u.done_at, 'attempts', u.attempts,
                                               'is_admin', u.is_admin, 'lost_apps', u.lost_apps,
                                               'connections_ended', v.connections_ended, 'people_affected', v.people_affected,
                                               'connections_on', coalesce(s.connections_enabled, true),   /*SAYS:switch*/
                                               'organization_name', o.name,
                                               'done_by', CASE WHEN u.done_by_email IS NULL AND u.done_by_name IS NULL THEN NULL ELSE
                                                 jsonb_build_object('email', u.done_by_email, 'name', u.done_by_name) END)
                            {FINAL}), '[]'::jsonb)   /*FAIR:answer*/
    INTO v_rows
    FROM u
    JOIN {EV} v ON v.id = u.event_id
    JOIN public.organizations o ON o.id = v.organization_id
    LEFT JOIN public.org_ai_connection_settings s ON s.organization_id = v.organization_id;
{RETURN}END
$fn$;
""" + grants(SIGS[C], 'service_role')

CLEAR_DONE = ''.join(f"         {c} = CASE WHEN p_status IN ('sent', 'queued', 'skipped') THEN NULL ELSE n.{c} END,   /*COPY:done*/\n" for c in ('done_by_email', 'done_by_name'))
FN[D] = f"""CREATE OR REPLACE FUNCTION public.{D}(p_id uuid, p_attempts integer, p_status text, p_error text)
RETURNS boolean LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$
DECLARE
  v_n integer;
BEGIN
{_refuse('done')}  IF (p_status IN ('due', 'sent', 'queued', 'failed', 'skipped')) IS NOT TRUE THEN
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = '{D}: unknown status';
  END IF;
  UPDATE {T} n
     SET status = p_status,
         last_error = left(p_error, 40),
         lease_until = NULL,
{CLEAR_DONE}         sent_at = CASE WHEN p_status IN ('sent', 'queued') THEN now() ELSE n.sent_at END
   WHERE n.id = p_id
     AND n.attempts = p_attempts
     AND n.status = 'due';
  GET DIAGNOSTICS v_n = ROW_COUNT;
  RETURN v_n = 1;
END
$fn$;
""" + grants(SIGS[D], 'service_role')

_offer = lambda x, k: (f"({x}.alert_tried_at IS NULL OR {x}.alert_tried_at <= now() - CASE WHEN now() - {x}.gave_up_at < interval '24 hours'\n"
                       f"                                                                          THEN interval '1 hour' ELSE interval '24 hours' END)   /*OFFER:{k}*/")
FN[L] = f"""CREATE OR REPLACE FUNCTION public.{L}()
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$
DECLARE
  v_rows jsonb;
BEGIN
{_refuse('list')}  WITH u AS (
    UPDATE {T} n
       SET gave_up_at = coalesce(n.gave_up_at, now()),   /*GAVEUP:write*/
           alert_tried_at = now()   /*TRIED:write*/
     WHERE n.id IN (SELECT x.id FROM {T} x
                     WHERE x.status = 'failed' AND x.alerted_at IS NULL
                       AND {_offer('x', 'inner')}
                     ORDER BY x.id LIMIT 500 FOR UPDATE SKIP LOCKED)   /*OFFER:skip*/
       AND n.status = 'failed' AND n.alerted_at IS NULL
                       AND {_offer('n', 'outer')}
    RETURNING n.id, coalesce(n.last_error, 'attempts') AS code)
  SELECT coalesce(jsonb_agg(jsonb_build_object('id', u.id, 'code', u.code) ORDER BY u.id), '[]'::jsonb) INTO v_rows FROM u;
  RETURN v_rows;
END
$fn$;
""" + grants(SIGS[L], 'service_role')

CLEAR_ACK = ', done_by_email = NULL, done_by_name = NULL   /*COPY:acked*/'
FN[A] = f"""CREATE OR REPLACE FUNCTION public.{A}(p_ids uuid[])
RETURNS integer LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$
DECLARE
  v_n integer;
BEGIN
{_refuse('ack')}  IF p_ids IS NULL OR cardinality(p_ids) > 500 THEN   /*ACK:cap*/
    RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = '{A}: between 0 and 500 ids';
  END IF;
  UPDATE {T} n SET alerted_at = now(){CLEAR_ACK}
   WHERE n.id = ANY (p_ids) AND n.status = 'failed' AND n.alerted_at IS NULL;   /*ACK:scope*/
  GET DIAGNOSTICS v_n = ROW_COUNT;
  RETURN v_n;
END
$fn$;
""" + grants(SIGS[A], 'service_role')
FN = {f: FN[f] for f in SIGS}
FN_MD5 = {fn: md5(prosrc(s)) for fn, s in FN.items()}

# ------------------------------------------------------------------------------------------------ terms (name, condition)
body_ok = lambda sig, want: f"(SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure({lit(sig)})) IS NOT DISTINCT FROM {lit(want)}"


def cols_ok(table, cols):
    want = ', '.join(f'({lit(c)}, {lit(t)})' for c, t in cols)
    return (f"NOT EXISTS (SELECT 1 FROM (VALUES {want}) w(c, t) WHERE NOT EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a"
            f" WHERE a.attrelid = pg_catalog.to_regclass('{table}') AND a.attname = w.c AND NOT a.attisdropped AND (w.t = '' OR pg_catalog.format_type(a.atttypid, NULL) = w.t)))")


UUID, TS, BOOL, BYT = 'uuid', 'timestamp with time zone', 'boolean', 'bytea'     # '' below: the column exists, any type
READS = [('the request columns', cols_ok(REQ, [('claimed_by', UUID)])), ('the code columns', cols_ok(COD, [('code_sha256', BYT), ('connection_id', UUID), ('used_at', TS)])),
         ('the token columns', cols_ok(TOK, [('token_sha256', BYT), ('connection_id', UUID), ('kind', 'text'), ('used_at', TS), ('expires_at', TS)])),
         ('the connection columns', cols_ok(CONN, [('id', UUID), ('user_id', UUID), ('status', 'text')])),
         ('the log columns', cols_ok(LOG, [('user_id', UUID), ('event', 'text'), ('outcome', 'text'), ('ended_at', TS), ('rows_returned', 'integer')])),
         ('the switch columns', cols_ok('public.org_ai_connection_settings', [('organization_id', UUID), ('connections_enabled', BOOL)])),
         ('the member columns', cols_ok('public.organization_members', [('organization_id', UUID), ('user_id', UUID), ('role', ''), ('license_status', '')])),
         ('the name columns', cols_ok('public.users', [('id', UUID), ('display_name', ''), ('first_name', ''), ('last_name', '')])),
         ('the account columns', cols_ok('auth.users', [('id', UUID), ('email', '')])),
         ('ending a connection ends its codes and tokens, and nothing else refers to one',
          f"(SELECT coalesce(string_agg(k.conrelid::regclass::text || ' ' || k.confdeltype::text, ',' ORDER BY k.conrelid::regclass::text COLLATE \"C\"), '') FROM pg_catalog.pg_constraint k"
          f" WHERE k.contype = 'f' AND k.confrelid = pg_catalog.to_regclass('{CONN}')) IN ('mcp_authorization_codes c,mcp_tokens c', 'public.mcp_authorization_codes c,public.mcp_tokens c')")]
event_check = lambda ev: (f"(SELECT count(*) = 1 AND bool_and(k.convalidated AND pg_catalog.pg_get_constraintdef(k.oid) = {lit(ck_def(ev))}) FROM pg_catalog.pg_constraint k"
                          f" WHERE k.conrelid = pg_catalog.to_regclass('{LOG}') AND k.conname = '{CK}' AND k.contype = 'c')")
PRE_TERMS = ([(f'ledger {v} present', f"EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version = '{v}')") for v in (SWV, NTV)]
             + [(f'ledger has nothing at or above {V}', f"NOT EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version >= '{V}')")]
             + READS + [(f'{s} as read', body_ok(s, w)) for s, w in DEPS.items()]
             + [('the log accepts the nine events as read', event_check(EVENTS)),
                ('no table of this migration yet', f"pg_catalog.to_regclass('{EV}') IS NULL AND pg_catalog.to_regclass('{T}') IS NULL"),
                ('no function of this migration yet', "NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname IN ("
                 + ', '.join(lit(f) for f in FN) + '))')])

GRANTS = lambda acl, owner: ("(SELECT coalesce(string_agg(g.x, ',' ORDER BY g.x COLLATE \"C\"), '') FROM (SELECT (CASE WHEN z.grantee = 0 THEN 'PUBLIC' ELSE pg_catalog.pg_get_userbyid(z.grantee)::text END)"
                             f" || ':' || z.privilege_type AS x FROM pg_catalog.aclexplode({acl}) z WHERE z.grantee <> {owner}) g)")


def fn_terms(fn):
    sig, (secdef, roles) = SIGS[fn], MODES[fn]
    oid = f'pg_catalog.to_regprocedure({lit(sig)})'
    want = ', '.join(lit(r + ':EXECUTE') for r in roles)
    return [(f'{fn} body', body_ok(sig, FN_MD5[fn])),
            (f'{fn} owner mode config', f"(SELECT p.prosecdef = {str(secdef).lower()} AND p.provolatile = 'v' AND pg_catalog.pg_get_userbyid(p.proowner) = 'postgres'"
             f" AND p.proconfig = ARRAY['search_path=\"\"'] FROM pg_catalog.pg_proc p WHERE p.oid = {oid}) IS TRUE"),
            (f'{fn} exact grants', f"{oid} IS NOT NULL AND (SELECT coalesce(array_agg(g.x ORDER BY g.x COLLATE \"C\"), ARRAY[]::text[]) FROM (SELECT (CASE WHEN a.grantee = 0 THEN 'PUBLIC'"
             " ELSE pg_catalog.pg_get_userbyid(a.grantee)::text END) || ':' || a.privilege_type AS x FROM pg_catalog.pg_proc o"
             " CROSS JOIN LATERAL pg_catalog.aclexplode(coalesce(o.proacl, pg_catalog.acldefault('f', o.proowner))) a"
             f" WHERE o.oid = {oid} AND a.grantee <> o.proowner) g) = ARRAY[{want}]::text[]")]


# the CHECKs of the event table as PostgreSQL gives them back
EV_CHECKS = {'org_ai_disconnect_events_by': "CHECK (((done_by IS NOT NULL) OR (kind <> 'everyone'::text)))",
             'org_ai_disconnect_events_connections_ended_check': 'CHECK ((connections_ended >= 0))',
             'org_ai_disconnect_events_counts': 'CHECK (((people_affected <= connections_ended) AND ((people_affected = 0) = (connections_ended = 0))))',
             'org_ai_disconnect_events_kind': 'CHECK ((kind = ANY (ARRAY[' + ', '.join(f"'{k}'::text" for k in KINDS) + '])))',
             'org_ai_disconnect_events_list': 'CHECK (((cardinality(affected) = people_affected) OR (cardinality(affected) = 0)))',
             'org_ai_disconnect_events_people_affected_check': 'CHECK ((people_affected >= 0))'}
checks_text = lambda c: '; '.join(f'{k} {v}' for k, v in sorted(c.items()))
CHECKS_NOW = (f"(SELECT coalesce(string_agg(k.conname::text || ' ' || pg_catalog.pg_get_constraintdef(k.oid), '; ' ORDER BY k.conname::text COLLATE \"C\"), '') FROM pg_catalog.pg_constraint k"
              f" WHERE k.conrelid = pg_catalog.to_regclass('{EV}') AND k.contype = 'c')")
closed = lambda t: ("(SELECT c.relrowsecurity AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_policy p WHERE p.polrelid = c.oid)"
                    " AND NOT EXISTS (SELECT 1 FROM pg_catalog.aclexplode(coalesce(c.relacl, pg_catalog.acldefault('r', c.relowner))) a WHERE a.grantee <> c.relowner)"
                    f" FROM pg_catalog.pg_class c WHERE c.oid = pg_catalog.to_regclass('{t}')) IS TRUE")
POST_TERMS = ([t for fn in FN for t in fn_terms(fn)]
              + [(f'{t[7:]}: row security, no policy, no API role', closed(t)) for t in (EV, T)]
              + [('one notice per event and person', f"EXISTS (SELECT 1 FROM pg_catalog.pg_constraint c WHERE c.conrelid = pg_catalog.to_regclass('{T}') AND c.conname = 'org_ai_disconnect_notices_once' AND c.contype = 'u')"),
                 ('the rules of an event row', f'{CHECKS_NOW} = {lit(checks_text(EV_CHECKS))}'),
                 ('the log accepts the twelve events', event_check(ALL_EVENTS))]
              + READS + [(f'{s} unchanged', body_ok(s, w)) for s, w in DEPS.items()])
values = lambda terms: ',\n'.join(f'    ({lit(k)}, {c})' for k, c in terms)


def check_block(tag, terms, say):
    return (f"DO ${tag}$\nDECLARE bad text[];\nBEGIN\n  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n{values(terms)}\n  ) c(k, ok)\n"
            f"   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n    RAISE EXCEPTION '{say}: %', bad;\n  END IF;\nEND\n${tag}$;\n")


_s = lambda t: f'-- ============================================================================ {t}\n'
MIGRATION = f"""-- ============================================================================
-- Migration {V}: an admin or IT admin ends every AI app connection of the brokerage at once (BACKLOG-4305)
-- (generated by {REL}/gen.py; do not hand-edit: `python3 -I {REL}/gen.py check`)
--
-- New: {F}(p_org), EXECUTE authenticated only, SECURITY DEFINER; the caller is checked inside (the switch's own check: signed in,
--   no support session, an active admin or IT admin of that brokerage). Works whatever the plan, the switch or mcp_settings.enabled say, and changes
--   none of them. Answers exactly {{ok, disconnected, people}} or {{ok, error}}: not_signed_in, impersonating, invalid_input, not_allowed, rate_limited, busy.
-- Ends, for everyone in the brokerage who has an account, whatever the role or licence status: claimed authorization requests, codes, tokens and
--   connections (pending ones too). People connect and approve again. Connections are per account, so a person's use for their own deals ends as well.
-- Order of the locks: the counter, the brokerage's row (FOR KEY SHARE: only a delete of the brokerage or a FOR UPDATE on it waits), requests, codes,
--   tokens, connections.
-- All or nothing: the four deletes, one mcp_call_log row per person (new event '{NEW_EVENT}') and the event row. A row another call holds for longer
--   than {LOCK_MS // 1000} seconds, or a deadlock, undoes the try; at most {TRIES} tries, none started after {STOP_S} seconds; then 'busy' and nothing changed. At most {PER_HOUR} uses an hour per brokerage.
-- New table org_ai_disconnect_events. Kept: who, when, how many active connections ended and of how many people. For 90 days also whose (ids only); then
--   the claim empties that list. kind says what happened: 'everyone' (this action, the default; done_by is never empty). 'member_removed' and
--   'member_deactivated' are written by a later migration (BACKLOG-4306), by nothing here; done_by may be empty for them, and nobody is told of them.
-- New table org_ai_disconnect_notices: one row per event of 'everyone' and person, with its sending state: every active admin and IT admin, and
--   everybody who lost an active connection. The other two kinds have no notices, and are never counted as events without them.
--   Queued last; an error there is a WARNING and the disconnect stays. The next claim queues what is missing from the event row (events of the
--   last 7 days). Who did it (account e-mail and name) is copied into the admins' rows only, and cleared when the notice is finished.
--   Both tables: row security on, no policy, no privilege for PUBLIC or any API role, TRUNCATE included.
-- New, service_role only, each refusing any other caller inside: {C}, _done, _gave_up_list, _gave_up_ack. Lease, retry
--   times and give-up are those of the other security notices. Brokerages take turns; within one its admins come first.
-- New, no API role: {Q}.
-- Changed: the event CHECK of mcp_call_log accepts three more values: '{NEW_EVENT}', and 'removed_from_org' and 'deactivated_in_org', which the
--   same later migration writes. No existing function or column is changed.
-- Applied after {NTV}; nothing of that migration is used.
-- Locks: lock_timeout 3s; SHARE ROW EXCLUSIVE on organizations (a foreign key), then ACCESS EXCLUSIVE on mcp_call_log for a scan of its rows, both until
--   commit: tool calls wait. auth.users: no foreign key and no lock.
-- Rollback: {REL}/rollback-{V}.sql (only while the action was never used)
-- ============================================================================

SET LOCAL lock_timeout = '3s';

""" + (check_block('pre4305', PRE_TERMS, f'MIGRATION {V} REFUSED, nothing changed') + '\n' + _s('tables') + TABLES + '\n'
       + _s('who gets a notice (no API role)') + FN[Q] + '\n' + _s('the action') + '-- Intended caller: an active admin or IT admin of the brokerage (broker portal). Every check is inside.\n' + FN[F] + '\n'
       + _s('email job (service_role; every check is inside)') + '\n'.join(FN[f] for f in (C, D, L, A)) + '\n'
       + _s('the log accepts the new event (last: its lock is the one tool calls wait for)') + swap(ALL_EVENTS) + '\n'
       + _s('post-check') + check_block('post4305', POST_TERMS, f'POST-CHECK {V} FAILED'))
MIG_MD5 = md5(MIGRATION)
# For each statement of the apply, itself excepted; one that hits it fails the whole call, which then changes nothing
APPLY_LIMIT = "SET LOCAL statement_timeout = '10s';"
APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen.py; do not hand-edit) marker: pre4305\n-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: a limit for each statement, the migration text unchanged, its ledger row. Send this file as one call.\n\n"
         f"{APPLY_LIMIT}\n\n" + MIGRATION + f"\nINSERT INTO {LEDGER} (version, name, statements)\nVALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")

# the apply's own bytes, then what is in force at their end; always rolled back
PROBE_MARK = 'APPLY-PROBE-ANSWER'
PROBE = lambda guard: (
    f"-- probe-4305-apply-limit.sql (generated by {REL}/gen.py; do not hand-edit). TEST DATABASE ONLY. One call, always rolled back.\n"
    f"-- apply-{V}.sql byte for byte, then one read. Answer (HTTP 400): {PROBE_MARK} {{\"statement_timeout\": \"10s\", \"lock_timeout\": \"3s\",\n"
    "-- \"one_transaction\": true}. one_transaction: the first table of the migration, its last function and the ledger row were written by the\n"
    "-- transaction that answers. HTTP 200 means something was committed: stop. Locks: those of the apply, until the end of the call.\n"
    + guard + '\n' + APPLY + f"""
DO $probe4305$
BEGIN
  RAISE EXCEPTION '{PROBE_MARK} %', jsonb_build_object('statement_timeout', current_setting('statement_timeout'), 'lock_timeout', current_setting('lock_timeout'),
    'one_transaction', (SELECT count(*) = 3 AND bool_and(z.x = pg_catalog.pg_current_xact_id()::xid) FROM (
       SELECT c.xmin AS x FROM pg_catalog.pg_class c WHERE c.oid = pg_catalog.to_regclass('{EV}')
       UNION ALL SELECT p.xmin FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{SIGS[A]}')
       UNION ALL SELECT m.xmin FROM {LEDGER} m WHERE m.version = '{V}') z));
END
$probe4305$;
""")

# ------------------------------------------------------------------------------------------------ rollback
RB_USED = f"  IF v_events > 0 OR v_logged > 0 THEN   /*RB:used*/\n"
RB_LOCK = f'LOCK TABLE {EV}, {T}, {LOG} IN ACCESS EXCLUSIVE MODE;\n'
RB_PRE = ("DO $pre4305rb$\nDECLARE bad text[] := '{}'; v text; r record; v_events bigint; v_logged bigint;\nBEGIN\n  FOR r IN SELECT * FROM (VALUES\n"
          + ',\n'.join(f"      ({lit(SIGS[f])}, {lit(FN_MD5[f])})" for f in FN) + ") x(fn, want) LOOP\n"
          "    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.fn));\n"
          "    IF v IS DISTINCT FROM r.want THEN\n      bad := bad || (r.fn || ' is ' || coalesce(v, 'missing') || ', expected ' || r.want);\n    END IF;\n  END LOOP;\n"
          f"  IF EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version > '{V}') THEN\n    bad := bad || 'a later version is in the ledger: roll it back first'::text;\n  END IF;\n"
          f"  v_events := (SELECT count(*) FROM {EV});\n  v_logged := (SELECT count(*) FROM {LOG} l WHERE l.event IN ({', '.join(lit(e) for e in NEW_EVENTS)}));\n"
          + RB_USED + "    bad := bad || format('the action was used: %s event(s), %s log row(s); they are the record of it. To stop it, revoke EXECUTE', v_events, v_logged);\n  END IF;\n"
          f"  IF cardinality(bad) > 0 THEN\n    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;\n  END IF;\nEND\n$pre4305rb$;\n")
RB_TERMS = [('the tables and the functions are gone', f"pg_catalog.to_regclass('{T}') IS NULL AND pg_catalog.to_regclass('{EV}') IS NULL"
             " AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname IN (" + ', '.join(lit(f) for f in FN) + '))'),
            ('the log accepts the nine events as before', event_check(EVENTS)),
            ('no ledger row', f"NOT EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version = '{V}')")]
ROLLBACK = (f"-- rollback-{V}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
            f"-- Drops everything {MIG} added, narrows the event CHECK of mcp_call_log again, and removes the ledger row.\n"
            "-- Refuses (nothing changed) once the action was used: the event rows and log rows are the record of who ended which connections. Then stop the\n"
            f"-- action instead: REVOKE EXECUTE ON FUNCTION {SIGS[F]} FROM authenticated;\n"
            "-- Refuses too while a function is not the one the migration wrote, or a later version is in the ledger.\n"
            "-- Locks: ACCESS EXCLUSIVE on both tables and on mcp_call_log until commit (tool calls wait).\n"
            "SET LOCAL lock_timeout = '3s';\n" + RB_LOCK + RB_PRE + '\n'
            + ''.join(f'DROP FUNCTION {SIGS[f]};\n' for f in reversed(list(FN))) + f"DROP TABLE {T};\nDROP TABLE {EV};\n" + swap(EVENTS)
            + f"DELETE FROM {LEDGER} WHERE version = '{V}';\n\n" + check_block('post4305rb', RB_TERMS, f'POST-CHECK ROLLBACK {V} FAILED'))


# ------------------------------------------------------------------------------------------------ read-only checks (raise when red)
def raising_read(name, what, terms, extra):
    label = name.upper()
    return (f"-- {name}-{V}.sql (generated by {REL}/gen.py; do not hand-edit). {what}\n"
            "-- One SELECT, writes nothing. All terms hold: one row, answer 'ok'. Otherwise it RAISES 22P02 with the red terms in the text.\n"
            f"WITH term(k, ok) AS (VALUES\n{values(terms)}),\nbad AS (SELECT t.k FROM term t WHERE t.ok IS NOT TRUE),\n"
            f"rep(v) AS (SELECT jsonb_build_object({extra}))\nSELECT CASE WHEN NOT EXISTS (SELECT 1 FROM bad) THEN 'ok'\n"
            f"            ELSE ('{label} {V} REFUSED: ' || (SELECT string_agg(b.k, ' | ' ORDER BY b.k COLLATE \"C\") FROM bad b) || ' || VALUES: ' || (SELECT r.v::text FROM rep r))::integer::text END AS answer,\n"
            "       (SELECT count(*) FROM term) AS terms_read, (SELECT r.v FROM rep r) AS reported;\n")


_REP = (f"'ledger_max', (SELECT max(m.version) FROM {LEDGER} m), 'waiting_locks', (SELECT count(*) FROM pg_catalog.pg_locks l WHERE NOT l.granted), "
        f"'mcp_call_log_rows', (SELECT count(*) FROM {LOG}), 'ai_app_connections', (SELECT count(*) FROM {CONN})")
PRECHECK = raising_read('precheck', "Run before the apply and before every sitting. Reported, not a term:\n-- mcp_call_log_rows, the rows the apply scans while it holds that table; put the number into the apply's note.", PRE_TERMS, _REP)
POSTCHECK = raising_read('postcheck', 'Run right after the apply commits.', POST_TERMS + [(f'ledger {V} present', f"EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version = '{V}')")],
                         _REP + f", 'events', (SELECT count(*) FROM {EV}), 'notices', (SELECT count(*) FROM {T})")
FILES = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK, f'{REL}/precheck-{V}.sql': PRECHECK, f'{REL}/postcheck-{V}.sql': POSTCHECK}
