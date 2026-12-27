"""BACKLOG-4306: the texts of migration 20270111100000, its rollback, its stop file, its read-only pre- and post-check. Imported by gen.py.

The statements that end one person's connections are those of 20270110100000 (BACKLOG-4305) for one person; same_as_4305() compares the two texts."""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'backlog-4305'))
import migration as M5  # noqa: E402  (the 4305 kit's texts; read only)
from migration import CONN, COD, EV, LEDGER, LOG, REPO, REQ, TOK, body_ok, cols_ok, edit, grants, lit, md5, prosrc, rd, values  # noqa: E402

REL = 'supabase/tests/backlog-4306'
V, BEFORE = '20270111100000', '20270110100000'
NAME = 'backlog_4306_member_left_ends_ai_apps'
MIG = f'supabase/migrations/{V}_{NAME}.sql'
DUE, MEM = 'public.ai_member_disconnects_due', 'public.organization_members'
JOB, EVERY = 'ai-member-disconnects', '*/5 * * * *'
H, TR, TD = '_mcp_end_connections_of', '_ai_member_removed', '_ai_member_deactivated'
S, W, R, O = '_ai_member_disconnects_next', '_ai_member_disconnect_one', '_ai_member_disconnects_run', 'ai_member_disconnects_overdue'
SIGS = {H: f'public.{H}(uuid,uuid,text,text,uuid,timestamp with time zone,integer,timestamp with time zone)', TR: f'public.{TR}()', TD: f'public.{TD}()',
        S: f'public.{S}(integer)', W: f'public.{W}(uuid,uuid,uuid,timestamp with time zone,uuid)', R: f'public.{R}()', O: f'public.{O}()'}
# SECURITY DEFINER, volatility, who may execute
MODES = {H: (False, 'v', ()), TR: (True, 'v', ()), TD: (True, 'v', ()), S: (False, 's', ()), W: (False, 'v', ()), R: (False, 'v', ()), O: (True, 's', ('service_role',))}
G_DEL, G_UPD = 'end_ai_apps_of_removed_member', 'zz_end_ai_apps_of_deactivated_member'
RM_LOCK, RM_TRIES, RM_START, RM_STOP = 1000, 3, 3, 5          # a removal: ms a lock is waited for, tries, s after which no try / no step starts
DE_LOCK, DE_STOP = 500, 2                                      # a deactivation, and one person in the job
RUN_START, RUN_MAX = 5, 50                                     # a run of the job: s after which no new person starts, people

TABLE = f"""CREATE TABLE {DUE} (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  user_id         uuid NOT NULL,
  cut_off         timestamptz NOT NULL,
  done_by         uuid NULL,
  created_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
  attempts        integer NOT NULL DEFAULT 0,
  tried_at        timestamptz NULL,
  last_error      text NULL
);
ALTER TABLE {DUE} ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE {DUE} FROM PUBLIC, anon, authenticated, service_role;
REVOKE TRUNCATE ON TABLE {DUE} FROM anon, authenticated;
"""

FN = {}
TIME = lambda step: f"  IF clock_timestamp() >= p_stop THEN RAISE EXCEPTION USING ERRCODE = 'lock_not_available', MESSAGE = 'out of time'; END IF;   /*TIME:{step}*/\n"
S_ORG = "  PERFORM 1 FROM public.organizations o WHERE o.id = p_org FOR KEY SHARE;   /*LOCK:brokerage*/\n  v_there := FOUND;\n"
S_REQ = f"  DELETE FROM {REQ} r WHERE r.claimed_by = p_user AND r.created_at <= v_before;   /*END:requests*/\n"
_mine = f"SELECT c.id FROM {CONN} c WHERE c.user_id = p_user AND c.consented_at <= v_before"
S_COD = (f"  PERFORM 1 FROM {COD} k\n    WHERE k.connection_id IN ({_mine})\n    ORDER BY k.used_at IS NOT NULL, k.code_sha256 FOR UPDATE;   /*LOCK:codes*/\n")
S_TOK = (f"  PERFORM 1 FROM {TOK} t\n    WHERE t.connection_id IN ({_mine})\n"
         "    ORDER BY (t.kind = 'refresh' AND t.used_at IS NULL AND t.expires_at > now()) DESC, t.token_sha256 FOR UPDATE;   /*LOCK:tokens*/\n")
S_CON = f"  PERFORM 1 FROM {CONN} c WHERE c.user_id = p_user AND c.consented_at <= v_before ORDER BY c.id FOR UPDATE;   /*LOCK:connections*/\n"
S_DEL = f"""  WITH gone AS (
    DELETE FROM {CONN} c WHERE c.user_id = p_user AND c.consented_at <= v_before RETURNING c.user_id, c.status),   /*END:connections*/
  logged AS (
    INSERT INTO {LOG} (user_id, event, outcome, ended_at, rows_returned)
    SELECT g.user_id, p_event, 'ok', now(), count(*) FROM gone g GROUP BY g.user_id)   /*END:log*/
  SELECT count(*) FILTER (WHERE g.status = 'active') INTO v_ended FROM gone g;   /*END:count*/
"""
S_EVT = f"""  IF v_there AND v_ended > 0 THEN   /*END:event*/
    INSERT INTO {EV} (organization_id, kind, done_by, connections_ended, people_affected, affected)
    VALUES (p_org, p_kind, p_by, v_ended, 1, ARRAY[p_user]);
  END IF;
"""
NOTHING = f"""  IF NOT EXISTS (SELECT 1 FROM {CONN} c WHERE c.user_id = p_user)
     AND NOT EXISTS (SELECT 1 FROM {REQ} r WHERE r.claimed_by = p_user) THEN   /*NOTHING:there*/
    RETURN 0;
  END IF;
"""
FN[H] = f"""CREATE OR REPLACE FUNCTION public.{H}(p_user uuid, p_org uuid, p_event text, p_kind text, p_by uuid, p_before timestamptz, p_lock_ms integer, p_stop timestamptz)
RETURNS integer LANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path = '' AS $fn$
DECLARE
  v_before timestamptz := coalesce(p_before, 'infinity');   /*CUT:none*/
  v_there boolean;
  v_ended integer;
BEGIN
  -- somebody without a connection and without a request on screen: no lock is taken
{NOTHING}  PERFORM set_config('lock_timeout', p_lock_ms || 'ms', true);   /*LOCK:limit*/
  -- the locks in the order of disconnect_org_ai_apps (20270110100000). Whether the brokerage is still there is what the first one finds
{S_ORG}{TIME('requests')}{S_REQ}{TIME('codes')}{S_COD}{TIME('tokens')}{S_TOK}{TIME('connections')}{S_CON}{S_DEL}{S_EVT}  RETURN v_ended;
END
$fn$;
""" + grants(SIGS[H])

RUNS_AS = lambda op, name: f"""  IF (TG_OP = '{op}' AND TG_WHEN = 'AFTER' AND TG_LEVEL = 'ROW' AND TG_TABLE_SCHEMA = 'public' AND TG_TABLE_NAME = 'organization_members') IS NOT TRUE THEN   /*ONLY:{name}*/
    RAISE EXCEPTION '{name} runs only as the organization_members trigger';
  END IF;
"""
EXIT_A = lambda row, pad, act: f"{pad}IF NOT EXISTS (SELECT 1 FROM auth.users acc WHERE acc.id = {row}.user_id) THEN {act} END IF;   /*EXIT:account*/\n"
EXIT_B = lambda row, pad, act: f"{pad}IF EXISTS (SELECT 1 FROM public.organizations o WHERE o.id = {row}.organization_id AND o.personal_owner_user_id IS NOT NULL) THEN {act} END IF;   /*EXIT:personal*/\n"
FN[TR] = f"""CREATE OR REPLACE FUNCTION public.{TR}()
RETURNS trigger LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$
DECLARE
  v_t0 timestamptz := clock_timestamp();
  v_lt text := current_setting('lock_timeout');
  v_try integer := 0;
BEGIN
{RUNS_AS('DELETE', TR)}  -- the account is being deleted: its connections go with it. A personal organization: the person is joining a brokerage
{EXIT_A('OLD', '  ', 'RETURN NULL;')}{EXIT_B('OLD', '  ', 'RETURN NULL;')}  -- all or nothing: a busy row undoes the try; after the last one the removal itself fails
  LOOP
    v_try := v_try + 1;
    BEGIN
      PERFORM public.{H}(OLD.user_id, OLD.organization_id, 'removed_from_org', 'member_removed', public._activity_actor(), NULL, {RM_LOCK}, v_t0 + interval '{RM_STOP} seconds');
      EXIT;
    EXCEPTION WHEN lock_not_available OR deadlock_detected THEN   /*RETRY:codes*/
      IF v_try >= {RM_TRIES} OR clock_timestamp() - v_t0 >= interval '{RM_START} seconds' THEN   /*RETRY:stop*/
        RAISE EXCEPTION 'ai_apps_busy' USING ERRCODE = 'P0001', HINT = 'An AI app of this person is in use at this moment. Nothing was changed. Try again.';   /*BUSY:raise*/
      END IF;
    END;
  END LOOP;
  PERFORM set_config('lock_timeout', v_lt, true);   /*LIMIT:back*/
  RETURN NULL;
END
$fn$;
""" + grants(SIGS[TR])
D_BY = "    v_by := public._activity_actor();   /*BY:actor*/\n"
D_DUE = f"""  BEGIN
    INSERT INTO {DUE} (organization_id, user_id, cut_off, done_by) VALUES (NEW.organization_id, NEW.user_id, clock_timestamp(), v_by);   /*DUE:write*/
  EXCEPTION WHEN query_canceled OR OTHERS THEN   /*DUE:keep*/
    RAISE WARNING '{TD}: not recorded (% %)', SQLSTATE, left(SQLERRM, 200);
  END;
"""
FN[TD] = f"""CREATE OR REPLACE FUNCTION public.{TD}()
RETURNS trigger LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $fn$
DECLARE
  v_lt text := current_setting('lock_timeout');
  v_by uuid;
BEGIN
{RUNS_AS('UPDATE', TD)}  -- a deactivation always commits: one try, and whatever stops it leaves a row for the job
  BEGIN
{EXIT_A('NEW', '    ', 'RETURN NULL;')}{EXIT_B('NEW', '    ', 'RETURN NULL;')}{D_BY}    PERFORM public.{H}(NEW.user_id, NEW.organization_id, 'deactivated_in_org', 'member_deactivated', v_by, NULL, {DE_LOCK}, clock_timestamp() + interval '{DE_STOP} seconds');
    PERFORM set_config('lock_timeout', v_lt, true);   /*LIMIT:back*/
    RETURN NULL;
  EXCEPTION WHEN query_canceled OR OTHERS THEN   /*NEVER:raise*/
    NULL;
  END;
  -- the cut-off is this moment: a connection approved later is a new one
{D_DUE}  RETURN NULL;
END
$fn$;
""" + grants(SIGS[TD])

BACK = f"""         SELECT NULL::uuid AS due_id, m.organization_id, m.user_id, m.deactivated_at AS cut_off, NULL::uuid AS done_by, m.deactivated_at AS since
           FROM {MEM} m
           JOIN public.organizations o ON o.id = m.organization_id AND o.personal_owner_user_id IS NULL   /*BACK:personal*/
           JOIN auth.users acc ON acc.id = m.user_id   /*BACK:account*/
          WHERE m.license_status IN ('suspended', 'expired') AND m.deactivated_at IS NOT NULL   /*BACK:deactivated*/
            AND EXISTS (SELECT 1 FROM {CONN} c WHERE c.user_id = m.user_id AND c.consented_at <= m.deactivated_at)   /*BACK:older*/
            AND NOT EXISTS (SELECT 1 FROM {DUE} y WHERE y.organization_id = m.organization_id AND y.user_id = m.user_id)   /*BACK:once*/
"""
FN[S] = f"""CREATE OR REPLACE FUNCTION public.{S}(p_limit integer)
RETURNS TABLE (due_id uuid, organization_id uuid, user_id uuid, cut_off timestamptz, done_by uuid) LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $fn$
  -- the rows that are due, and people who are deactivated and still hold a connection from before that: least recently tried first
  SELECT q.due_id, q.organization_id, q.user_id, q.cut_off, q.done_by
    FROM (SELECT d.id AS due_id, d.organization_id, d.user_id, d.cut_off, d.done_by, coalesce(d.tried_at, d.created_at) AS since   /*NEXT:tried*/
            FROM {DUE} d
          UNION ALL
{BACK}         ) q
   ORDER BY q.since, q.user_id, q.due_id   /*NEXT:order*/
   LIMIT least(greatest(coalesce(p_limit, 0), 0), {RUN_MAX})   /*NEXT:cap*/
$fn$;
""" + grants(SIGS[S])

W_TAKE = f"    PERFORM 1 FROM {DUE} d WHERE d.id = p_due FOR UPDATE SKIP LOCKED;   /*ONE:take*/\n    IF NOT FOUND THEN RETURN 'taken'; END IF;\n"
W_FAIL = f"""    v_err := SQLSTATE;
    IF p_due IS NULL THEN
      INSERT INTO {DUE} (organization_id, user_id, cut_off, done_by, attempts, tried_at, last_error) VALUES (p_org, p_user, p_before, p_by, 1, clock_timestamp(), v_err);   /*ONE:new*/
    ELSE
      UPDATE {DUE} d SET attempts = d.attempts + 1, tried_at = clock_timestamp(), last_error = v_err WHERE d.id = p_due;   /*ONE:again*/
    END IF;
"""
FN[W] = f"""CREATE OR REPLACE FUNCTION public.{W}(p_due uuid, p_org uuid, p_user uuid, p_before timestamptz, p_by uuid)
RETURNS text LANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path = '' AS $fn$
DECLARE
  v_lt text := current_setting('lock_timeout');
  v_err text;
  v_say text := 'ended';
BEGIN
  IF p_org IS NULL OR p_user IS NULL OR p_before IS NULL THEN   /*ONE:input*/
    RAISE EXCEPTION '{W}: a brokerage, a person and a cut-off are needed' USING ERRCODE = '22023';
  END IF;
  IF p_due IS NOT NULL THEN
{W_TAKE}  END IF;
  BEGIN
    IF NOT EXISTS (SELECT 1 FROM auth.users acc WHERE acc.id = p_user) THEN
      v_say := 'account_gone';   /*ONE:account*/
    ELSE
      PERFORM public.{H}(p_user, p_org, 'deactivated_in_org', 'member_deactivated', p_by, p_before, {DE_LOCK}, clock_timestamp() + interval '{DE_STOP} seconds');   /*ONE:cut*/
    END IF;
    DELETE FROM {DUE} d WHERE d.id = p_due;   /*ONE:done*/
    PERFORM set_config('lock_timeout', v_lt, true);
    RETURN v_say;
  EXCEPTION WHEN OTHERS THEN   /*ONE:failed*/
{W_FAIL}    RETURN 'failed';
  END;
END
$fn$;
""" + grants(SIGS[W])

FN[R] = f"""CREATE OR REPLACE FUNCTION public.{R}()
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path = '' AS $fn$
DECLARE
  v_t0 timestamptz := clock_timestamp();
  v_one record;
  v_ended integer := 0;
  v_failed integer := 0;
  v_left integer := 0;
  v_say text;
BEGIN
  FOR v_one IN SELECT z.due_id, z.organization_id, z.user_id, z.cut_off, z.done_by FROM public.{S}({RUN_MAX}) z LOOP
    IF clock_timestamp() - v_t0 >= interval '{RUN_START} seconds' THEN   /*RUN:stop*/
      v_left := v_left + 1;
      CONTINUE;
    END IF;
    v_say := public.{W}(v_one.due_id, v_one.organization_id, v_one.user_id, v_one.cut_off, v_one.done_by);
    v_ended := v_ended + CASE WHEN v_say IN ('ended', 'account_gone') THEN 1 ELSE 0 END;
    v_failed := v_failed + CASE WHEN v_say = 'failed' THEN 1 ELSE 0 END;
  END LOOP;
  RETURN jsonb_build_object('done', v_ended, 'failed', v_failed, 'not_started', v_left);
END
$fn$;
""" + grants(SIGS[R])

O_WHO = "  IF auth.role() IS DISTINCT FROM 'service_role' THEN   /*CALLER:overdue*/\n    RAISE EXCEPTION 'Unauthorized' USING ERRCODE = '42501';\n  END IF;\n"
FN[O] = f"""CREATE OR REPLACE FUNCTION public.{O}()
RETURNS integer LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = '' AS $fn$
BEGIN
{O_WHO}  RETURN (SELECT count(*)::integer FROM {DUE} d WHERE d.created_at < now() - interval '1 hour');   /*OVERDUE:hour*/
END
$fn$;
""" + grants(SIGS[O], 'service_role')
FN = {f: FN[f] for f in SIGS}
FN_MD5 = {f: md5(prosrc(s)) for f, s in FN.items()}

WHEN_UPD = ("NEW.user_id IS NOT NULL AND NEW.license_status IN ('suspended', 'expired')\n"
            "    AND OLD.license_status IS DISTINCT FROM 'suspended' AND OLD.license_status IS DISTINCT FROM 'expired'")
TRIG = {G_DEL: f"CREATE TRIGGER {G_DEL}\n  AFTER DELETE ON {MEM}\n  FOR EACH ROW WHEN (OLD.user_id IS NOT NULL)\n  EXECUTE FUNCTION public.{TR}();\n",
        G_UPD: f"CREATE TRIGGER {G_UPD}\n  AFTER UPDATE ON {MEM}\n  FOR EACH ROW WHEN ({WHEN_UPD})\n  EXECUTE FUNCTION public.{TD}();\n"}
CRON = f"DO $cron4306$\nBEGIN\n  PERFORM cron.schedule('{JOB}', '{EVERY}', 'SELECT public.{R}()');\nEND\n$cron4306$;\n"

# ------------------------------------------------------------------------------------------------ terms (name, condition)
_src = lambda f, name: re.search(r"(?s)CREATE OR REPLACE FUNCTION public\." + name + r"\(.*?AS (\$\w*\$)(.*?)\1", rd('supabase/migrations/' + f)).group(2)
DEACTIVATED = _src('20261015152446_backlog_3851_license_model.sql', 'member_status_is_deactivated')
assert "p_license_status IN ('suspended', 'expired')" in DEACTIVATED and "IN ('suspended', 'expired')" in WHEN_UPD, 'the statuses that mean deactivated are no longer these two'
DEPS = {'public.member_status_is_deactivated(text)': md5(DEACTIVATED), 'public._activity_actor()': md5(_src('20261021060000_backlog_4036_org_activity_log.sql', '_activity_actor'))}
memr = f"pg_catalog.to_regclass('{MEM}')"
READS = ([t for t in M5.READS if t[0] not in ('the switch columns', 'the name columns', 'the member columns', 'the request columns', 'the connection columns')]
         + [('the request columns', cols_ok(REQ, [('claimed_by', 'uuid'), ('created_at', M5.TS)])),
            ('the connection columns', cols_ok(CONN, [('id', 'uuid'), ('user_id', 'uuid'), ('status', 'text'), ('consented_at', M5.TS)])),
            ('the member columns', cols_ok(MEM, [('id', 'uuid'), ('organization_id', 'uuid'), ('user_id', 'uuid'), ('license_status', ''), ('deactivated_at', M5.TS)])),
            ('the brokerage columns', cols_ok('public.organizations', [('id', 'uuid'), ('personal_owner_user_id', 'uuid')])),
            ('the event columns', cols_ok(EV, [('organization_id', 'uuid'), ('kind', 'text'), ('done_by', 'uuid'), ('connections_ended', 'integer'), ('people_affected', 'integer'), ('affected', 'uuid')]).replace(
                "('affected', 'uuid')", "('affected', 'uuid[]')")),
            ('the events of 20270110100000 take the two kinds', f"{M5.CHECKS_NOW} = {lit(M5.checks_text(M5.EV_CHECKS))}"),
            ('the log takes the twelve events', M5.event_check(M5.ALL_EVENTS)),
            ('a membership goes with its brokerage and with its account',
             f"(SELECT count(*) FILTER (WHERE k.confrelid = pg_catalog.to_regclass('public.organizations')) = 1 AND count(*) FILTER (WHERE k.confrelid IN (pg_catalog.to_regclass('auth.users'), pg_catalog.to_regclass('public.users'))) >= 1"
             f" AND bool_and(k.confdeltype = 'c') FROM pg_catalog.pg_constraint k JOIN pg_catalog.pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = k.conkey[1]"
             f" WHERE k.contype = 'f' AND k.conrelid = {memr} AND cardinality(k.conkey) = 1 AND a.attname IN ('organization_id', 'user_id')) IS TRUE"),
            ('a Keepr Cloud licence goes with the membership', f"(SELECT count(*) = 2 AND bool_and(k.confdeltype = 'c') FROM pg_catalog.pg_constraint k WHERE k.contype = 'f' AND k.conrelid = pg_catalog.to_regclass('public.member_addons') AND k.confrelid = {memr}) IS TRUE"),
            ('jobs can be scheduled', "pg_catalog.to_regprocedure('cron.schedule(text,text,text)') IS NOT NULL AND pg_catalog.to_regprocedure('cron.unschedule(text)') IS NOT NULL AND pg_catalog.to_regclass('cron.job') IS NOT NULL")])
_names = lambda ev: (f"(SELECT coalesce(string_agg(t.tgname::text, ',' ORDER BY t.tgname::text COLLATE \"C\"), '') FROM pg_catalog.pg_trigger t WHERE t.tgrelid = {memr} AND NOT t.tgisinternal"
                     f" AND (t.tgtype::integer & {ev}) = {ev} AND (t.tgtype::integer & 2) = 0)")
LAST = (f"NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgrelid = {memr} AND NOT t.tgisinternal AND (t.tgtype::integer & 16) = 16 AND (t.tgtype::integer & 2) = 0 AND t.tgname <> '{G_UPD}'"
        f" AND t.tgname::text COLLATE \"C\" >= '{G_UPD}')")
NO_JOB = f"NOT EXISTS (SELECT 1 FROM cron.job j WHERE j.jobname = '{JOB}')"
FN_NAMES = ', '.join(lit(f) for f in FN)
PRE_TERMS = ([(f'ledger {BEFORE} present', f"EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version = '{BEFORE}')"),
              (f'ledger has nothing at or above {V}', f"NOT EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version >= '{V}')")]
             + READS + [(f'{s} as read', body_ok(s, w)) for s, w in DEPS.items()]
             + [('the deactivation trigger will be the last one after an update', LAST),
                ('no table of this migration yet', f"pg_catalog.to_regclass('{DUE}') IS NULL"),
                ('no function of this migration yet', f"NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname IN ({FN_NAMES}))"),
                ('no trigger of this migration yet', f"NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgrelid = {memr} AND t.tgname IN ('{G_DEL}', '{G_UPD}'))"),
                ('no job of this name yet', NO_JOB)])
# the exact lists, asked by the read-only pre-check
AFTER_DEL, AFTER_UPD = 'org_member_change_log', 'org_billing_contact_on_deprovision,org_member_change_log,retire_personal_membership,revert_deactivated_member,user_phones_claim_pending'
ONLY_PRE = [('the triggers after a delete are the known ones', f'{_names(8)} = {lit(AFTER_DEL)}'),
            ('the triggers after an update are the known ones', f"{_names(16)} IN ({lit(AFTER_UPD)}, {lit('_billing_enqueue_setup_reminders,' + AFTER_UPD)})")]


def fn_terms(fn):
    sig, (secdef, vol, roles) = SIGS[fn], MODES[fn]
    M5_SIG, M5_MODE, M5_MD5 = M5.SIGS, M5.MODES, M5.FN_MD5
    try:
        M5.SIGS, M5.MODES, M5.FN_MD5 = SIGS, {fn: (secdef, roles)}, FN_MD5
        return [(k, c.replace("p.provolatile = 'v'", f"p.provolatile = '{vol}'")) for k, c in M5.fn_terms(fn)]
    finally:
        M5.SIGS, M5.MODES, M5.FN_MD5 = M5_SIG, M5_MODE, M5_MD5


# as PostgreSQL gives the triggers back, schema names taken out
TRIG_DEF = {G_DEL: f"CREATE TRIGGER {G_DEL} AFTER DELETE ON organization_members FOR EACH ROW WHEN ((old.user_id IS NOT NULL)) EXECUTE FUNCTION {TR}()",
            G_UPD: (f"CREATE TRIGGER {G_UPD} AFTER UPDATE ON organization_members FOR EACH ROW WHEN (((new.user_id IS NOT NULL) AND ((new.license_status)::text = ANY"
                    " ((ARRAY['suspended'::character varying, 'expired'::character varying])::text[])) AND ((old.license_status)::text IS DISTINCT FROM 'suspended'::text)"
                    f" AND ((old.license_status)::text IS DISTINCT FROM 'expired'::text))) EXECUTE FUNCTION {TD}()")}
trig_def = lambda g: f"(SELECT replace(pg_catalog.pg_get_triggerdef(t.oid), 'public.', '') FROM pg_catalog.pg_trigger t WHERE t.tgrelid = {memr} AND t.tgname = '{g}' AND t.tgenabled = 'O')"
JOB_ROW = f"(SELECT count(*) = 1 AND bool_and(j.schedule = '{EVERY}' AND j.command = 'SELECT public.{R}()' AND j.active) FROM cron.job j WHERE j.jobname = '{JOB}') IS TRUE"
POST_TERMS = ([t for fn in FN for t in fn_terms(fn)] + [('the due table: row security, no policy, no API role', M5.closed(DUE)),
              ('the due table has no key but its own id', f"(SELECT count(*) = 1 AND bool_and(i.indisprimary) FROM pg_catalog.pg_index i WHERE i.indrelid = pg_catalog.to_regclass('{DUE}')) IS TRUE"
               f" AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_constraint k WHERE k.conrelid = pg_catalog.to_regclass('{DUE}') AND k.contype IN ('f', 'c', 'x'))")]
              + [(f'the trigger {g}', f'{trig_def(g)} = {lit(TRIG_DEF[g])}') for g in TRIG] + [('the deactivation trigger is the last one after an update', LAST), ('the job', JOB_ROW)]
              + READS + [(f'{s} unchanged', body_ok(s, w)) for s, w in DEPS.items()])


def check_block(tag, terms, say):
    return (f"DO ${tag}$\nDECLARE bad text[];\nBEGIN\n  SELECT array_agg(c.k ORDER BY c.k) INTO bad FROM (VALUES\n{values(terms)}\n  ) c(k, ok)\n"
            f"   WHERE c.ok IS NOT TRUE;\n  IF bad IS NOT NULL THEN\n    RAISE EXCEPTION '{say}: %', bad;\n  END IF;\nEND\n${tag}$;\n")


_s = lambda t: f'-- ============================================================================ {t}\n'
MIGRATION = f"""-- ============================================================================
-- Migration {V}: a person who is removed from a brokerage, or deactivated in it, loses their AI app connections (BACKLOG-4306)
-- (generated by {REL}/gen.py; do not hand-edit: `python3 -I {REL}/gen.py check`)
--
-- Ends: that person's claimed authorization requests, codes, tokens and connections (pending ones too). A connection belongs to the person, so
--   the use for their own deals ends too. To use an AI app again they connect and approve again. Nobody is told.
-- Written: one mcp_call_log row ('removed_from_org' or 'deactivated_in_org') and, when an active connection ended and the brokerage is still there, one
--   org_ai_disconnect_events row ('member_removed' or 'member_deactivated'), done_by as _activity_actor() says (empty for a directory or a job).
-- Removed: trigger {G_DEL} (after delete). All or nothing: when the connections cannot be ended, the DELETE fails with
--   'ai_apps_busy' and nothing changed.
-- Deactivated (license_status becomes suspended or expired): trigger {G_UPD}. Never fails: what cannot be ended at once goes into
--   the new table as a row, and the status change stands.
-- Both leave out: a person whose account is gone (its connections go with it), and a personal organization (joining a brokerage deletes that row).
-- New table ai_member_disconnects_due: what is still to end. Append-only from the triggers, no unique key, no foreign key, no privilege for any API role.
-- New job '{JOB}', every 5 minutes: the due rows, and people deactivated with a connection approved before deactivated_at. Ends only what was
--   approved up to the cut-off. At most {RUN_MAX} a run, least recently tried first.
-- New, service_role only, caller checked inside: {O}(): due rows older than one hour.
-- The triggers' functions are SECURITY DEFINER and run only as these triggers; helper, selector, worker and run are SECURITY INVOKER; no API role may
--   execute any of them.
-- Nothing of {BEFORE} is changed. Applied after it.
-- Locks: lock_timeout 3s; SHARE ROW EXCLUSIVE on organization_members until commit: writes to memberships wait, reads do not.
-- Stop: {REL}/stop-{V}.sql. Rollback: {REL}/rollback-{V}.sql (refuses while a row is due)
-- ============================================================================

SET LOCAL lock_timeout = '3s';

""" + (check_block('pre4306', PRE_TERMS, f'MIGRATION {V} REFUSED, nothing changed') + '\n' + _s('what is still to end') + TABLE + '\n'
       + _s('one person (no API role)') + FN[H] + '\n' + _s('the two triggers\' functions') + FN[TR] + '\n' + FN[TD] + '\n'
       + _s('the job (no API role)') + '\n'.join(FN[f] for f in (S, W, R)) + '\n' + _s('how many rows are overdue (service_role; checked inside)') + FN[O] + '\n'
       + _s('the triggers and the job') + ''.join(TRIG.values()) + CRON + '\n' + _s('post-check') + check_block('post4306', POST_TERMS, f'POST-CHECK {V} FAILED'))
MIG_MD5 = md5(MIGRATION)
APPLY_LIMIT = "SET LOCAL statement_timeout = '10s';"
APPLY = (f"-- apply-{V}.sql (generated by {REL}/gen.py; do not hand-edit) marker: pre4306\n-- Migration: {MIG}  file md5 {MIG_MD5}\n"
         "-- One transaction: a limit for each statement, the migration text unchanged, its ledger row. Send this file as one call.\n\n"
         f"{APPLY_LIMIT}\n\n" + MIGRATION + f"\nINSERT INTO {LEDGER} (version, name, statements)\nVALUES ('{V}', '{NAME}', ARRAY[]::text[]);\n")
PROBE_MARK = 'APPLY-PROBE-ANSWER'
PROBE = lambda guard: (
    f"-- probe-4306-apply-limit.sql (generated by {REL}/gen.py; do not hand-edit). TEST DATABASE ONLY. One call, always rolled back.\n"
    f"-- apply-{V}.sql byte for byte, then one read. Answer (HTTP 400): {PROBE_MARK} {{\"statement_timeout\": \"10s\", \"lock_timeout\": \"3s\",\n"
    "-- \"one_transaction\": true}. one_transaction: the table of the migration, its last function and the ledger row were written by the\n"
    "-- transaction that answers. HTTP 200 means something was committed: stop. Locks: those of the apply, until the end of the call.\n"
    + guard + '\n' + APPLY + f"""
DO $probe4306$
BEGIN
  RAISE EXCEPTION '{PROBE_MARK} %', jsonb_build_object('statement_timeout', current_setting('statement_timeout'), 'lock_timeout', current_setting('lock_timeout'),
    'one_transaction', (SELECT count(*) = 3 AND bool_and(z.x = pg_catalog.pg_current_xact_id()::xid) FROM (
       SELECT c.xmin AS x FROM pg_catalog.pg_class c WHERE c.oid = pg_catalog.to_regclass('{DUE}')
       UNION ALL SELECT p.xmin FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure('{SIGS[O]}')
       UNION ALL SELECT m.xmin FROM {LEDGER} m WHERE m.version = '{V}') z));
END
$probe4306$;
""")

# ------------------------------------------------------------------------------------------------ stop and rollback
UNSCHEDULE = f"DO $unschedule4306$\nBEGIN\n  IF EXISTS (SELECT 1 FROM cron.job j WHERE j.jobname = '{JOB}') THEN\n    PERFORM cron.unschedule('{JOB}');\n  END IF;\nEND\n$unschedule4306$;\n"
STOP_TERMS = [('both triggers are off', f"(SELECT count(*) = 2 AND bool_and(t.tgenabled = 'D') FROM pg_catalog.pg_trigger t WHERE t.tgrelid = {memr} AND t.tgname IN ('{G_DEL}', '{G_UPD}')) IS TRUE"), ('the job is gone', NO_JOB)]
STOP = (f"-- stop-{V}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
        "-- Unschedules the job by its name, then disables both triggers. Removes nothing; rows that are due stay.\n"
        "-- One call. Locks: SHARE ROW EXCLUSIVE on organization_members. Works as often as it is sent.\n"
        "-- To start again (one call):\n"
        + ''.join(f"--   ALTER TABLE {MEM} ENABLE TRIGGER {g};\n" for g in TRIG) + f"--   SELECT cron.schedule('{JOB}', '{EVERY}', 'SELECT public.{R}()');\n"
        "SET LOCAL lock_timeout = '3s';\n" + UNSCHEDULE + ''.join(f"ALTER TABLE {MEM} DISABLE TRIGGER {g};\n" for g in TRIG) + check_block('stopped4306', STOP_TERMS, f'STOP {V} FAILED, nothing changed'))
RB_USED = "  IF v_due > 0 THEN   /*RB:due*/\n"
RB_PRE = ("DO $pre4306rb$\nDECLARE bad text[] := '{}'; v text; r record; v_due bigint;\nBEGIN\n  FOR r IN SELECT * FROM (VALUES\n"
          + ',\n'.join(f"      ({lit(SIGS[f])}, {lit(FN_MD5[f])})" for f in FN) + ") x(fn, want) LOOP\n"
          "    v := (SELECT md5(p.prosrc) FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(r.fn));\n"
          "    IF v IS DISTINCT FROM r.want THEN\n      bad := bad || (r.fn || ' is ' || coalesce(v, 'missing') || ', expected ' || r.want);\n    END IF;\n  END LOOP;\n"
          f"  IF EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version > '{V}') THEN\n    bad := bad || 'a later version is in the ledger: roll it back first'::text;\n  END IF;\n"
          f"  v_due := (SELECT count(*) FROM {DUE});\n" + RB_USED
          + f"    bad := bad || format('%s row(s) are still due: people whose AI apps are still to be disconnected. Send stop-{V}.sql, or let the job end them first', v_due);\n  END IF;\n"
          f"  IF cardinality(bad) > 0 THEN\n    RAISE EXCEPTION 'ROLLBACK {V} REFUSED, nothing changed: %', bad;\n  END IF;\nEND\n$pre4306rb$;\n")
RB_TERMS = [('the table, the functions and the triggers are gone', f"pg_catalog.to_regclass('{DUE}') IS NULL AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname IN ({FN_NAMES}))"
             f" AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t WHERE t.tgrelid = {memr} AND t.tgname IN ('{G_DEL}', '{G_UPD}'))"), ('the job is gone', NO_JOB),
            ('no ledger row', f"NOT EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version = '{V}')")]
ROLLBACK = (f"-- rollback-{V}.sql (generated by {REL}/gen.py; do not hand-edit)\n"
            f"-- Unschedules the job, then drops everything {MIG} added, and removes the ledger row.\n"
            "-- The events and log rows it wrote stay: 20270110100000 accepts them without this migration.\n"
            "-- Refuses (nothing changed) while a row is due, while a function is not the one the migration wrote, or when a later version is in the ledger.\n"
            "-- Locks: ACCESS EXCLUSIVE on organization_members and on the due table until commit: reading memberships waits too.\n"
            "SET LOCAL lock_timeout = '3s';\n" + UNSCHEDULE + f'LOCK TABLE {MEM} IN ACCESS EXCLUSIVE MODE;\nLOCK TABLE {DUE} IN ACCESS EXCLUSIVE MODE;\n' + RB_PRE + '\n'
            + ''.join(f'DROP TRIGGER {g} ON {MEM};\n' for g in TRIG) + ''.join(f'DROP FUNCTION {SIGS[f]};\n' for f in reversed(list(FN))) + f"DROP TABLE {DUE};\n"
            + f"DELETE FROM {LEDGER} WHERE version = '{V}';\n\n" + check_block('post4306rb', RB_TERMS, f'POST-CHECK ROLLBACK {V} FAILED'))


# ------------------------------------------------------------------------------------------------ read-only checks (raise when red)
def raising_read(name, what, terms, extra):
    label = name.upper()
    return (f"-- {name}-{V}.sql (generated by {REL}/gen.py; do not hand-edit). {what}\n"
            "-- One SELECT, writes nothing. All terms hold: one row, answer 'ok'. Otherwise it RAISES 22P02 with the red terms in the text.\n"
            f"WITH term(k, ok) AS (VALUES\n{values(terms)}),\nbad AS (SELECT t.k FROM term t WHERE t.ok IS NOT TRUE),\n"
            f"rep(v) AS (SELECT jsonb_build_object({extra}))\nSELECT CASE WHEN NOT EXISTS (SELECT 1 FROM bad) THEN 'ok'\n"
            f"            ELSE ('{label} {V} REFUSED: ' || (SELECT string_agg(b.k, ' | ' ORDER BY b.k COLLATE \"C\") FROM bad b) || ' || VALUES: ' || (SELECT r.v::text FROM rep r))::integer::text END AS answer,\n"
            "       (SELECT count(*) FROM term) AS terms_read, (SELECT r.v FROM rep r) AS reported;\n")


_LEFT = (f"{MEM} m JOIN public.organizations o ON o.id = m.organization_id AND o.personal_owner_user_id IS NULL WHERE m.user_id IS NOT NULL AND m.license_status IN ('suspended', 'expired')")
_REP = (f"'ledger_max', (SELECT max(m.version) FROM {LEDGER} m), 'waiting_locks', (SELECT count(*) FROM pg_catalog.pg_locks l WHERE NOT l.granted),\n"
        f"  'deactivated_with_an_older_connection', (SELECT count(*) FROM {_LEFT} AND EXISTS (SELECT 1 FROM {CONN} c WHERE c.user_id = m.user_id AND c.consented_at <= m.deactivated_at)),\n"
        f"  'deactivated_with_a_connection_and_no_date', (SELECT count(*) FROM {_LEFT} AND m.deactivated_at IS NULL AND EXISTS (SELECT 1 FROM {CONN} c WHERE c.user_id = m.user_id)),\n"
        f"  'ai_app_connections', (SELECT count(*) FROM {CONN}), 'members', (SELECT count(*) FROM {MEM}),\n"
        f"  'triggers_after_delete', {_names(8)}, 'triggers_after_update', {_names(16)},\n"
        "  'membership_keys', (SELECT coalesce(string_agg(k.conname::text || ' ' || k.confrelid::regclass::text || ' ' || k.confdeltype::text, ', ' ORDER BY k.conname::text COLLATE \"C\"), '')"
        f" FROM pg_catalog.pg_constraint k WHERE k.contype = 'f' AND k.conrelid = {memr})")
PRECHECK = raising_read('precheck', "Run before the apply and before every sitting. Reported, not a term:\n-- deactivated_with_an_older_connection: put the number into the before-note.",
                        PRE_TERMS + ONLY_PRE, _REP)
POSTCHECK = raising_read('postcheck', 'Run right after the apply commits.', POST_TERMS + [(f'ledger {V} present', f"EXISTS (SELECT 1 FROM {LEDGER} m WHERE m.version = '{V}')")],
                         _REP + f", 'due_rows', (SELECT count(*) FROM {DUE})")
FILES = {MIG: MIGRATION, f'{REL}/apply-{V}.sql': APPLY, f'{REL}/rollback-{V}.sql': ROLLBACK, f'{REL}/stop-{V}.sql': STOP, f'{REL}/precheck-{V}.sql': PRECHECK, f'{REL}/postcheck-{V}.sql': POSTCHECK}


def same_as_4305(helper):
    """the four locking statements and the delete, as 4305 has them, for one person and up to a cut-off"""
    bare = lambda s: re.sub(r'\s+', ' ', re.sub(r'/\*.*?\*/', '', s)).strip()
    f5 = M5.FN[M5.F]
    out = []
    for name in ('S_ORG', 'S_REQ', 'S_COD', 'S_TOK', 'S_CON'):
        want = bare(getattr(M5, name))
        if want not in bare(f5):
            out.append(f'{name}: no longer a statement of 4305')
        want = want.replace('c.user_id = ANY (v_members)', 'c.user_id = p_user AND c.consented_at <= v_before').replace('r.claimed_by = ANY (v_members)', 'r.claimed_by = p_user AND r.created_at <= v_before')
        if bare(helper).count(want) != 1:
            out.append(f"{name}: not 4305's statement for one person: {want[:80]}")
    at = [helper.find(x) for x in ('/*LOCK:brokerage*/', '/*END:requests*/', '/*LOCK:codes*/', '/*LOCK:tokens*/', '/*LOCK:connections*/', '/*END:connections*/', '/*END:event*/')]
    if -1 in at or at != sorted(at):
        out.append('the steps are not in the order of 4305')
    return out
